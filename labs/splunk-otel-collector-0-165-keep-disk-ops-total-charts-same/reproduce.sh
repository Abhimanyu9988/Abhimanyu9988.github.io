#!/usr/bin/env bash
# BEFORE: the Splunk OTel Collector chart 0.164.0 (Splunk OTel Collector 0.164.0) with values.yaml, host_metrics every 10 s.
# Its signalfx exporter sends disk_ops.total, derived from system.disk.operations. Sets up the cluster, the agent and the
# io pod on node A, runs v164-1, v164-2 and v164-3, and reads them back from Splunk next to the node's own /proc/diskstats.
# fix.sh upgrades the same release to chart 0.165.0 and runs v165-1 to v165-3 the same way.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 820 not_reproduced

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done

echo "== 1. Waiting for 2 worker nodes"
ready=0
t0=$(date +%s)
while [ $(( $(date +%s) - t0 )) -lt 300 ]; do
  ready=$(kubectl --request-timeout=15s get nodes --no-headers 2>/dev/null | grep -c ' Ready' || true)
  [ "${ready:-0}" -ge 2 ] && break
  sleep 10
done
[ "${ready:-0}" -ge 2 ] || fail "nodes did not become Ready"
# Node A is a worker (no control-plane label: either EKS node, or kind's worker in the free rehearsal).
NODE_A=$(kubectl get nodes -l '!node-role.kubernetes.io/control-plane' -o jsonpath='{.items[0].metadata.name}')
[ -n "$NODE_A" ] || fail "no worker node"
echo "$NODE_A" > node-a.txt
echo "node A (the disk work): $NODE_A; nodes: $(kubectl get nodes -o jsonpath='{.items[*].metadata.name}')"

echo "== 2. Splunk OTel Collector chart 0.164.0 with values.yaml"
for i in 1 2 3; do
  helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart >/dev/null 2>&1 && helm repo update >/dev/null 2>&1 && break
  sleep 10
done
set_chart 0.164.0 "$(cap 180 600)"

echo "== 3. The io pod on node A"
io_pod "$(cap 150 520)"
# A brand-new series can take a few minutes to show in SignalFlow, so the runs start once node A's points are there.
wait_points disk_ops.total "$ROLLED" "$(cap 200 420)" || true

for run in v164-1 v164-2 v164-3; do
  echo "== Run $run"
  io_run "$run"
done

echo "== 4. The runs in Splunk"
# Each run's last point (10 s after its window) has reached Splunk 45 s after the window ends.
t1=$(io_field v164-3 t1); w=$(( ${t1%.*} + 45 - $(date +%s) ))
[ "$w" -gt 0 ] && sleep "$(cap "$w" 60)"
problems=0
for run in v164-1 v164-2 v164-3; do
  measure_run "$run"
  read -r minor interval writes all old_n new_n new_sum < "result-$run.txt"
  [ "$minor" = 164 ] && [ "$interval" = 10 ] || { echo "  $run: agent 0.$minor at ${interval}s, expected 0.164 at 10s"; problems=$((problems + 1)); }
  [ "$writes" -gt 0 ] && [ "$all" -gt 0 ] || { echo "  $run: no disk work recorded on node A"; problems=$((problems + 1)); }
  # The before-state: 0.164 sends disk_ops.total for node A (a 90 s window at 10 s holds about 9 points), and the
  # replacement series is there too. How their numbers compare with each other and with the node is measured, not gated.
  [ "$old_n" -ge 3 ] || { echo "  $run: only $old_n disk_ops.total points for node A"; problems=$((problems + 1)); }
  [ "$new_n" -ge 3 ] && [ "$new_sum" -gt 0 ] || { echo "  $run: no system.disk.operations for node A"; problems=$((problems + 1)); }
done
echo "problems: $problems"
[ "$problems" = 0 ] && emit reproduced || emit not_reproduced
