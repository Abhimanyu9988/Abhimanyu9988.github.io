#!/usr/bin/env bash
# BEFORE: what Node.js handlers that work on Lambda's nodejs22.x do on nodejs24.x and nodejs26.x, and what OpenTelemetry
# sees of them. AWS Health has been telling every account with nodejs22.x functions to move (deprecation 30 May 2027), and
# Lambda's handler page says callback handlers are supported only up to Node.js 22, but not what such a handler returns
# after the move. Every function runs on AWS's own Lambda base image for its runtime (public.ecr.aws/lambda/nodejs:22, :24,
# :26: the Lambda runtime and its Runtime Interface Emulator), one function per pod, invoked once on a cold start.
#  1. Four handler styles from index.js on each runtime, runs 1 and 2 (fresh functions each run): async (the control),
#     callback (event, context, callback), async3 (an async handler with an unused third callback parameter) and done
#     (context.done, as cfn-response ends). result: 0 the handler's 200 answer, 1 Runtime.CallbackHandlerDeprecated,
#     2 "context.done is not a function", 3 other.
#     error: errorType and errorMessage as returned, printed for every cell. warn: log lines naming callbacks with WARN,
#     deprecat, removed or support (error lines excluded), the first one printed.
#  2. Report only, for the Short, not part of the result: a 5-second handler with a 3-second timeout on nodejs24.x.
#     timeout_line: 1 when the emulator answers "Task timed out after 3.00 seconds".
#  3. Run first, so Splunk has the whole run to ingest: OpenTelemetry with NODE_OPTIONS=--require otel.js only
#     (@opentelemetry/instrumentation-aws-lambda 0.79.0, OpenTelemetry JS SDK 3.2.0) around the async handler on each runtime,
#     runs 1 and 2, spans straight to Splunk Observability Cloud, each call with its own trace ID. Printed per function: the
#     NODE_OPTIONS read back inside the container, otel.js's load line (otel_loaded), the instrumentation's "patch handler
#     function" lines (handler_patched), and how /var/runtime/index.mjs loads the handler file. otel_answer: 1 when it
#     answered. otel_spans: its invocation spans in Splunk APM for that trace ID, read after the same full wait as fix.sh
#     (wait_spans, 300 s), with the seconds from the call to the read (span_read_at).
# Reproduced when both runs agree, every handler answers on nodejs22.x, the async control answers everywhere, at least one
# handler on nodejs24.x or nodejs26.x does not, and the nodejs22.x spans are in Splunk APM.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 820 not_reproduced

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done
mkdir -p out; : > results.tsv; : > otel.tsv

echo "== Waiting for the node"
wait_nodes "$(cap 300 600)"
kubectl apply -f k8s/10-fn.yaml >/dev/null || fail "could not apply k8s/10-fn.yaml"
kubectl -n "$NS" create secret generic splunk --from-literal=realm="$SPLUNK_REALM" --from-literal=token="$SPLUNK_ACCESS_TOKEN" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null || fail "could not store the Splunk settings"

echo "== 3 (run first). OpenTelemetry with NODE_OPTIONS=--require only, runs 1 and 2"
for run in 1 2; do run_otel req "$run"; done

echo "== 1. Four handler styles on nodejs22.x, nodejs24.x and nodejs26.x, runs 1 and 2"
for run in 1 2; do run_handlers plain "$run"; done
echo "  result codes: 0 answered, 1 Runtime.CallbackHandlerDeprecated, 2 context.done is not a function, 3 other"
same=1; ctl=1; on22=1; broke=0
for run in 1 2; do for v in $RUNTIMES; do for h in $HANDLERS; do
  c=$(code_at plain "$run" "$v" "$h"); w=$(warn_at plain "$run" "$v" "$h"); e=$(err_at plain "$run" "$v" "$h")
  [ -n "$c" ] || { echo "  $v-$h-r$run: no answer recorded"; same=0; continue; }
  line="  $v-$h-r$run: HTTP $(row plain "$run" "$v" "$h" | cut -f5) result=$c warnings=$w"
  if [ "$run" = 1 ]; then
    [ "$e" != - ] && line="$line error=$e"
    [ "$w" -gt 0 ] 2>/dev/null && line="$line warning=$(wline_at plain 1 "$v" "$h" | cut -c1-80)"
  elif [ "$e" != "$(err_at plain 1 "$v" "$h")" ]; then line="$line error differs from run 1: $(cut -c1-70 <<< "$e")"
  fi
  echo "$line"
  measure result "$v-$h-r$run" "$c"
  measure warn "$v-$h-r$run" "$w"
  [ "$c" = "$(code_at plain $(( 3 - run )) "$v" "$h")" ] || same=0
  [ "$h" = async ] && [ "$c" != 0 ] && ctl=0
  [ "$v" = 22 ] && [ "$c" != 0 ] && on22=0
  [ "$v" != 22 ] && [ "$c" != 0 ] && broke=$(( broke + 1 ))
done; done; done

echo "== 2. Report only: Lambda's timeout answer, nodejs24.x, 3-second timeout"
for run in 1 2; do
  run_timeout "$run"
  measure timeout_line "24-r$run" "$TIMEOUT_SEEN"
done

echo "== 3. The OpenTelemetry spans in Splunk APM (--require only)"
wait_spans "$(cap 300 30)" req
sp22=1
while IFS=$'\t' read -r run v tid spans fns ver cold secs; do
  r=$(otel_row "$run" "$v" req)
  a=$([ "$(cut -f6 <<< "$r")" = 0 ] && echo 1 || echo 0)
  [ "$run" = 1 ] && echo "  nodejs$v.x NODE_OPTIONS inside the container: $(cut -f12 <<< "$r")"
  echo "  $v-req-r$run: answered=$a otel.js loaded=$(cut -f10 <<< "$r") handler patched=$(cut -f11 <<< "$r") trace ${tid:0:12} invocation spans=$fns (trace $spans) process.runtime.version=$ver read ${secs}s after the call, warnings=$(cut -f7 <<< "$r")"
  measure otel_answer "$v-req-r$run" "$a"
  measure otel_spans "$v-req-r$run" "$fns"
  measure otel_warn "$v-req-r$run" "$(cut -f7 <<< "$r")"
  measure otel_loaded "$v-req-r$run" "$(cut -f10 <<< "$r")"
  measure handler_patched "$v-req-r$run" "$(cut -f11 <<< "$r")"
  measure span_read_at "$v-req-r$run" "$secs"
  [ "$v" = 22 ] && { [ "$fns" -ge 1 ] 2>/dev/null || sp22=0; }
done < spans-req.tsv
[ "$(wc -l < spans-req.tsv | tr -d ' ')" = 6 ] || sp22=0

echo "== Result"
echo "runs agree: $same; async control answered everywhere: $ctl; every handler answered on nodejs22.x: $on22; callback, async3 and done answers missing on nodejs24.x/26.x: $broke of 12; nodejs22.x spans in Splunk APM: $sp22"
if [ "$same" = 1 ] && [ "$ctl" = 1 ] && [ "$on22" = 1 ] && [ "$broke" -gt 0 ] && [ "$sp22" = 1 ]; then
  emit reproduced
else
  emit not_reproduced
fi
