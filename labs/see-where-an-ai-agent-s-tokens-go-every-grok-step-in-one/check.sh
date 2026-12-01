#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS. No key and no network call to xAI: a small mock server (written below,
# from this file) answers in the shape xAI uses for a reasoning model with tool calls, so it proves the plumbing, not xAI's numbers.
# It runs the real agent from the real ConfigMap, with the real pinned packages, in both modes, then the real measurement code from
# lib.sh. It proves: the packages install and import together, the agent loop sends tool results back and stops on an answer, every
# model call prints a STEP line naming its chat span, plain makes one trace per model call and no agent or tool spans, fixed makes one
# trace per task with an invoke_agent root, chat spans under it and one execute_tool span per tool call, the invoke_agent span carries
# the task's totals, lib.sh turns the lines into the figures the HERO lines print, and the metrics add up to the STEP lines.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p c/app
. ./lib.sh                       # first, so the check's own fail() below replaces the lab's
fail() { echo "CHECK FAILED: $*"; exit 1; }

python3 - <<'PY'
import yaml
pod = next(d for d in yaml.safe_load_all(open("k8s/20-agent.yaml")) if d["kind"] == "Pod")
maps = {s["configMap"]["name"] for s in pod["spec"]["volumes"][0]["projected"]["sources"]}
for fn in ("10-app.yaml", "11-telemetry.yaml", "12-tools.yaml"):     # the same ConfigMaps lib.sh applies, projected into /app
    cm = yaml.safe_load(open(f"k8s/{fn}"))
    assert cm["metadata"]["name"] in maps, (fn, maps)
    for key, text in cm["data"].items():
        open(f"c/app/{key}", "w").write(text)
c = pod["spec"]["containers"][0]
open("c/image.txt", "w").write(c["image"] + "\n")
open("c/pip.txt", "w").write(c["command"][2].split("&&")[0].strip() + "\n")
env = {e["name"]: e.get("value") for e in c["env"]}
assert env["MODEL"] == "grok-4.7" and env["TASKS"] == "4" and env["EFFORT"] == "low" and env["MAX_STEPS"] == "8", env
assert any(e["name"] == "XAI_API_KEY" and e["valueFrom"]["secretKeyRef"]["name"] == "grok-lab" for e in c["env"])
print("manifest: image", c["image"], "| model", env["MODEL"], "| tasks", env["TASKS"], "| effort", env["EFFORT"], "| max steps", env["MAX_STEPS"])
PY
IMG=$(cat c/image.txt); PIP=$(cat c/pip.txt)
echo "$PIP"
cat > c/app/mock_xai.py <<'MOCK'
# For the free check only: answers /v1/chat/completions like a tool-calling reasoning model. It asks for one tool per call in a fixed
# order (database count, dashboard count, deploys, webhook log), then answers. Usage grows with the conversation it receives, reasoning
# is reported apart from completion_tokens, and cost_in_usd_ticks is set. It shapes the response; the paid lab measures the real API.
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

PLAN = [("get_order_count", {"source": "database"}), ("get_order_count", {"source": "dashboard"}),
        ("list_recent_deploys", {}), ("get_webhook_log", {"limit": 40})]

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        msgs = body.get("messages", [])
        done = sum(1 for m in msgs if m.get("role") == "tool")
        assert body.get("tools"), "the agent must send its tools"
        prompt = 300 + len(json.dumps(msgs)) // 4
        cached = 0 if done == 0 else prompt - 120
        reasoning, completion = 50, 20
        if done < len(PLAN):
            name, args = PLAN[done]
            message = {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"call_{done + 1}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
            finish = "tool_calls"
        else:
            message, finish = {"role": "assistant", "content": "The 09:12 checkout deploy made the webhook deliver every order twice."}, "stop"
        ticks = ((prompt - cached) * 2 + (completion + reasoning) * 6) * 10_000 + cached * 5_000
        out = {"id": "check", "object": "chat.completion", "created": 0, "model": body.get("model", "grok-check"),
               "choices": [{"index": 0, "finish_reason": finish, "message": message}],
               "usage": {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion + reasoning,
                         "completion_tokens_details": {"reasoning_tokens": reasoning}, "prompt_tokens_details": {"cached_tokens": cached},
                         "cost_in_usd_ticks": ticks}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *a):
        pass

HTTPServer(("127.0.0.1", 8080), H).serve_forever()
MOCK

run_mode() {   # mode: runs the agent against the mock, 2 tasks. In Docker on the runner; CHECK_LOCAL=1 uses the local python instead.
  local m=$1 cmd="(python /app/mock_xai.py &) && sleep 1 && python /app/agent.py"
  if [ "${CHECK_LOCAL:-0}" = 1 ]; then
    (cd c/app && (python3 mock_xai.py & echo $! > mock.pid) && sleep 1 && MODE=$m TASKS=2 MAX_STEPS=8 EFFORT=low MODEL=grok-4.7 \
      BASE_URL=http://127.0.0.1:8080/v1 XAI_API_KEY=check LAB_RUN=$m LAB_ENV=check python3 agent.py; r=$?; kill "$(cat mock.pid)"; exit $r) > "log-$m.txt" 2>&1
  else
    for i in 1 2 3; do docker pull -q "$IMG" >/dev/null && break; sleep 10; done
    docker run --rm -v "$PWD/c/app:/app" -e MODE=$m -e TASKS=2 -e MAX_STEPS=8 -e EFFORT=low -e MODEL=grok-4.7 \
      -e BASE_URL=http://127.0.0.1:8080/v1 -e XAI_API_KEY=check -e LAB_RUN=$m -e LAB_ENV=check -e PYTHONDONTWRITEBYTECODE=1 "$IMG" sh -c "$PIP && $cmd" > "log-$m.txt" 2>&1
  fi
}

for m in plain fixed; do
  echo "== $m, against the mock"
  run_mode "$m" || { tail -30 "log-$m.txt"; fail "$m run failed"; }
  split_lines "$m"
  grep -q '^DONE .*failed=0' "log-$m.txt" || { tail -20 "log-$m.txt"; fail "$m: calls failed"; }
  [ "$(wc -l < "steps-$m.jsonl")" = 10 ] || fail "$m: expected 10 STEP lines (2 tasks x 5 calls)"
  [ "$(wc -l < "tools-$m.jsonl")" = 8 ] || fail "$m: expected 8 TOOL lines"
  [ "$(wc -l < "tasks-$m.jsonl")" = 2 ] || fail "$m: expected 2 TASK lines"
  jq -s -e 'all(.trace_id != null and .chat_span_id != null and .span_input_tokens == .prompt_tokens)' "steps-$m.jsonl" >/dev/null \
    || fail "$m: every STEP must name its chat span, whose input_tokens is the response's prompt_tokens"
  jq -s -e '. as $s | [range(1; $s | length) | select($s[.].task == $s[. - 1].task) | $s[.].prompt_tokens > $s[. - 1].prompt_tokens] | all' "steps-$m.jsonl" >/dev/null \
    || fail "$m: the prompt must grow step by step, because the conversation is resent"
done
jq -s -e 'map(select(.name | startswith("invoke_agent") or startswith("execute_tool"))) | length == 0' spans-plain.jsonl >/dev/null || fail "plain: no agent or tool spans expected"
jq -s -e 'group_by(.task) | all((map(.trace_id) | unique | length) == length)' steps-plain.jsonl >/dev/null || fail "plain: each model call should be its own trace"
jq -s -e 'group_by(.task) | all((map(.trace_id) | unique | length) == 1)' steps-fixed.jsonl >/dev/null || fail "fixed: one trace per task expected"
jq -s -e --slurpfile t tasks-fixed.jsonl '
  ($t | map({(.agent_trace_id): .}) | add) as $task
  | (map(select(.name == "invoke_agent order-checker")) | length == 2)
    and (map(select(.name == "invoke_agent order-checker")) | all(.parent_id == null and .attributes["gen_ai.operation.name"] == "invoke_agent"
         and $task[.trace_id].prompt_tokens == .attributes["gen_ai.usage.input_tokens"]
         and $task[.trace_id].billed_output == .attributes["gen_ai.usage.output_tokens"]
         and ($task[.trace_id].cost_in_usd_ticks / 10000000000) == .attributes["xai.usage.cost_usd"]))
    and (map(select(.name | startswith("execute_tool"))) | length == 8 and all(.attributes["gen_ai.tool.name"] != null and .attributes["gen_ai.tool.call.id"] != null))
    and ((map(select(.name | startswith("invoke_agent"))) | map(.span_id)) as $roots
         | map(select(.name | startswith("chat") or startswith("execute_tool"))) | all(.parent_id as $p | $roots | index($p) != null))' spans-fixed.jsonl >/dev/null \
  || fail "fixed: expected invoke_agent roots with the task totals, chat and execute_tool spans under them"

echo "== lib.sh figures from the check's lines"
for m in plain fixed; do
  run_figures "$m"
  [ "$n_tasks" = 2 ] && [ "$calls_avg" = 5 ] || fail "$m: figures counted $n_tasks tasks, $calls_avg calls per task"
  awk -v g="$growth" 'BEGIN { exit !(g > 1) }' || fail "$m: input growth $growth should be above 1"
  metrics_match "$m"; [ "$METRICS_OK" = 1 ] || fail "$m: the METRICS totals do not match the STEP lines"
done
rm -rf c 2>/dev/null || true      # files Docker wrote as root may stay; the runner is thrown away
echo "CHECK PASSED: the agent loop runs with the pinned packages in both modes, plain gives one trace per model call, fixed one trace per task with invoke_agent and execute_tool spans carrying the totals"
