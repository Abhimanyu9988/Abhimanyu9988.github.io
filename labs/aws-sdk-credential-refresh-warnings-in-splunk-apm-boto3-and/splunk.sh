# Splunk Observability Cloud reads: each refresh-failure span from Splunk APM by trace ID. Sourced, never run alone.
# Needs SPLUNK_REALM and SPLUNK_API_TOKEN (read). The apps send with SPLUNK_ACCESS_TOKEN (ingest), from a Secret.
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

# trace ID -> "spans status": how many spans named aws.credentials.refresh_failed with an error status Splunk APM returns
# for the trace (error: true, or otel.status_code ERROR), and that span's status ("-" when none).
refresh_span() {
  local items; items=$(trace_items "$1")
  jq -r "$ATTR_JQ"'
    (map(select(op == "aws.credentials.refresh_failed"))) as $p
    | ($p | map(select((attr("error") | tostring) == "true" or (attr("otel.status_code") | tostring) == "ERROR"))) as $e
    | [($e | length), ((($e | first) // ($p | first) // {}) | attr("otel.status_code") // "-" | tostring)] | @tsv' <<< "${items:-[]}" 2>/dev/null
}

# Reads every traces.tsv row (name, second, trace ID) until Splunk APM returns its span, or LIMIT seconds pass, then reads
# each once more, so a 0 is only recorded after the full wait. Writes spans.tsv: name, second, trace ID, error spans,
# status, seconds from the span to that last read.
wait_spans() {   # seconds
  local limit=$1 t0 try all n at tid row now
  t0=$(date +%s)
  for try in $(seq 1 30); do
    all=1
    while IFS=$'\t' read -r n at tid; do
      row=$(refresh_span "$tid")
      [ "$(cut -f1 <<< "${row:-0}")" -ge 1 ] 2>/dev/null || { all=0; break; }
    done < traces.tsv
    [ "$all" = 1 ] && break
    [ $(( $(date +%s) - t0 + 20 )) -ge "$limit" ] && break
    sleep 20
  done
  : > spans.tsv
  while IFS=$'\t' read -r n at tid; do
    row=$(refresh_span "$tid"); [ -n "$row" ] || row="0	-"
    printf '%s\t%s\t%s\t%s\t%s\n' "$n" "$at" "$tid" "$row" "$(( $(date +%s) - t0 ))" >> spans.tsv
  done < traces.tsv
  echo "  Splunk APM read after $(( $(date +%s) - t0 ))s of waiting"
}
