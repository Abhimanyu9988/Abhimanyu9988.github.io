# Splunk Observability Cloud reads: each traced upload's spans from Splunk APM by trace ID. Sourced, never run alone.
# Needs SPLUNK_REALM and SPLUNK_API_TOKEN (read). The otel pod sends with SPLUNK_ACCESS_TOKEN (ingest), from a Secret.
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

# trace ID -> "spans hits storage_class": all spans Splunk APM returns for the trace, how many are the S3 call that creates
# the object (S3.PutObject, S3.CreateMultipartUpload or S3.CopyObject), and that span's aws.s3.storage_class ("-" if none)
WRITE='PutObject|CreateMultipartUpload|CopyObject'
span_class() {
  local items; items=$(trace_items "$1")
  jq -r --arg w "$WRITE" "$ATTR_JQ"'
    (map(select(op | test($w)))) as $p
    | [length, ($p | length), (($p | first // {}) | attr("aws.s3.storage_class") // "-" | tostring)] | @tsv' <<< "${items:-[]}" 2>/dev/null
}

# Reads every TRACE line of otel-<run>.txt until Splunk APM returns its write span, or time runs out.
# Writes splunk-<run>.tsv: object key, trace_id, spans, write spans, aws.s3.storage_class.
wait_spans() {   # seconds, run
  local limit=$1 run=$2 t0 try all key tid row
  t0=$(date +%s)
  for try in $(seq 1 20); do
    all=1; : > "splunk-$run.tsv"
    while read -r key tid; do
      row=$(span_class "$tid")
      [ -n "$row" ] && [ "$(cut -f2 <<< "$row")" -ge 1 ] 2>/dev/null || { all=0; row="0	0	-"; }
      printf '%s\t%s\t%s\n' "$key" "$tid" "$row" >> "splunk-$run.tsv"
    done < <(sed -n "s/^TRACE run=$run key=\([a-z0-9/]*\) trace_id=\([0-9a-f]\{32\}\)$/\1 \2/p" "otel-$run.txt")
    [ "$all" = 1 ] && [ -s "splunk-$run.tsv" ] && return 0
    [ $(( $(date +%s) - t0 + 20 )) -ge "$limit" ] && return 1
    sleep 20
  done
  return 1
}
