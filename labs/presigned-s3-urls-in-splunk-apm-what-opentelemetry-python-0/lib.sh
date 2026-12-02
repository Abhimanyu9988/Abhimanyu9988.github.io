# Shared by reproduce.sh and fix.sh: the clock, starting a run and the downloads. Sourced, never run alone.
# One run = a fresh orders pod on one virtualenv (OTEL_PY), then 5 presigned S3 downloads through its proxy, each its own trace,
# and one download through the route whose endpoint refuses the connection.
# Runs: b2-1 and b2-2 (OpenTelemetry Python 0.66b2) in reproduce.sh, b3-1 and b3-2 (0.66b3) in fix.sh.
export LC_ALL=C
DOWNLOADS=5

start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }

newest() { kubectl -n demo get pods -l app=orders --field-selector=status.phase=Running --sort-by=.metadata.creationTimestamp -o name | tail -1; }
why() { kubectl -n demo get pods -o wide | tail -6; kubectl -n demo get events --sort-by=.lastTimestamp | tail -8 | cut -c1-180; kubectl -n demo logs deploy/orders --tail=20 | cut -c1-200; }

# Each run has its own receipt numbers, so no line can mix runs: b2-1 from 101, b2-2 from 201, b3-1 from 301, b3-2 from 401.
first_id() { case "$1" in b2-1) echo 101 ;; b2-2) echo 201 ;; b3-1) echo 301 ;; b3-2) echo 401 ;; esac; }
version_of() { case "$1" in b2-*) echo 0.66b2 ;; b3-*) echo 0.66b3 ;; esac; }

# A fresh orders pod on one virtualenv, then proof of what that pod really runs: its command, settings and the
# OpenTelemetry packages its Python imports (pip metadata from inside the running pod).
start_run() {   # run label, seconds allowed
  local v; v=$(version_of "$1")
  kubectl -n demo set env deployment/orders "OTEL_PY=$v" "LAB_RUN=$1" >/dev/null || fail "could not set orders"
  kubectl -n demo rollout status deploy/orders --timeout="$(cap "$2" 200)s" >/dev/null || { why; fail "orders did not roll out"; }
  # The old pod stays in the Service for a moment while it terminates, and a request it takes then is cut off (the rehearsal
  # lost one download that way). Wait until only the new pod is left.
  local i
  for i in $(seq 1 30); do
    [ "$(kubectl -n demo get pods -l app=orders --no-headers 2>/dev/null | wc -l)" -eq 1 ] && break
    sleep 2
  done
  sleep 2
  local o; o=$(newest)
  [ "$(kubectl -n demo exec "$o" -- printenv OTEL_PY)" = "$v" ] || fail "orders is not on $v"
  local pkgs
  pkgs=$(kubectl -n demo exec "$o" -- sh -c "/lab/venv-$v/bin/pip list --format=freeze 2>/dev/null | grep -E '^opentelemetry-(util-http|instrumentation-wsgi|instrumentation-requests|instrumentation-flask|sdk)=='" | tr '\n' ' ')
  echo "$1: ${o#pod/}, OTEL_PY=$v, $(kubectl -n demo exec "$o" -- printenv OTEL_SEMCONV_STABILITY_OPT_IN | sed 's/^/OTEL_SEMCONV_STABILITY_OPT_IN=/'), pid 1: $(kubectl -n demo exec "$o" -- sh -c 'tr "\0" " " < /proc/1/cmdline' | cut -c1-120)"
  echo "$1 packages: $pkgs"
  local util wsgi
  util=$(grep -oE 'opentelemetry-util-http==0\.66b[0-9]+' <<< "$pkgs" | sed 's/.*b//')
  wsgi=$(grep -oE 'opentelemetry-instrumentation-wsgi==0\.66b[0-9]+' <<< "$pkgs" | sed 's/.*b//')
  [ -n "$util" ] && [ "$util" = "$wsgi" ] && [ "0.66b$util" = "$v" ] || fail "$1: the pod's packages don't match $v (util-http b${util:-?}, wsgi b${wsgi:-?})"
  echo "HERO_MEASURE: otel_contrib_patch[$1]=$util"
}

client() {   # the client pod, started once
  kubectl -n demo get pod client >/dev/null 2>&1 && return 0
  sed "s/APP_NODE/$APP_NODE/" k8s/20-load.yaml | kubectl apply -f - >/dev/null || fail "could not start the client"
  kubectl -n demo wait pod/client --for=condition=Ready --timeout="$(cap 120 200)s" >/dev/null || { why; fail "the client pod did not start"; }
}

# Five downloads, one at a time. Saves downloads-<run>.txt, the lab's own record of each trace ID, for the Splunk reads.
drive_run() {   # run label
  client
  kubectl -n demo exec client -- timeout 150 python /drive/drive.py "$1" "$(first_id "$1")" "$DOWNLOADS" > "downloads-$1.txt" 2>&1
  grep -m1 '^SIGNED' "downloads-$1.txt" || true
  grep -E '^(DOWNLOAD|FAILED)' "downloads-$1.txt" | sed 's/ trace_id=\([0-9a-f]\{8\}\)[0-9a-f]*/ trace_id=\1.../' | head -"$(( DOWNLOADS + 1 ))"
  local ok s3 n
  n=$(grep -c "^DOWNLOAD run=$1 .*trace_id=[0-9a-f]\{32\}" "downloads-$1.txt" || true)
  ok=$(grep -c "^DOWNLOAD run=$1 .* http=200 " "downloads-$1.txt" || true)
  s3=$(grep "^DOWNLOAD run=$1 " "downloads-$1.txt" | sed -n 's/.* s3_status=\([0-9]*\).*/\1/p' | sort | uniq -c | sort -rn | awk 'NR==1 {print $2}')
  echo "HERO_MEASURE: downloads_answered[$1]=${ok:-0}"
  echo "HERO_MEASURE: s3_status[$1]=${s3:-0}"
  [ "${n:-0}" -gt 0 ] || fail "$1: no download returned a trace ID"
}
