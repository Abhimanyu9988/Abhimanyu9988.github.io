#!/usr/bin/env bash
# BEFORE: OpenTelemetry Python 0.66b2. One Flask service under gunicorn, zero-code (opentelemetry-instrument), sends traces
# to the Splunk OTel Collector. Each download: boto3 signs an S3 GET (SigV4 query string), the client passes the signed
# query to orders' download proxy (the gunicorn server span), and orders fetches it from S3 with requests (the client span).
# Sets up the cluster, runs b2-1 and b2-2, then reads every trace back from Splunk APM by trace ID. fix.sh runs 0.66b3.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 810 not_reproduced

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"

echo "== 1. Waiting for a worker node"
ready=0
t0=$(date +%s)
while [ $(( $(date +%s) - t0 )) -lt 300 ]; do
  ready=$(kubectl --request-timeout=15s get nodes --no-headers 2>/dev/null | grep -c ' Ready' || true)
  [ "${ready:-0}" -ge 1 ] && break
  sleep 10
done
kubectl --request-timeout=15s get nodes --no-headers -o custom-columns=NAME:.metadata.name,TYPE:.metadata.labels.node\.kubernetes\.io/instance-type,VERSION:.status.nodeInfo.kubeletVersion || true
[ "${ready:-0}" -ge 1 ] || fail "no node became Ready"
kubectl -n kube-system rollout status deploy/coredns --timeout="$(cap 90 500)s" >/dev/null || true
APP_NODE=$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}')
echo "$APP_NODE" > app-node.txt
echo "app node: $APP_NODE"

for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done

echo "== 2. Installing the Splunk OTel Collector (chart 0.163.1), the same in every run"
helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart >/dev/null 2>&1
helm repo update >/dev/null 2>&1
helm upgrade --install splunk-otel-collector splunk-otel-collector-chart/splunk-otel-collector \
  --version 0.163.1 --namespace splunk --create-namespace \
  --set splunkObservability.realm="$SPLUNK_REALM" \
  --set splunkObservability.accessToken="$SPLUNK_ACCESS_TOKEN" \
  --set clusterName="$LAB_NAME" \
  --set cloudProvider=aws \
  --set distribution=eks \
  >/dev/null || fail "collector install failed"
kubectl -n splunk rollout status daemonset/splunk-otel-collector-agent --timeout="$(cap 150 500)s" >/dev/null || fail "collector agent not ready"
echo "collector agent ready on $(kubectl -n splunk get daemonset splunk-otel-collector-agent -o jsonpath='{.status.numberReady}') node(s), image $(kubectl -n splunk get daemonset splunk-otel-collector-agent -o jsonpath='{.spec.template.spec.containers[0].image}' | sed 's/.*://')"

echo "== 3. Building the two virtualenvs (0.66b2 and 0.66b3) on the app node"
sed "s/APP_NODE/$APP_NODE/" k8s/00-build.yaml | kubectl apply -f - >/dev/null || fail "could not start the build"
state=""
t0=$(date +%s)
limit=$(cap 360 330)
while [ $(( $(date +%s) - t0 )) -lt "$limit" ]; do
  state=$(kubectl -n demo get job build -o jsonpath='{.status.conditions[?(@.status=="True")].type}' 2>/dev/null)
  case "$state" in *Complete*|*Failed*) break ;; esac
  sleep 10
done
kubectl -n demo logs job/build --tail=30 2>/dev/null | grep -v '^\[notice\]' | cut -c1-200 || true
case "$state" in *Complete*) ;; *) kubectl -n demo describe job build | tail -15; fail "the build did not finish: ${state:-still running}" ;; esac
echo "build took $(( $(date +%s) - t0 ))s"

echo "== 4. Deploying orders with zero-code OpenTelemetry"
sed -e "s/APP_NODE/$APP_NODE/" -e "s/LAB_ENV/$LAB_NAME/g" k8s/10-app.yaml | kubectl apply -f - >/dev/null || fail "could not deploy orders"
kubectl -n demo rollout status deploy/orders --timeout="$(cap 120 290)s" >/dev/null || { why; fail "orders did not start"; }

n=5
for run in b2-1 b2-2; do
  echo "== $n. Run $run: OpenTelemetry Python $(version_of "$run"), $DOWNLOADS presigned downloads"
  start_run "$run" 100
  drive_run "$run"
  n=$(( n + 1 ))
done

echo "== $n. What Splunk APM stores for each download trace (read by trace ID; up to 5 minutes for the traces to arrive)"
wait_traces "$(cap 300 25)" b2-1 b2-2 || echo "not every trace arrived in time; counting what Splunk returned"
for run in b2-1 b2-2; do report_run "$run"; done
echo "b2-1, first trace, as Splunk APM returns it (AWS's documented example key and a made-up token, not real secrets):"
show_one b2-1

ok=1
for run in b2-1 b2-2; do
  c=$(sum_col "$run" 4); s=$(sum_col "$run" 7)
  [ "${c:-0}" -gt 0 ] && [ "${s:-0}" -gt 0 ] || ok=0
done
if [ "$ok" = 1 ]; then emit reproduced; else emit not_reproduced; fi
