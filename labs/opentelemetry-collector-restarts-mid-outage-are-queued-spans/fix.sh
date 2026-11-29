#!/usr/bin/env bash
# THE FIX: the same queue on disk. disk.yaml adds one setting to memory.yaml, `storage: file_storage`, plus the
# file_storage extension it names, on a hostPath directory of the gateway's pinned node. Runs disk-1 and disk-2 under the
# same load, outage and pod delete, then reads from Splunk APM how many spans of the load service it holds for each run.
# Fixed when, in both disk runs, the new pod brings the queue back (restored > 0), the relay received every span the
# gateway accepted (relay unique >= accepted), and the drain completes.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./measure.sh
. ./splunk.sh

start_clock 820 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
APP_NODE=$(cat app-node.txt); LOAD_NODE=$(cat load-node.txt)
[ -s results.txt ] || fail "reproduce.sh left no results"

echo "== The disk config (memory.yaml plus storage: file_storage and the extension it names)"
kubectl -n demo get configmap gateway -o jsonpath='{.data.disk\.yaml}' | sed -n '/^extensions/,/^receivers/p;/^exporters/,/^  extensions/p' | grep -v '^receivers' | sed 's/^/  disk.yaml | /'

for r in disk-1 disk-2; do
  echo "== Run $r: ${r%-*}.yaml, 50 s of load, the relay down from 10 s to 40 s, the gateway pod deleted at 25 s"
  start_run "$r" 120
  outage_run "$r"
  measures "$r"
done

echo "== Summary, all four runs"
summary

echo "== Spans Splunk APM holds for the load service, per run window (read once, after a wait for APM)"
sleep "$(cap 90 200)"
for r in memory-1 memory-2 disk-1 disk-2; do
  apm_spans "$r"
  echo "$r: Splunk APM spans.count $apm_n for $apm_window (sf_kind SERVER $apm_server, CLIENT $apm_client); the sender generated $(col "$r" 2), the gateway sent $(col "$r" 7), the relay received $(col "$r" 12) unique"
  echo "HERO_MEASURE: splunk_apm_spans[$r]=$apm_n"
  [ "$(remaining)" -gt 30 ] || { echo "note: out of time for the remaining Splunk reads"; break; }
done
echo "program: data('spans.count', filter=filter('sf_environment', '$LAB_NAME') and filter('sf_service', 'checkout-load'), rollup='delta').sum() (histogram('spans', ...).count() if that reads 0)"

ok=1
for r in disk-1 disk-2; do
  [ "$(col "$r" 5)" -gt 0 ] || ok=0
  [ "$(col "$r" 12)" -ge "$(col "$r" 3)" ] || ok=0
  [ "$(col "$r" 10)" = 1 ] || ok=0
done
[ "$ok" = 1 ] && emit fixed || emit not_fixed
