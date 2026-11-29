#!/usr/bin/env bash
# BEFORE and the problem. The gateway Collector takes 60 single-span requests a second, its export target (the relay) goes
# away for 30 s, and 15 s into that outage the gateway's pod is deleted, as a node drain, an eviction or a rollout would.
# memory-1 and memory-2 keep the sending queue in memory (the sized config proven in the batching lab). Every gateway count
# comes from the gateway's own metrics, the old pod's read just before the delete and the new pod's after.
# Reproduced when, in both memory runs, the relay received fewer of the run's spans (unique by trace and span ID) than the
# gateway accepted, after a complete drain: spans it had already taken were lost with the pod. fix.sh moves the queue to disk.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./measure.sh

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
kubectl --request-timeout=15s get nodes --no-headers -o custom-columns=NAME:.metadata.name,TYPE:.metadata.labels.node\.kubernetes\.io/instance-type,READY:.status.conditions[-1].type || true
[ "${ready:-0}" -ge 2 ] || fail "nodes did not become Ready"
kubectl -n kube-system rollout status deploy/coredns --timeout="$(cap 90 600)s" >/dev/null || true

# The gateway and the relay stay on one node, the load and the stats pod on the other, in every run.
APP_NODE=$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}')
LOAD_NODE=$(kubectl get nodes -o jsonpath='{.items[1].metadata.name}')
echo "$APP_NODE" > app-node.txt
echo "$LOAD_NODE" > load-node.txt
echo "app node: $APP_NODE; load node: $LOAD_NODE"

echo "== 2. Installing the Splunk OTel Collector (chart 0.163.1), the same in every run"
for i in 1 2 3; do
  helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart >/dev/null 2>&1 && helm repo update >/dev/null 2>&1 && break
  sleep 10
done
helm upgrade --install splunk-otel-collector splunk-otel-collector-chart/splunk-otel-collector \
  --version 0.163.1 --namespace splunk --create-namespace \
  --set splunkObservability.realm="$SPLUNK_REALM" \
  --set splunkObservability.accessToken="$SPLUNK_ACCESS_TOKEN" \
  --set clusterName="$LAB_NAME" \
  --set cloudProvider=aws \
  --set distribution=eks \
  >/dev/null || fail "collector install failed"
kubectl -n splunk rollout status daemonset/splunk-otel-collector-agent --timeout="$(cap 150 560)s" >/dev/null || fail "collector agent not ready"
echo "collector agent ready on $(kubectl -n splunk get daemonset splunk-otel-collector-agent -o jsonpath='{.status.numberReady}') nodes"

echo "== 3. Deploying the gateway (a StatefulSet) and the relay (contrib 0.165.0) and the stats pod"
kubectl create namespace demo --dry-run=client -o yaml | kubectl apply -f - >/dev/null
for m in k8s/40-stats.yaml k8s/30-gateway.yaml; do
  sed -e "s/APP_NODE/$APP_NODE/" -e "s/LOAD_NODE/$LOAD_NODE/" "$m" | kubectl apply -f - >/dev/null || fail "could not apply $m"
done
kubectl -n demo rollout status deploy/relay --timeout="$(cap 120 520)s" >/dev/null || { why relay; fail "the relay did not start"; }
kubectl -n demo rollout status statefulset/gateway --timeout="$(cap 150 510)s" >/dev/null || { why gateway; fail "the gateway did not start"; }
kubectl -n demo wait pod/stats --for=condition=Ready --timeout="$(cap 120 500)s" >/dev/null || fail "the stats pod is not ready"
echo "queue-dir init container: $(kubectl -n demo logs gateway-0 -c queue-dir 2>/dev/null | tail -1)"
echo "effective gateway config, memory.yaml:"
kubectl -n demo get configmap gateway -o jsonpath='{.data.memory\.yaml}' | sed -n '/^exporters/,/^service/p' | sed 's/^/  memory.yaml | /'

rm -f runs.txt results.txt
for r in memory-1 memory-2; do
  echo "== Run $r: ${r%-*}.yaml, 50 s of load, the relay down from 10 s to 40 s, the gateway pod deleted at 25 s"
  start_run "$r" 120
  outage_run "$r"
  measures "$r"
done

echo "== Summary"
summary

ok=1
for r in memory-1 memory-2; do
  [ "$(col "$r" 12)" -lt "$(col "$r" 3)" ] || ok=0   # the relay got fewer of the run's spans than the gateway accepted
  [ "$(col "$r" 10)" = 1 ] || ok=0                  # after a complete drain, so nothing was still on its way
done
[ "$ok" = 1 ] && emit reproduced || emit not_reproduced
