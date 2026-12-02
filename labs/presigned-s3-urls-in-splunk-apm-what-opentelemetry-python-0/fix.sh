#!/usr/bin/env bash
# THE CHANGE: OpenTelemetry Python 0.66b3, the 1 Dec 2026 patch release (util-http adds X-Amz-Signature, X-Amz-Credential and
# X-Amz-Security-Token to the redacted query parameters; the WSGI instrumentation redacts http.target and url.query).
# The same app, image, settings and downloads; only the virtualenv differs. Runs b3-1 and b3-2, then reads all four runs
# back from Splunk APM: b2-1 and b2-2 again are the control, proving the same read path still finds the values where they are.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 830 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done
APP_NODE=$(cat app-node.txt) || fail "no app node recorded"
for run in b2-1 b2-2; do [ -s "downloads-$run.txt" ] || fail "no downloads recorded for $run"; done

echo "== 1. The before-check: the cluster's own data reaches Splunk"
wait_cluster "$(cap 90 700)"
echo "cluster metric time series in Splunk: ${cluster:-0}"
[ "${cluster:-0}" -gt 0 ] || fail "no cluster data reached Splunk, so a zero here would prove nothing"

n=2
for run in b3-1 b3-2; do
  echo "== $n. Run $run: OpenTelemetry Python $(version_of "$run"), $DOWNLOADS presigned downloads"
  start_run "$run" 100
  drive_run "$run"
  n=$(( n + 1 ))
done

echo "== $n. What Splunk APM stores for each download trace, all four runs (up to 6 minutes for every trace to arrive)"
complete=1
wait_traces "$(cap 360 40)" b3-1 b3-2 b2-1 b2-2 || { complete=0; echo "not every trace arrived in time"; }
for run in b3-1 b3-2; do report_run "$run"; done
echo "b3-1, first trace, as Splunk APM returns it:"
show_one b3-1
# The control: the 0.66b2 traces read again now, with the same code. Spans already stored keep what they were sent with.
for run in b2-1 b2-2; do
  echo "control $run read again after the upgrade: $(wc -l < "splunk-$run.tsv" | tr -d ' ') traces, client spans with a value $(sum_col "$run" 4), server spans with a value $(sum_col "$run" 7), spans with a value anywhere $(sum_col "$run" 16)"
done

# The gate: every b3 download trace the run recorded is in Splunk (so lag can't hide a value), each has its client and server span, no span
# shows a value anywhere (whole-span scan) and every attribute reads REDACTED; and the control still finds the values in the
# 0.66b2 traces. The failed download is measured, not gated: it shows what a request that raises leaves in the trace.
ok=$complete
for run in b3-1 b3-2; do
  rows=$(wc -l < "splunk-$run.tsv" | tr -d ' ')
  wanted=$(ids DOWNLOAD "$run" | wc -l | tr -d ' ')
  [ "$wanted" -ge $(( DOWNLOADS - 1 )) ] && [ "$rows" -eq "$wanted" ] || ok=0   # every trace ID the run recorded, and at most one download lost
  [ "$(sum_col "$run" 3)" -eq "$rows" ] && [ "$(sum_col "$run" 6)" -eq "$rows" ] || ok=0
  [ "$(sum_col "$run" 4)" -eq 0 ] && [ "$(sum_col "$run" 7)" -eq 0 ] && [ "$(sum_col "$run" 16)" -eq 0 ] || ok=0
  [ "$(sum_col "$run" 5)" -eq "$rows" ] && [ "$(sum_col "$run" 8)" -eq "$rows" ] || ok=0
done
for run in b2-1 b2-2; do [ "$(sum_col "$run" 4)" -gt 0 ] && [ "$(sum_col "$run" 16)" -gt 0 ] || ok=0; done
if [ "$ok" = 1 ]; then emit fixed; else emit not_fixed; fi
