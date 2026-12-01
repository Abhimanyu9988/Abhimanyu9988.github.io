# Splunk Observability Cloud reads used by fix.sh: traces from APM by trace ID. Sourced, never run alone. Needs SPLUNK_REALM and SPLUNK_API_TOKEN.
API="https://api.${SPLUNK_REALM}.signalfx.com"
trace_items() {   # every span Splunk APM holds for a trace: the newest segment, then each segment
  local seg
  {
    curl -sS --max-time 20 -H "X-SF-Token: $SPLUNK_API_TOKEN" "$API/v2/apm/trace/$1/latest" 2>/dev/null | jq -c 'if type == "array" then . else [] end' 2>/dev/null
    for seg in $(curl -sS --max-time 20 -H "X-SF-Token: $SPLUNK_API_TOKEN" "$API/v2/apm/trace/$1/segments" 2>/dev/null | jq -r 'if type == "array" then .[] else empty end' 2>/dev/null); do
      curl -sS --max-time 20 -H "X-SF-Token: $SPLUNK_API_TOKEN" "$API/v2/apm/trace/$1/$seg" 2>/dev/null | jq -c 'if type == "array" then . else [] end' 2>/dev/null
    done
  } | jq -cs 'add // [] | unique_by(.spanId // .id // tostring)' 2>/dev/null
}

# A span attribute from Splunk's trace JSON, whichever shape the tags come in (a map, or a list of key/value pairs).
ATTR_JQ='def attr($n): (first(.. | objects | (if has($n) then .[$n] else empty end), (select(.key? == $n) | .value)) // null) | (tonumber? // .);
         def op: ((.operationName // .name // "") | tostring);
         def failed: ((attr("error") | tostring) == "true") or ((attr("otel.status_code") | tostring) == "ERROR");'

splunk_read() {   # mode. Reads every trace ID the run's model calls had from Splunk APM. Sets sp_found and sp_wanted, and writes
                  # splunk-<mode>.tsv, one row per trace: trace_id, task, spans, chat spans without an error, chat spans with an error
                  # (a failed call's span; it has no STEP line), execute_tool spans, invoke_agent spans, and
                  # from the invoke_agent span: gen_ai.usage.input_tokens, gen_ai.usage.output_tokens, xai.usage.cost_usd (-1 when absent)
  local mode=$1 tid task items shown=0
  : > "splunk-$mode.tsv"; sp_found=0; sp_wanted=0
  while IFS=$'\t' read -r tid task; do
    sp_wanted=$(( sp_wanted + 1 ))
    items=$(trace_items "$tid")
    [ "$(jq 'length' <<< "${items:-[]}" 2>/dev/null || echo 0)" -gt 0 ] || { printf '%s\t%s\t0\t0\t0\t0\t0\t-1\t-1\t-1\n' "$tid" "$task" >> "splunk-$mode.tsv"; continue; }
    sp_found=$(( sp_found + 1 ))
    [ "$shown" = 0 ] && { shown=1; echo "$mode: one span as Splunk APM returns it (keys only): $(jq -c '.[0] | keys' <<< "$items" | cut -c1-300)"; }
    jq -r --arg t "$tid" --arg k "$task" "$ATTR_JQ"'
      (map(select(op | startswith("invoke_agent"))) | first // {}) as $a
      | [$t, $k, length, (map(select((op | startswith("chat")) and (failed | not))) | length), (map(select((op | startswith("chat")) and failed)) | length),
         (map(select(op | startswith("execute_tool"))) | length),
         (map(select(op | startswith("invoke_agent"))) | length),
         ($a | attr("gen_ai.usage.input_tokens") // -1), ($a | attr("gen_ai.usage.output_tokens") // -1), ($a | attr("xai.usage.cost_usd") // -1)] | @tsv' <<< "$items" >> "splunk-$mode.tsv"
  done < <(jq -r '[.trace_id, .task] | @tsv' "steps-$mode.jsonl" | sort -u)
}

splunk_ops() {   # mode: the span names Splunk APM holds for the run's first task, in start order, to show the trace's shape
  local tid; tid=$(jq -r 'select(.task == 1) | .trace_id' "steps-$1.jsonl" | head -1)
  [ -n "$tid" ] && trace_items "$tid" | jq -r "$ATTR_JQ"'sort_by(.startTime // .start_time // 0) | map(op) | join(" > ")' 2>/dev/null | cut -c1-600
}
