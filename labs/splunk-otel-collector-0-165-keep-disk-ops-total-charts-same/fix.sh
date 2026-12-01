#!/usr/bin/env bash
# AFTER: the same release upgraded to the Splunk OTel Collector chart 0.165.0 (Splunk OTel Collector 0.165.1) with the same
# values.yaml, so host_metrics still runs every 10 s and the version is the only change. Runs v165-1 to v165-3 exactly as
# reproduce.sh ran v164-1 to v164-3, and reads them back: disk_ops.total for node A, the release note's replacement
# query on system.disk.operations, the same query for the one disk the writes went to, and the node's own counters.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 820 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done
NODE_A=$(cat node-a.txt) || fail "no node recorded"
[ -s result-v164-1.txt ] && [ -s result-v164-2.txt ] && [ -s result-v164-3.txt ] || fail "reproduce.sh's runs are missing"

echo "== 1. Upgrade the release to chart 0.165.0, same values.yaml"
for i in 1 2 3; do
  helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart >/dev/null 2>&1 && helm repo update >/dev/null 2>&1 && break
  sleep 10
done
set_chart 0.165.0 "$(cap 240 520)"
# Every agent pod now runs 0.165.1: the old pods are gone before the first window opens.
for i in $(seq 1 12); do
  old=$(kubectl -n splunk get pods -l component=otel-collector-agent -o jsonpath='{range .items[*]}{.spec.containers[0].image}{"\n"}{end}' | grep -vc ":0.165." || true)
  [ "${old:-0}" = 0 ] && break
  sleep 5
done
[ "${old:-0}" = 0 ] || fail "$old agent pods still run another version"
ROLLED=$(date +%s)
echo "agent config lines that differ from chart 0.164.0: $(diff config-agent-0.164.0.yaml config-agent-0.165.0.yaml | grep -c '^[<>]' || true); host_metrics lines among them: $(diff config-agent-0.164.0.yaml config-agent-0.165.0.yaml | grep '^[<>]' | grep -c 'host_metrics' || true)"
io_pod "$(cap 120 520)"
wait_points system.disk.operations "$ROLLED" "$(cap 150 440)" || fail "the 0.165.1 agent's system.disk.operations didn't reach Splunk"

for run in v165-1 v165-2 v165-3; do
  echo "== Run $run"
  io_run "$run"
done

echo "== 2. The runs in Splunk"
t1=$(io_field v165-3 t1); w=$(( ${t1%.*} + 45 - $(date +%s) ))
[ "$w" -gt 0 ] && sleep "$(cap "$w" 60)"
problems=0
for run in v165-1 v165-2 v165-3; do
  measure_run "$run"
  read -r minor interval writes all old_n new_n new_sum < "result-$run.txt"
  [ "$minor" = 165 ] && [ "$interval" = 10 ] || { echo "  $run: agent 0.$minor at ${interval}s, expected 0.165 at 10s"; problems=$((problems + 1)); }
  [ "$writes" -gt 0 ] && [ "$all" -gt 0 ] || { echo "  $run: no disk work recorded on node A"; problems=$((problems + 1)); }
  # The after-state: no disk_ops.total point for node A in the window, while the same read path returns the replacement
  # series for the same node and window (so an empty answer is the metric's absence, not a failed read).
  [ "$old_n" = 0 ] || { echo "  $run: $old_n disk_ops.total points for node A from 0.165.1"; problems=$((problems + 1)); }
  [ "$new_n" -ge 3 ] && [ "$new_sum" -gt 0 ] || { echo "  $run: no system.disk.operations for node A"; problems=$((problems + 1)); }
done
echo "== 3. Side by side (Splunk sums for node A over each run's window, and the node's own counters)"
for run in v164-1 v164-2 v164-3 v165-1 v165-2 v165-3; do
  read -r minor interval writes all old_n new_n new_sum < "result-$run.txt"
  echo "  $run agent 0.$minor: disk_ops.total points $old_n; system.disk.operations sum $new_sum; node every device line $all; dd writes $writes"
done
# Which devices feed the release note's sum: node A's system.disk.operations series as Splunk lists them (device, direction).
echo "  node A system.disk.operations series in Splunk (device/direction): $(series "sf_metric:system.disk.operations AND k8s.cluster.name:\"$LAB_NAME\" AND k8s.node.name:\"$NODE_A\"" |
  jq -r '[.results[]?.dimensions | "\(.device // "?")/\(.direction // "?")"] | unique | join(" ")' 2>/dev/null | cut -c1-300)"
echo "problems: $problems"
[ "$problems" = 0 ] && emit fixed || emit not_fixed
