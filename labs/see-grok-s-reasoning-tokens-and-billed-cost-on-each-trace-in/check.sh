#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS. No key and no network call to xAI: a small mock server
# (written below, from this file) answers in the shape xAI uses for a reasoning model, so it proves the plumbing, not xAI's numbers.
# It runs the real script from the real ConfigMap, with the real pinned packages, in both modes, then the real measurement
# code from lib.sh. It proves: the packages install and import together, every call prints a CALL line and the chat span a
# SPAN line, the chat span's output_tokens is the response's completion_tokens, the fixed mode adds
# gen_ai.usage.reasoning.output_tokens and xai.usage.cost_usd to the chat span with the response's values, the efforts alternate, and lib.sh turns the lines
# into the figures the HERO lines print.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p c/app
fail() { echo "CHECK FAILED: $*"; exit 1; }

python3 - <<'PY'
import yaml
docs = list(yaml.safe_load_all(open("k8s/20-asker.yaml")))
cm = next(d for d in docs if d["kind"] == "ConfigMap"); pod = next(d for d in docs if d["kind"] == "Pod")
open("c/app/ask.py", "w").write(cm["data"]["ask.py"])
c = pod["spec"]["containers"][0]
open("c/image.txt", "w").write(c["image"] + "\n")
open("c/pip.txt", "w").write(c["command"][2].split("&&")[0].strip() + "\n")
env = {e["name"]: e.get("value") for e in c["env"]}
assert env["MODEL"] == "grok-4.7" and env["EFFORTS"] == "low high" and env["CALLS"] == "6", env
assert any(e["name"] == "XAI_API_KEY" and e["valueFrom"]["secretKeyRef"]["name"] == "grok-lab" for e in c["env"])
print("manifest: image", c["image"], "| model", env["MODEL"], "| efforts", env["EFFORTS"], "| calls", env["CALLS"])
PY
IMG=$(cat c/image.txt); PIP=$(cat c/pip.txt)
echo "$PIP"
for i in 1 2 3; do docker pull -q "$IMG" >/dev/null && break; sleep 10; done
cat > c/app/mock_xai.py <<'MOCK'
# For the free check only: answers /v1/chat/completions the way xAI shapes a reasoning model's usage
# (reasoning tokens reported apart from completion_tokens, plus cost_in_usd_ticks). It shapes the response; it proves
# nothing about xAI. The paid lab measures the real API.
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        effort = body.get("reasoning_effort", "high")
        reasoning = 100 if effort == "low" else 600
        out = {"id": "check", "object": "chat.completion", "created": 0, "model": body.get("model", "grok-check"),
               "choices": [{"index": 0, "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "Orders are counted twice."}}],
               "usage": {"prompt_tokens": 40, "completion_tokens": 6, "total_tokens": 46 + reasoning,
                         "completion_tokens_details": {"reasoning_tokens": reasoning}, "prompt_tokens_details": {"cached_tokens": 0},
                         "cost_in_usd_ticks": (40 * 2 + (6 + reasoning) * 6) * 10_000}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *a):
        pass

HTTPServer(("0.0.0.0", 8080), H).serve_forever()
MOCK

for m in plain fixed; do
  echo "== $m, against the mock"
  docker run --rm -v "$PWD/c/app:/app" -e MODE=$m -e CALLS=2 -e EFFORTS="low high" -e MODEL=grok-4.7 \
    -e BASE_URL=http://127.0.0.1:8080/v1 -e XAI_API_KEY=check -e LAB_RUN=$m -e LAB_ENV=check "$IMG" \
    sh -c "$PIP && (python /app/mock_xai.py &) && sleep 1 && python /app/ask.py" > "log-$m.txt" || { tail -20 "log-$m.txt"; fail "$m run failed"; }
  sed -n 's/^CALL //p' "log-$m.txt" > "calls-$m.jsonl"; sed -n 's/^SPAN //p' "log-$m.txt" > "spans-$m.jsonl"
  grep -q '^DONE .*failed=0' "log-$m.txt" || fail "$m: calls failed"
  [ "$(wc -l < "calls-$m.jsonl")" = 4 ] || fail "$m: expected 4 CALL lines"
  [ "$(jq -s 'map(select(.name | startswith("chat"))) | length' "spans-$m.jsonl")" = 4 ] || fail "$m: expected 4 chat spans"
  jq -s -e --slurpfile c "calls-$m.jsonl" '
    (map(select(.name | startswith("chat"))) | map({(.trace_id): .attributes["gen_ai.usage.output_tokens"]}) | add) as $out
    | $c | all(.completion_tokens == $out[.trace_id])' "spans-$m.jsonl" >/dev/null || fail "$m: the chat span's output_tokens isn't completion_tokens"
done
jq -s -e --slurpfile c calls-fixed.jsonl '
  (map(select(.name | startswith("chat"))) | map({(.trace_id): .attributes}) | add) as $a
  | $c | all(($a[.trace_id]["gen_ai.usage.reasoning.output_tokens"] == .reasoning_tokens)
             and ($a[.trace_id]["xai.usage.cost_usd"] == (.cost_in_usd_ticks / 10000000000)))' spans-fixed.jsonl >/dev/null \
  || fail "fixed: the chat span doesn't carry the response's reasoning tokens and cost"
jq -s -e 'map(select(.name | startswith("chat"))) | all(.attributes["gen_ai.usage.reasoning.output_tokens"] == null)' spans-plain.jsonl >/dev/null \
  || fail "plain: the chat span must carry no reasoning attribute"
jq -s -e 'map(.effort) == ["low", "high", "low", "high"]' calls-plain.jsonl >/dev/null || fail "the efforts must alternate call by call"

echo "== lib.sh figures from the check's lines"
. ./lib.sh
for m in plain fixed; do for e in low high; do effort_figures "$m" "$e"; [ "$n" = 2 ] || fail "$m-$e: figures counted $n calls"; done; done
rm -rf c
echo "CHECK PASSED: both modes run with the pinned packages, the chat span carries completion_tokens, the fix adds the reasoning tokens and the cost"
