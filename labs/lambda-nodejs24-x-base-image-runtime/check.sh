#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS is paid for. No secrets, no AWS.
# 1. Syntax of every script and manifest, and of the function code and install.sh as the pods get them.
# 2. The same base images, handlers, install.sh and invocations as the lab, as Docker containers (lib.sh, BACKEND=docker):
#    the four handler styles on nodejs22.x, 24.x and 26.x, runs 1 and 2; the timeout line; OpenTelemetry with --require
#    only and with the ESM loader hook, runs 1 and 2 (no Splunk token here, so spans go to the function's log and are read
#    from there); the rewritten handlers, runs 1 and 2. Runs 1 and 2 must agree, the controls must answer, the nodejs22.x
#    spans and every hook span must appear. What each handler and runtime does is printed, not assumed.
# 3. The Splunk APM span reader (splunk.sh) on the two shapes Splunk's trace JSON uses for tags.
set -euo pipefail
cd "$(dirname "$0")"
for f in lib.sh splunk.sh reproduce.sh fix.sh cleanup.sh; do bash -n "$f"; done
python3 -c 'import yaml' 2>/dev/null || pip install -q pyyaml
mkdir -p c/fn out
python3 - <<'EOF'
import yaml
docs = [d for p in ("k8s/10-fn.yaml", "k8s/20-pod.yaml") for d in yaml.safe_load_all(open(p)) if d]
for d in docs:
    if d["kind"] == "ConfigMap":
        for name, body in d["data"].items():
            open(f"c/fn/{name}", "w").write(body)
pod = next(d for d in docs if d["kind"] == "Pod")
print("pod:", pod["spec"]["containers"][0]["image"], pod["spec"]["containers"][0]["args"])
EOF
sh -n c/fn/install.sh
for f in index.js fixed.js otel.js; do node --check "c/fn/$f"; done
node --check c/fn/register.mjs
python3 -c 'import json; json.load(open("c/fn/package.json"))'

echo "== 2. The functions in Docker"
export BACKEND=docker LAB_NAME=check VERBOSE=1
. ./lib.sh
start_clock 1300 check_failed
trap - EXIT
docker network create lambdalab >/dev/null
for v in $RUNTIMES; do
  for i in 1 2 3; do docker pull -q "public.ecr.aws/lambda/nodejs:$v" >/dev/null && break; sleep 10; done
done
: > results.tsv; : > otel.tsv
bad=0
for run in 1 2; do run_handlers plain "$run"; done
run_timeout 1
echo "  timeout line: $TIMEOUT_SEEN"
[ "$TIMEOUT_SEEN" -ge 1 ] || { echo "  no timeout line"; bad=1; }
for run in 1 2; do run_otel req "$run"; done
for run in 1 2; do run_otel hook "$run"; done
for run in 1 2; do run_handlers fixed "$run"; done

echo "== Results (0 answered, 1 Runtime.CallbackHandlerDeprecated, 2 context.done is not a function, 3 other)"
for v in $RUNTIMES; do for h in $HANDLERS; do
  a=$(code_at plain 1 "$v" "$h"); b=$(code_at plain 2 "$v" "$h"); f=$(code_at fixed 1 "$v" "$h"); g=$(code_at fixed 2 "$v" "$h")
  echo "  nodejs$v.x $h: before $a/$b (warnings $(warn_at plain 1 "$v" "$h")), rewritten $f/$g (warnings $(warn_at fixed 1 "$v" "$h")) | $(err_at plain 1 "$v" "$h" | cut -c1-90) | $(wline_at plain 1 "$v" "$h" | cut -c1-70)"
  [ -n "$a" ] && [ "$a" = "$b" ] || { echo "    runs 1 and 2 differ"; bad=1; }
  { [ "$v" = 22 ] || [ "$h" = async ]; } && [ "$a" != 0 ] && { echo "    a control did not answer"; bad=1; }
  [ "$f" = 0 ] && [ "$g" = 0 ] && [ "$(warn_at fixed 1 "$v" "$h")" = 0 ] || { echo "    the rewritten handler did not answer cleanly"; bad=1; }
done; done
for mode in req hook; do
  : > "spans-$mode.tsv"
  while IFS=$'\t' read -r _ run v m http code warns tid at loaded patched opts; do
    [ "$m" = "$mode" ] || continue
    s=$(log_span "$tid" "o-$v-$mode-r$run")
    printf '%s\t%s\t%s\t%s\n' "$run" "$v" "$tid" "$s" >> "spans-$mode.tsv"
    echo "  otel $mode nodejs$v.x r$run: answered code $code, warnings $warns, otel.js loaded $loaded, handler patched $patched, spans/version/coldstart $(tr '\t' ' ' <<< "$s"), NODE_OPTIONS=$opts"
    [ "$code" = 0 ] && [ "$loaded" -ge 1 ] || { echo "    the instrumented function did not answer, or otel.js did not load"; bad=1; }
    if [ "$mode" = hook ] || [ "$v" = 22 ]; then
      [ "$(cut -f2 <<< "$s")" = 1 ] && [ "$(cut -f3 <<< "$s" | cut -d. -f1)" = "$v" ] || { echo "    no span with its runtime version"; bad=1; }
    fi
  done < otel.tsv
done
docker ps -aq --filter label=batch | xargs -r docker rm -f >/dev/null 2>&1 || true
[ "$bad" = 0 ] || { echo "CHECK FAILED: a control, a repeat or the rewrite failed"; exit 1; }

echo "== 3. The Splunk APM span reader on both tag shapes"
SPLUNK_REALM=check
. ./splunk.sh
for shape in map list; do
  if [ "$shape" = map ]; then
    j='[{"operationName":"caller","tags":{}},{"operationName":"o-24-hook-r1","tags":{"faas.coldstart":true},"process":{"tags":{"process.runtime.version":"24.24.0"}}}]'
  else
    j='[{"operationName":"caller","tags":[]},{"operationName":"o-24-hook-r1","tags":[{"key":"faas.coldstart","value":"true"}],"process":{"tags":[{"key":"process.runtime.version","value":"24.24.0"}]}}]'
  fi
  trace_items() { echo "$j"; }
  got=$(fn_span x o-24-hook-r1)
  echo "  $shape: $(tr '\t' ' ' <<< "$got")"
  [ "$got" = "$(printf '2\t1\t24.24.0\ttrue')" ] || { echo "CHECK FAILED: the span reader misread the $shape shape"; exit 1; }
done
echo "CHECK PASSED"
