#!/usr/bin/env bash
# BEFORE and the upgrade: two zero-code Python orders pods push OTLP to one contrib OpenTelemetry Collector whose
# Prometheus exporter has resource_to_telemetry_conversion enabled (k8s/15-collector.yaml, legacy.yaml), so pod, node and
# run reach every series as labels; the Splunk OTel Collector agent scrapes it. Sets up the cluster, then runs the same
# config on 0.165.0 (v165-legacy-1/2) and on 0.166.0 (v166-legacy-1/2). fix.sh runs 0.166.0 with resource_constant_labels
# and reads every run back from Splunk.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 880 not_reproduced
date +%s > lab-start.txt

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
kubectl -n kube-system rollout status deploy/coredns --timeout="$(cap 90 600)s" >/dev/null || true
NODE_A=$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}')
NODE_B=$(kubectl get nodes -o jsonpath='{.items[1].metadata.name}')
echo "$NODE_A" > node-a.txt; echo "$NODE_B" > node-b.txt
echo "node A: $NODE_A; node B: $NODE_B (the Collector runs on node B)"

echo "== 2. Builds on both nodes, both Collector images pulled on node B, and the Splunk OTel Collector agent, all at once"
sed -e "s/NODE_A/$NODE_A/" -e "s/NODE_B/$NODE_B/" k8s/00-build.yaml | kubectl apply -f - >/dev/null || fail "could not start the builds"
sed -e "s/NODE_B/$NODE_B/" -e "s/VERSION/0.165.0/" -e "s/CONFIG/legacy/" -e "s/\"RUN\"/\"$(tag setup)\"/" k8s/15-collector.yaml |
  kubectl apply -f - >/dev/null || fail "could not start the Collector"
for i in 1 2 3; do
  helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart >/dev/null 2>&1 && helm repo update >/dev/null 2>&1 && break
  sleep 10
done
set_agent "$(cap 180 560)"
t0=$(date +%s); limit=$(cap 360 460)
done_jobs=0
while [ $(( $(date +%s) - t0 )) -lt "$limit" ]; do
  done_jobs=0
  for j in build-a build-b; do
    case "$(kubectl -n demo get job "$j" -o jsonpath='{.status.conditions[?(@.status=="True")].type}' 2>/dev/null)" in
      *Complete*) done_jobs=$(( done_jobs + 1 )) ;;
      *Failed*) kubectl -n demo logs "job/$j" --tail=10; fail "$j failed" ;;
    esac
  done
  [ "$done_jobs" = 2 ] && break
  sleep 10
done
[ "$done_jobs" = 2 ] || fail "the builds did not finish"
kubectl -n demo logs job/build-a --tail=8 2>/dev/null | grep -v '^\[notice\]' | cut -c1-200 | tr '\n' ' '; echo
echo "builds took $(( $(date +%s) - t0 ))s; 0.166.0 image pulled on node B: $(kubectl -n demo logs pull-166 2>/dev/null | head -1 | cut -c1-80)"

echo "== 3. orders-a on node A, orders-b on node B, one Service"
sed -e "s/NODE_A/$NODE_A/" -e "s/NODE_B/$NODE_B/" -e "s/LAB_ENV/$LAB_NAME/g" k8s/10-app.yaml | kubectl apply -f - >/dev/null || fail "could not deploy orders"
kubectl -n demo rollout status deploy/orders-a --timeout="$(cap 120 440)s" >/dev/null || { why; fail "orders-a did not start"; }
kubectl -n demo rollout status deploy/orders-b --timeout="$(cap 120 430)s" >/dev/null || { why; fail "orders-b did not start"; }

for run in v165-legacy-1 v165-legacy-2 v166-legacy-1 v166-legacy-2; do
  echo "== Run $run (Collector $(version_of "$run"), $(config_of "$run").yaml)"
  start_run "$run" 120
  load_run "$run" "$(cap 90 60)"
  measures "$run"
done

echo "== 4. Before and after the upgrade, same config"
problems=0
for run in v165-legacy-1 v165-legacy-2; do
  want=$(cat "truth-$run.txt")
  # 0.165.0 is the before-state the article starts from: it starts, and both pods' series carry k8s_pod_name and add up
  # to what the pods counted. If not, there is nothing to compare 0.166.0 with.
  jq -e --argjson w "$want" '.reachable == 1 and .pod_label_series == 2 and .post_series == 2 and .post_count == $w' "metrics-$run.json" >/dev/null ||
    { echo "  $run: 0.165.0 did not show both pods' labelled series adding up to $want"; problems=$((problems + 1)); }
done
changed=0
for run in v166-legacy-1 v166-legacy-2; do
  # The upgrade's effect is measured, whatever it is: the Collector does not become Ready, or the series lose the pod label.
  r=$(jq -r '.reachable' "metrics-$run.json"); l=$(jq -r '.pod_label_series // 0' "metrics-$run.json")
  if [ "$r" != 1 ] || [ "${l:-0}" -lt 2 ]; then changed=$((changed + 1)); fi
done
echo "0.165.0 runs that showed the labelled before-state: $(( 2 - problems )) of 2; 0.166.0 runs with the same config that differ (no /metrics, or no pod label): $changed of 2"
[ "$problems" = 0 ] && [ "$changed" = 2 ] && emit reproduced || emit not_reproduced
