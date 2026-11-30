# Splunk Observability Cloud reads used by fix.sh: traces from APM by trace ID. Sourced, never run alone. Needs SPLUNK_REALM and SPLUNK_API_TOKEN.
API="https://api.${SPLUNK_REALM}.signalfx.com"
STREAM="https://stream.${SPLUNK_REALM}.signalfx.com"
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
ATTR_JQ='def attr($n): (first(.. | objects | (if has($n) then .[$n] else empty end), (select(.key? == $n) | .value)) // null) | (tonumber? // .);'

splunk_read() {   # mode. Reads every call's trace from Splunk APM. Sets sp_found, and writes splunk-<mode>.tsv:
                  # trace_id, effort, and from the chat span: output_tokens, reasoning.output_tokens, xai.usage.cost_usd
  local mode=$1 tid effort items
  : > "splunk-$mode.tsv"; sp_found=0
  while IFS=$'\t' read -r tid effort; do
    items=$(trace_items "$tid")
    [ "$(jq 'length' <<< "${items:-[]}" 2>/dev/null || echo 0)" -gt 0 ] || { printf '%s\t%s\t-1\t-1\t-1\n' "$tid" "$effort" >> "splunk-$mode.tsv"; continue; }
    sp_found=$(( sp_found + 1 ))
    [ "$sp_found" = 1 ] && echo "$mode: one span as Splunk APM returns it (keys only): $(jq -c '.[0] | keys' <<< "$items" | cut -c1-300)"
    jq -r --arg t "$tid" --arg e "$effort" "$ATTR_JQ"'
      (map(select(((.operationName // .name // "") | tostring) | startswith("chat"))) | first // {}) as $chat
      | [$t, $e, ($chat | attr("gen_ai.usage.output_tokens") // -1), ($chat | attr("gen_ai.usage.reasoning.output_tokens") // -1),
         ($chat | attr("xai.usage.cost_usd") // -1)] | @tsv' <<< "$items" >> "splunk-$mode.tsv"
  done < <(jq -r '[.trace_id, .effort] | @tsv' "calls-$mode.jsonl")
}
