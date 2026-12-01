# Shared by reproduce.sh, fix.sh and check.sh. Sourced, never run alone.
# A run = the agent pod in one MODE (plain or fixed): 4 tasks, each the same on-call question, answered by grok-4.7 calling three
# local tools in a loop, every model call traced by the official OpenTelemetry OpenAI instrumentation and sent to the Splunk agent on
# the node. The pod prints one STEP line per model call (xAI's usage and the chat span's trace ID), one TOOL line per tool call, one
# TASK line per task and one SPAN line per span. Everything is measured from those lines with jq and awk.
export LC_ALL=C
. ./metrics.sh                  # metrics_match: the app's metric totals against its STEP and TOOL lines

start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }
why() { kubectl -n demo get pods -o wide | tail -6; kubectl -n demo get events --sort-by=.lastTimestamp | tail -6 | cut -c1-180; kubectl -n demo logs "$1" --tail=15 2>/dev/null | cut -c1-240; }

split_lines() {   # mode: the pod's log into steps-, tools-, tasks- and spans-<mode>.jsonl
  sed -n 's/^STEP //p' "log-$1.txt" > "steps-$1.jsonl"
  sed -n 's/^TOOL //p' "log-$1.txt" > "tools-$1.jsonl"
  sed -n 's/^TASK //p' "log-$1.txt" > "tasks-$1.jsonl"
  sed -n 's/^SPAN //p' "log-$1.txt" > "spans-$1.jsonl"
}

agent_run() {   # mode (plain or fixed), seconds allowed. Leaves log-<mode>.txt and the jsonl files.
  local mode=$1 pod="agent-$1"
  kubectl -n demo delete pod "$pod" --ignore-not-found --wait=true >/dev/null 2>&1
  kubectl apply -f k8s/10-app.yaml -f k8s/11-telemetry.yaml -f k8s/12-tools.yaml >/dev/null || fail "could not store the app"
  sed -e "s/agent-MODE/$pod/" -e "s/value: \"MODE\"/value: \"$mode\"/" -e "s/value: \"RUN\"/value: \"$mode\"/" \
      -e "s/value: \"LAB_ENV\"/value: \"$LAB_NAME\"/" k8s/20-agent.yaml | kubectl apply -f - >/dev/null || fail "could not start $pod"
  date +%s > "start-$mode.txt"
  kubectl -n demo wait pod/"$pod" --for=jsonpath='{.status.phase}'=Succeeded --timeout="$(cap "$2" 120)s" >/dev/null || { why "$pod"; fail "$pod did not finish"; }
  date +%s > "end-$mode.txt"
  kubectl -n demo logs "$pod" > "log-$mode.txt" 2>/dev/null
  split_lines "$mode"
  grep '^ERROR ' "log-$mode.txt" | head -3 | cut -c1-300
  grep '^DONE ' "log-$mode.txt" || fail "$pod printed no DONE line"
  echo "$mode: $(wc -l < "tasks-$mode.jsonl") tasks, $(wc -l < "steps-$mode.jsonl") model calls, $(wc -l < "tools-$mode.jsonl") tool calls, $(wc -l < "spans-$mode.jsonl") spans printed, in $(( $(cat "end-$mode.txt") - $(cat "start-$mode.txt") )) s including pip install"
  metrics_match "$mode"
}

show_steps() {   # mode: every model call, raw, as xAI reported it, then each task's totals
  echo "$1: per model call, as xAI reported it:"
  echo "  (task.step ms | prompt cached new completion reasoning total apart | billed ticks | chat span in/out | tools asked for${2:+ | trace})"
  jq -r --arg t "${2:-}" '"  \(.task).\(.step) \(.ms) | \(.prompt_tokens) \(.cached_tokens) \(.prompt_tokens - .cached_tokens) \(.completion_tokens) \(.reasoning_tokens) \(.total_tokens) \(.reasoning_apart) | \(.cost_in_usd_ticks) | \(.span_input_tokens)/\(.span_output_tokens) | \(.tool_calls | join(",") | if . == "" then "answer" else . end)\(if $t != "" then " | " + .trace_id else "" end)"' "steps-$1.jsonl"
  echo "$1: model calls that returned an error, by task: $(sed -n 's/^ERROR //p' "log-$1.txt" | jq -sr 'group_by(.task) | map("task \(.[0].task): \(length)") | join(", ") | if . == "" then "none" else . end')"
  echo "$1: per task:"
  jq -r '"  task \(.task): \(.steps) model calls, tools \(.tools | join(",")), prompt \(.prompt_tokens) (cached \(.cached_tokens)), completion \(.completion_tokens), reasoning \(.reasoning_tokens), billed USD \(.cost_in_usd_ticks / 10000000000) | answer: \(.answer[0:110])"' "tasks-$1.jsonl"
}

run_figures() {   # mode. Prints the figures lines and sets the shell variables the HERO lines read.
  local mode=$1 out
  out=$(jq -sr --slurpfile tasks "tasks-$mode.jsonl" --slurpfile tools "tools-$mode.jsonl" --slurpfile spans "spans-$mode.jsonl" '
    def r1: (. * 10 | round) / 10;  def r2: (. * 100 | round) / 100;  def r4: (. * 10000 | round) / 10000;
    def avg: if length == 0 then -1 else add / length end;
    def pct(a; b): if b > 0 then a / b * 100 | r1 else -1 end;
    (group_by(.task) | map(sort_by(.step))) as $t
    | ($tasks | map(select(.finish_reason != "error" and .steps > 0))) as $ok
    | ($t | map(length)) as $calls
    | ($t | map(select(length >= 2) | (.[-1].prompt_tokens / .[0].prompt_tokens))) as $g
    | ($t | map([.[:-1][].prompt_tokens] | add // 0) | add // 0) as $resent
    | (map(.prompt_tokens) | add // 0) as $prompt
    | (map(.cached_tokens) | add // 0) as $cached
    | ($tasks | map(.cost_in_usd_ticks / 10000000000 * 1000)) as $usd
    | ($t | map(select(length >= 2) | ((.[-1].cost_in_usd_ticks // 0) / ((.[0].cost_in_usd_ticks // 0) | if . == 0 then 1 else . end)))) as $cg
    | ($t | map(.[0])) as $first | ($t | map(.[1:][])) as $later
    | ($t | map(. as $s | [range(1; $s | length) | {resent: $s[. - 1].prompt_tokens, cached: $s[.].cached_tokens}]) | add // []) as $rc
    | [ ($ok | length), ($calls | avg | r1), ($calls | min // -1), ($calls | max // -1),
        ($tools | length), ($g | avg | r2), ($g | min // -1 | r2), ($g | max // -1 | r2),
        (if $prompt > 0 then $resent / $prompt * 100 | r1 else -1 end),
        (if $prompt > 0 then $cached / $prompt * 100 | r1 else -1 end),
        ($usd | avg | r4), ($usd | min // -1 | r4), ($usd | max // -1 | r4),
        ($t | map(.[0].prompt_tokens) | avg | r1), ($t | map(.[-1].prompt_tokens) | avg | r1),
        (map(.prompt_tokens - .cached_tokens) | avg | r1), ($cg | avg | r2),
        ($t | map(map(.trace_id) | unique | length) | avg | r2),
        ($spans | map(select(.name | startswith("execute_tool"))) | length),
        ($spans | map(select(.name | startswith("invoke_agent"))) | length),
        ($ok | map(select(.answer != "")) | length),
        pct($first | map(.cached_tokens) | add // 0; $first | map(.prompt_tokens) | add // 0),
        pct($later | map(.cached_tokens) | add // 0; $later | map(.prompt_tokens) | add // 0),
        pct($rc | map(.cached) | add // 0; $rc | map(.resent) | add // 0),
        ($usd | map(. / 1000) | avg | r4), ($usd | map(. / 1000) | min // -1 | r4), ($usd | map(. / 1000) | max // -1 | r4),
        ($first | map(.cached_tokens) | avg | r1) ] | @tsv' "steps-$mode.jsonl")
  read -r n_tasks calls_avg calls_min calls_max n_tools growth g_min g_max resent cached_pct usd u_min u_max p_first p_last new_avg cost_growth traces_local tool_spans_local agent_spans_local answered cached_first cached_later cached_of_resent task_usd t_min t_max cached_first_avg <<< "$out"
  failed=$(grep -c '^ERROR ' "log-$mode.txt" || true)
  echo "$mode: $n_tasks tasks ($answered answered), model calls per task avg $calls_avg (min $calls_min, max $calls_max), $n_tools tool calls in all, failed calls $failed"
  echo "$mode: prompt tokens on a task's first call avg $p_first, on its last call avg $p_last; last over first avg $growth x (min $g_min, max $g_max); new (uncached) prompt tokens per call avg $new_avg"
  echo "$mode: $resent % of the run's prompt tokens were already sent in an earlier call of the same task; xAI billed $cached_pct % of prompt tokens as cached; last call's billed cost over first call's avg $cost_growth x"
  echo "$mode: cached share of prompt tokens on each task's first call $cached_first % (avg $cached_first_avg cached tokens; each task's messages start with its own ticket ID), on its later calls $cached_later %; cached tokens on later calls over the context resent from the call before $cached_of_resent %"
  echo "$mode: billed USD per task avg $task_usd (min $t_min, max $t_max), per 1,000 tasks avg $usd (min $u_min, max $u_max); in the app's own spans: $traces_local trace IDs per task, $tool_spans_local execute_tool spans, $agent_spans_local invoke_agent spans"
}

hero_lines() {   # mode: the HERO_MEASURE lines for the figures just printed
  echo "HERO_MEASURE: model_calls_per_task[$1]=$calls_avg"
  echo "HERO_MEASURE: input_growth_x[$1]=$growth"
  echo "HERO_MEASURE: resent_input_pct[$1]=$resent"
  echo "HERO_MEASURE: cached_input_pct[$1]=$cached_pct"
  echo "HERO_MEASURE: billed_usd_per_1000_tasks[$1]=$usd"
  echo "HERO_MEASURE: calls_failed[$1]=$failed"
}
