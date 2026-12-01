# metrics_match, sourced by lib.sh. Never run alone. The totals the app recorded in its own metrics (the METRICS line, from the
# in-process reader) against the sums of its STEP and TOOL lines. It checks the app's bookkeeping, not what Splunk stored.
metrics_match() {   # mode: the totals the app sent as metrics (for the Splunk dashboard) against the sums of its STEP and TOOL lines
  local m; m=$(sed -n 's/^METRICS //p' "log-$1.txt")
  [ -n "$m" ] || { echo "$1: no METRICS line"; METRICS_OK=0; return; }
  echo "$1: metrics sent: $(jq -c 'with_entries(select(.key | test("step|tool_calls") | not))' <<< "$m")"
  if jq -s --argjson m "$m" --slurpfile tools "tools-$1.jsonl" '
      (map(.prompt_tokens - .cached_tokens) | add) == $m["agent.usage.tokens.input"]
      and (map(.cached_tokens) | add) == $m["agent.usage.tokens.cached_input"]
      and (map(.completion_tokens) | add) == $m["agent.usage.tokens.answer"]
      and (map(.reasoning_tokens) | add) == $m["agent.usage.tokens.reasoning"]
      and length == $m["agent.model_calls.ok"]
      and (group_by(.step) | all((map(.prompt_tokens) | add) == $m["agent.step.prompt_tokens." + (.[0].step | tostring)]))
      and ($tools | length) == ([$m | to_entries[] | select(.key | startswith("agent.tool_calls.")) | .value] | add // 0)
      and (((map(.cost_in_usd_ticks // 0) | add) / 10000000000 * 1000000 | round) == ($m["agent.usage.cost_usd"] * 1000000 | round))' \
      -e "steps-$1.jsonl" >/dev/null; then
    echo "$1: metrics match the STEP lines: yes"; METRICS_OK=1
  else
    echo "$1: metrics match the STEP lines: no"; METRICS_OK=0
  fi
}

