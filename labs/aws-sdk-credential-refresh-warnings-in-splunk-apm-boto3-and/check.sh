#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS is paid for. No secrets, no AWS.
# 1. Syntax of every script and manifest, and of the app files as the pods get them.
# 2. The same images, sidecar, install.sh and clients as the lab, as Docker containers (lib.sh, BACKEND=docker): moto 5.2.7,
#    the four clients with the outage of reproduce.sh, runs r1 and r2, and the two new SDKs with the warning-to-span hook
#    of fix.sh, runs r1 and r2, all at once. No Splunk token here, so the hook makes its spans and prints their trace IDs
#    without sending them. Runs r1 and r2 must agree on which calls failed; what each SDK does is printed, not assumed.
# 3. The Splunk APM span reader (splunk.sh) on the two shapes Splunk's trace JSON uses for tags.
set -euo pipefail
cd "$(dirname "$0")"
for f in lib.sh splunk.sh reproduce.sh fix.sh cleanup.sh; do bash -n "$f"; done
python3 -c 'import yaml' 2>/dev/null || pip install -q pyyaml
mkdir -p c/app
python3 - <<'PY'
import yaml
docs = [d for p in ("k8s/05-moto.yaml", "k8s/10-app.yaml", "k8s/11-sidecar.yaml", "k8s/12-hook.yaml", "k8s/20-pod.yaml") for d in yaml.safe_load_all(open(p)) if d]
for d in docs:
    if d["kind"] == "ConfigMap":
        for name, body in d["data"].items():
            open(f"c/app/{name}", "w").write(body)
pod = next(d for d in docs if d["kind"] == "Pod")
print("pod containers:", [(c["name"], c["image"]) for c in pod["spec"]["containers"]])
PY
for f in cred.sh app.sh install.sh; do sh -n "c/app/$f"; done
python3 -m py_compile c/app/credsrv.py c/app/client.py c/app/otelhook.py
node --check c/app/client.mjs && node --check c/app/otelhook.mjs

echo "== 2. moto and the clients in Docker"
export BACKEND=docker LAB_NAME=check
. ./lib.sh
docker network create credlab >/dev/null
for i in python:3.13-slim node:24.24.0-slim; do for t in 1 2 3; do docker pull -q "$i" >/dev/null && break; sleep 10; done; done
docker run -d --name moto --network credlab python:3.13-slim sh -c \
  "pip install -q --disable-pip-version-check --root-user-action=ignore 'moto[server]==5.2.7' && exec moto_server -H 0.0.0.0 -p 5000" >/dev/null
NAMES=""
for r in 1 2; do for c in $CLIENTS; do
  start_client "$c-r$r" "$c" repro 0 fake "$LIFETIME" "$FAIL_AT" 0 "$RUN_S" sqs; NAMES="$NAMES $c-r$r"
done; done
for r in 1 2; do for c in $NEW_CLIENTS; do
  start_client "$c-fix-r$r" "$c" fix 1 fake "$LIFETIME" "$FAIL_AT" 0 "$FIX_RUN_S" sqs; NAMES="$NAMES $c-fix-r$r"
done; done
if ! wait_done "$NAMES" 1080; then
  for n in $NAMES; do echo "  $n: $(docker logs "$n" 2>&1 | tail -2 | tr '\n' ' ' | cut -c1-200)"; done
  echo "CHECK FAILED: not every client finished"; exit 1
fi
bad=0
for r in 1 2; do for c in $CLIENTS; do
  n="$c-r$r"; save "$n"
  read -r pc pok calls good errs other fe creds warns fw <<< "$(summarize "$n" "$FAIL_AT")"
  v=$(version_ok "$n" "$c")
  echo "$n: $(version_line "$n") (as expected: $v)"
  echo "  before: $pok of $pc ok; outage: $calls calls, $errs failed for credentials (first at second $fe), $other otherwise, endpoint $creds times, $warns warnings (first at second $fw)"
  distinct_warns "$n" "$FAIL_AT" | sed 's/^/    /'
  l=$(first_line "$n" '^CALL t=[0-9]+ err='); [ -n "$l" ] && echo "  first failed call: $l"
  [ "$pc" -ge 5 ] && [ "$pok" = "$pc" ] && [ "$calls" -ge 55 ] && [ "$v" = 1 ] && [ "$other" = 0 ] || { echo "  INVALID entity"; bad=1; }
  echo "$c $r $errs $warns" >> errs.txt
done; done
for c in $CLIENTS; do
  a=$(awk -v c="$c" '$1 == c && $2 == 1 { print ($3 > 0) ($4 > 0) }' errs.txt); b=$(awk -v c="$c" '$1 == c && $2 == 2 { print ($3 > 0) ($4 > 0) }' errs.txt)
  [ "$a" = "$b" ] || { echo "  runs r1 and r2 differ for $c"; bad=1; }
done
for r in 1 2; do for c in $NEW_CLIENTS; do
  n="$c-fix-r$r"; save "$n"
  read -r pc pok calls good errs other fe creds warns fw <<< "$(summarize "$n" "$FAIL_AT")"
  made=$(grep -cE '^TRACE t=[0-9]+ epoch=[0-9]+ trace_id=[0-9a-f]{32}$' "out-$n.app" || true)
  echo "$n (hook): $calls calls, $errs failed for credentials, $warns warnings, $made spans made"
  [ "$calls" -ge 55 ] && [ "$made" = "$warns" ] && [ "$warns" -ge 1 ] || { echo "  the hook missed a warning, or too few calls"; bad=1; }
done; done
docker rm -f $(docker ps -aq) >/dev/null 2>&1 || true
[ "$bad" = 0 ] || { echo "CHECK FAILED: the runs are incomplete or disagree"; exit 1; }

echo "== 3. The Splunk APM span reader on both tag shapes"
SPLUNK_REALM=check
. ./splunk.sh
for shape in map list; do
  if [ "$shape" = map ]; then
    j='[{"operationName":"aws.credentials.refresh_failed","tags":{"error":"true","otel.status_code":"ERROR"}},{"operationName":"other","tags":{"error":"true"}}]'
  else
    j='[{"operationName":"aws.credentials.refresh_failed","tags":[{"key":"error","value":true},{"key":"otel.status_code","value":"ERROR"}]},{"operationName":"other","tags":[]}]'
  fi
  trace_items() { echo "$j"; }
  got=$(refresh_span x)
  echo "  $shape: $got"
  [ "$got" = "$(printf '1\tERROR')" ] || { echo "CHECK FAILED: the span reader misread the $shape shape"; exit 1; }
done
echo "CHECK PASSED"
