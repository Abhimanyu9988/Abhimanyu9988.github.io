# Splunk Observability Cloud reads: the lab's cluster series, and each download's trace from Splunk APM by trace ID.
# Sourced, never run alone. Needs SPLUNK_REALM and SPLUNK_API_TOKEN. The signed URLs carry AWS's documented example key and a
# made-up session token, so printing what Splunk stores shows no real secret.
API="https://api.${SPLUNK_REALM}.signalfx.com"

wait_cluster() {   # seconds. Sets cluster to how many of the cluster's series Splunk holds.
  local t0=$(date +%s); cluster=0
  while [ $(( $(date +%s) - t0 )) -lt "$1" ]; do
    cluster=$(curl -sS --max-time 20 -G -H "X-SF-Token: $SPLUNK_API_TOKEN" "$API/v2/metrictimeseries" --data-urlencode "query=k8s.cluster.name:${LAB_NAME}" --data-urlencode "limit=1000" 2>/dev/null | jq -r '.count // (.results | length) // 0' 2>/dev/null || echo 0)
    [ "${cluster:-0}" -gt 0 ] && break
    sleep 15
  done
}

trace_items() {   # every span Splunk APM holds for a trace: the newest segment, then each segment
  local seg
  {
    curl -sS --max-time 20 -H "X-SF-Token: $SPLUNK_API_TOKEN" "$API/v2/apm/trace/$1/latest" 2>/dev/null | jq -c 'if type == "array" then . else [] end' 2>/dev/null
    for seg in $(curl -sS --max-time 20 -H "X-SF-Token: $SPLUNK_API_TOKEN" "$API/v2/apm/trace/$1/segments" 2>/dev/null | jq -r 'if type == "array" then .[] else empty end' 2>/dev/null); do
      curl -sS --max-time 20 -H "X-SF-Token: $SPLUNK_API_TOKEN" "$API/v2/apm/trace/$1/$seg" 2>/dev/null | jq -c 'if type == "array" then . else [] end' 2>/dev/null
    done
  } | jq -cs 'add // [] | unique_by(.spanId // .id // tostring)' 2>/dev/null
}

# A span attribute from Splunk's trace JSON, whichever shape the tags come in (a map, or a list of key/value pairs), and
# what a value shows: each of the three SigV4 values in clear, or all three as REDACTED. hit is true for a span if any string
# anywhere in it (any tag, event, log or status) holds the signature, the key ID or the token, even on its own: the whole-span scan.
ATTR_JQ='def attr($n): (first(.. | objects | (if has($n) then .[$n] else empty end), (select(.key? == $n) | .value)) // null);
         def op: ((.operationName // .name // "") | tostring);
         def s($n): (attr($n) // "" | tostring);
         def sig: test("X-Amz-Signature=[0-9a-f]{64}");
         def cred: test("X-Amz-Credential=<access-key>");
         def tok: test("X-Amz-Security-Token=IQoJb3JpZ2luX2VjEXAMPLELABTOKEN");
         def any_secret: (sig or cred or tok);
         def all_redacted: (test("X-Amz-Signature=REDACTED") and test("X-Amz-Credential=REDACTED") and test("X-Amz-Security-Token=REDACTED"));
         def loose: (sig or test("<access-key>") or test("IQoJb3JpZ2luX2VjEXAMPLELABTOKEN"));
         def hit: ([.. | strings | loose] | any);
         def where: . as $s | [paths(strings) as $p | select($s | getpath($p) | loose)
                    | ($s | getpath($p[:-1])) as $up
                    | if ($p[-1] == "value") and ($up | type) == "object" and ($up | has("key")) then ($up.key | tostring) else ($p | map(tostring) | join(".")) end];
         def b: if . then 1 else 0 end;'

ids() { sed -n "s/^$1 run=$2 .*trace_id=\([0-9a-f]\{32\}\).*/\1/p" "downloads-$2.txt" | sort -u; }

# One row per download trace in splunk-<run>.tsv:
#  1 trace_id 2 spans 3 client_found 4 client_secret 5 client_redacted 6 server_found 7 server_secret 8 server_redacted
#  9 client_debug_kept 10-12 url.full: sig cred tok 13 http.url any 14 url.query any 15 http.target any
#  16 spans with a value anywhere (whole-span scan) 17 server_debug_kept
splunk_read() {   # run label. Sets found and wanted.
  local run=$1 tid items
  : > "splunk-$run.tsv"; found=0; wanted=0
  for tid in $(ids DOWNLOAD "$run"); do
    wanted=$(( wanted + 1 ))
    items=$(trace_items "$tid")
    [ "$(jq 'length' <<< "${items:-[]}" 2>/dev/null || echo 0)" -gt 0 ] || continue
    found=$(( found + 1 ))
    jq -r --arg t "$tid" "$ATTR_JQ"'
      (map(select(attr("url.full") != null)) | first // null) as $c
      | (map(select(op | startswith("GET /download/"))) | first // null) as $v
      | ($c // {} | s("url.full")) as $uf | ($c // {} | s("http.url")) as $hu
      | ($v // {} | s("url.query")) as $uq | ($v // {} | s("http.target")) as $ht | ($v // {} | s("url.path")) as $up
      | [$t, length,
         ($c != null | b), (($c != null) and (($uf | any_secret) or ($hu | any_secret)) | b),
         (($c != null) and ($uf | all_redacted) and ($hu | all_redacted) | b),
         ($v != null | b), (($v != null) and (($uq | any_secret) or ($ht | any_secret)) | b),
         (($v != null) and ($uq | all_redacted) and ($ht | all_redacted) | b),
         (($c != null) and ($uf | test("^https://showmerit-presign-lab-receipts[.]s3[.]eu-central-1[.]amazonaws[.]com/receipts/[0-9]+[.]json[?]")) and ($uf | test("X-Amz-Date=[0-9]{8}T[0-9]{6}Z")) and ($uf | test("X-Amz-Expires=300")) | b),
         ($uf | sig | b), ($uf | cred | b), ($uf | tok | b), ($hu | any_secret | b), ($uq | any_secret | b), ($ht | any_secret | b),
         (map(select(hit)) | length),
         (($v != null) and ($up | test("^/download/receipts/[0-9]+[.]json$")) and ($ht | test("^/download/receipts/[0-9]+[.]json[?]")) and ($uq | test("X-Amz-Date=[0-9]{8}T[0-9]{6}Z")) and ($uq | test("X-Amz-Expires=300")) | b)] | @tsv' <<< "$items" >> "splunk-$run.tsv"
  done
}

failed_read() {   # run label: the failed download's trace. Sets failed_found and failed_hits, and failed_where to where the values are.
  local tid items; failed_found=0; failed_hits=0; failed_where=""
  tid=$(ids FAILED "$1" | head -1)
  [ -n "$tid" ] || return 0
  items=$(trace_items "$tid")
  [ "$(jq 'length' <<< "${items:-[]}" 2>/dev/null || echo 0)" -gt 0 ] || return 0
  failed_found=1
  failed_hits=$(jq "$ATTR_JQ"'map(select(hit)) | length' <<< "$items")
  failed_where=$(jq -r "$ATTR_JQ"'[.[] | op as $o | where[] | "\($o): \(.)"] | unique | join("; ")' <<< "$items" | cut -c1-400)
}

wait_traces() {   # seconds, run labels... Reads until Splunk returns every trace ID of every run, or time runs out.
  local limit=$1 t0=$(date +%s) run all try; shift
  for try in $(seq 1 30); do
    all=1
    for run in "$@"; do
      splunk_read "$run"; [ "$found" -eq "$wanted" ] && [ "$wanted" -gt 0 ] || all=0
      failed_read "$run"; [ "$failed_found" = 1 ] || all=0
    done
    [ "$all" = 1 ] && return 0
    [ $(( $(date +%s) - t0 + 20 )) -ge "$limit" ] && return 1
    sleep 20
  done
  return 1
}

sum_col() { awk -F'\t' -v c="$2" '{ s += $c } END { print s + 0 }' "splunk-$1.tsv"; }

report_run() {   # run label: the HERO_MEASURE lines from splunk-<run>.tsv and the failed download's trace
  local run=$1 n spans wanted
  n=$(wc -l < "splunk-$run.tsv" | tr -d ' ')
  wanted=$(ids DOWNLOAD "$run" | wc -l | tr -d ' ')
  spans=$(awk -F'\t' '{ s += $2 } END { if (NR) printf "%.1f", s / NR; else print 0 }' "splunk-$run.tsv")
  failed_read "$run"
  echo "$run in Splunk APM: $n of $wanted download traces, $spans spans each; client spans $(sum_col "$run" 3), server spans $(sum_col "$run" 6); url.full shows signature $(sum_col "$run" 10), credential $(sum_col "$run" 11), token $(sum_col "$run" 12); a value in http.url $(sum_col "$run" 13), url.query $(sum_col "$run" 14), http.target $(sum_col "$run" 15); spans with a value anywhere $(sum_col "$run" 16)"
  echo "$run failed download: trace in Splunk $failed_found, spans with a value anywhere $failed_hits${failed_where:+, in }$failed_where"
  echo "HERO_MEASURE: splunk_traces_found[$run]=$n"
  echo "HERO_MEASURE: splunk_spans_per_trace[$run]=$spans"
  echo "HERO_MEASURE: trace_spans_with_secret[$run]=$(sum_col "$run" 16)"
  echo "HERO_MEASURE: client_spans_with_secret[$run]=$(sum_col "$run" 4)"
  echo "HERO_MEASURE: server_spans_with_secret[$run]=$(sum_col "$run" 7)"
  echo "HERO_MEASURE: client_spans_redacted[$run]=$(sum_col "$run" 5)"
  echo "HERO_MEASURE: server_spans_redacted[$run]=$(sum_col "$run" 8)"
  echo "HERO_MEASURE: client_spans_debug_kept[$run]=$(sum_col "$run" 9)"
  echo "HERO_MEASURE: server_spans_debug_kept[$run]=$(sum_col "$run" 17)"
  [ "$failed_found" = 1 ] && echo "HERO_MEASURE: failed_download_spans_with_secret[$run]=$failed_hits"
  return 0
}

show_one() {   # run label: url.full and url.query exactly as Splunk APM returns them for the run's first trace
  local tid; tid=$(head -1 "splunk-$1.tsv" | cut -f1)
  [ -n "$tid" ] || return 0
  trace_items "$tid" | jq -r "$ATTR_JQ"'
    "  url.full    = " + ((map(select(attr("url.full") != null)) | first // {}) | s("url.full")),
    "  url.query   = " + ((map(select(op | startswith("GET /download/"))) | first // {}) | s("url.query")),
    "  span names  = " + (map(op) | join(", "))' 2>/dev/null | cut -c1-420
}
