#!/usr/bin/env bash
# AFTER: the same handlers rewritten for Node.js 24, and OpenTelemetry loaded so it sees the handler on every runtime.
#  1. fixed.js: callback, async3 and done rewritten as async handlers with at most two parameters that return their answer
#     (async unchanged), on nodejs22.x, nodejs24.x and nodejs26.x, runs 1 and 2, fresh functions each run, the same base
#     images and invocation as reproduce.sh. fixed_result: the same codes (0 answered). fixed_warn: callback deprecation
#     warnings in the log.
#  2. Run first, as in reproduce.sh: OpenTelemetry with the ESM loader hook added: NODE_OPTIONS=--import register.mjs --require otel.js (register.mjs
#     registers @opentelemetry/instrumentation/hook.mjs with node:module register), the async handler on each runtime,
#     runs 1 and 2, spans straight to Splunk Observability Cloud. Each invocation span is read back from Splunk APM by its
#     trace ID after the same full wait as reproduce.sh (wait_spans, 300 s). Printed and measured as in reproduce.sh:
#     NODE_OPTIONS inside the container, otel_loaded, handler_patched, span_read_at. hook_spans: the function's invocation
#     spans in the trace. hook_runtime: 1 when the span's process.runtime.version has the runtime's major version.
# Fixed when every rewritten handler answers on all three runtimes in both runs with no callback warning, and every
# instrumented function answers and has exactly one invocation span with its own runtime version in Splunk APM.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 820 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done
mkdir -p out; : > otel.tsv
[ -f results.tsv ] || : > results.tsv
kubectl apply -f k8s/10-fn.yaml >/dev/null || fail "could not apply k8s/10-fn.yaml"

echo "== 2 (run first). OpenTelemetry with the ESM loader hook, runs 1 and 2"
for run in 1 2; do run_otel hook "$run"; done

echo "== 1. The handlers rewritten as async, runs 1 and 2"
for run in 1 2; do run_handlers fixed "$run"; done
ok=1
for run in 1 2; do for v in $RUNTIMES; do for h in $HANDLERS; do
  c=$(code_at fixed "$run" "$v" "$h"); w=$(warn_at fixed "$run" "$v" "$h"); e=$(err_at fixed "$run" "$v" "$h")
  [ -n "$c" ] || { echo "  $v-$h-r$run: no answer recorded"; ok=0; continue; }
  line="  $v-$h-r$run: HTTP $(row fixed "$run" "$v" "$h" | cut -f5) result=$c warnings=$w (before: $(code_at plain "$run" "$v" "$h"))"
  [ "$e" != - ] && line="$line error=$(cut -c1-62 <<< "$e")"
  echo "$line"
  measure fixed_result "$v-$h-r$run" "$c"
  measure fixed_warn "$v-$h-r$run" "$w"
  [ "$c" = 0 ] && [ "$w" = 0 ] || ok=0
done; done; done

echo "== 2. The OpenTelemetry spans in Splunk APM (with the loader hook)"
wait_spans "$(cap 300 30)" hook
spans_ok=1
while IFS=$'\t' read -r run v tid spans fns ver cold secs; do
  r=$(otel_row "$run" "$v" hook)
  a=$([ "$(cut -f6 <<< "$r")" = 0 ] && echo 1 || echo 0)
  m=$([ "${ver%%.*}" = "$v" ] && echo 1 || echo 0)
  [ "$run" = 1 ] && echo "  nodejs$v.x NODE_OPTIONS inside the container: $(cut -f12 <<< "$r")"
  echo "  $v-hook-r$run: answered=$a otel.js loaded=$(cut -f10 <<< "$r") handler patched=$(cut -f11 <<< "$r") trace ${tid:0:12} invocation spans=$fns (trace $spans) process.runtime.version=$ver faas.coldstart=$cold read ${secs}s after the call, warnings=$(cut -f7 <<< "$r")"
  measure hook_spans "$v-r$run" "$fns"
  measure hook_runtime "$v-r$run" "$m"
  measure otel_loaded "$v-hook-r$run" "$(cut -f10 <<< "$r")"
  measure handler_patched "$v-hook-r$run" "$(cut -f11 <<< "$r")"
  measure span_read_at "$v-hook-r$run" "$secs"
  [ "$a" = 1 ] && [ "$fns" = 1 ] && [ "$m" = 1 ] || spans_ok=0
done < spans-hook.tsv
[ "$(wc -l < spans-hook.tsv | tr -d ' ')" = 6 ] || spans_ok=0

echo "== Result"
echo "rewritten handlers answered with no warning on every runtime, both runs: $ok; instrumented functions answered with one span carrying their runtime version: $spans_ok"
if [ "$ok" = 1 ] && [ "$spans_ok" = 1 ]; then emit fixed; else emit not_fixed; fi
