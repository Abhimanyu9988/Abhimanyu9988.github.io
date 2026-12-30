# Splunk Observability Cloud reads: each invocation's spans from Splunk APM by trace ID. Sourced, never run alone.
# Needs SPLUNK_REALM and SPLUNK_API_TOKEN (read). The functions send with SPLUNK_ACCESS_TOKEN (ingest), from a Secret.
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
ATTR_JQ='def attr($n): (first(.. | objects | (if has($n) then .[$n] else empty end), (select(.key? == $n) | .value)) // null);
         def op: ((.operationName // .name // "") | tostring);'

# trace ID, function name -> "spans fn_spans process.runtime.version faas.coldstart": all spans Splunk APM returns for the
# trace, how many are the function's own invocation span (named after the function), and two of that span's attributes.
fn_span() {
  local items; items=$(trace_items "$1")
  jq -r --arg n "$2" "$ATTR_JQ"'
    (map(select(op == $n))) as $p
    | [length, ($p | length), (($p | first // {}) | attr("process.runtime.version") // "-" | tostring),
       (($p | first // {}) | attr("faas.coldstart") // "-" | tostring)] | @tsv' <<< "${items:-[]}" 2>/dev/null
}

# Waits until the function of every otel.tsv row of MODE has its invocation span in Splunk APM, or LIMIT seconds pass.
# Then reads every row once more, so a 0 is only recorded after the full wait. Writes spans-MODE.tsv: run, runtime,
# trace_id, spans, fn_spans, process.runtime.version, faas.coldstart, seconds from the invocation to that last read.
# reproduce.sh and fix.sh both call it right after their instrumented batches, with the same limit.
wait_spans() {   # seconds mode
  local limit=$1 mode=$2 t0 try all run v m tid at row
  t0=$(date +%s)
  for try in $(seq 1 40); do
    all=1
    while IFS=$'\t' read -r _ run v m _ _ _ tid at _; do
      [ "$m" = "$mode" ] || continue
      row=$(fn_span "$tid" "o-$v-$mode-r$run")
      [ "$(cut -f2 <<< "${row:-0}")" -ge 1 ] 2>/dev/null || { all=0; break; }
    done < otel.tsv
    [ "$all" = 1 ] && break
    [ $(( $(date +%s) - t0 + 20 )) -ge "$limit" ] && break
    sleep 20
  done
  : > "spans-$mode.tsv"
  while IFS=$'\t' read -r _ run v m _ _ _ tid at _; do
    [ "$m" = "$mode" ] || continue
    row=$(fn_span "$tid" "o-$v-$mode-r$run")
    [ -n "$row" ] || row="0	0	-	-"
    printf '%s\t%s\t%s\t%s\t%s\n' "$run" "$v" "$tid" "$row" "$(( $(date +%s) - at ))" >> "spans-$mode.tsv"
  done < otel.tsv
  echo "  Splunk APM read for $mode after $(( $(date +%s) - t0 ))s of waiting"
}
