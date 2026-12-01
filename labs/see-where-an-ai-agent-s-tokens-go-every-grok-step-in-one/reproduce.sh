#!/usr/bin/env bash
# BEFORE. A small AI agent on EKS answers one on-call question 4 times ("We sold 200 orders today, but the sales dashboard shows
# 400. Find out why."), letting grok-4.7 call three local tools in a loop, traced by the official OpenTelemetry OpenAI
# instrumentation (opentelemetry-instrumentation-openai-v2 2.4b0) and nothing else. For every model call the log shows xAI's usage
# (prompt, cached, completion, reasoning tokens, billed cost_in_usd_ticks) and the trace ID of the call's chat span.
# Reproduced when at least 3 of the 4 tasks finish, a task takes more than one model call on average, each model call of a task is
# its own trace (as many trace IDs per task as model calls), and the prompt of a task's last call is larger than its first (the
# conversation is resent each call). fix.sh reads the same trace IDs back from Splunk APM. fix.sh adds the agent and tool spans and reads every trace back
# from Splunk APM.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh

start_clock 820 not_reproduced

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN XAI_API_KEY; do [ -n "${!v:-}" ] || fail "$v is not set"; done

echo "== 1. Waiting for the worker node"
ready=0
t0=$(date +%s)
for i in $(seq 1 30); do
  ready=$(kubectl --request-timeout=15s get nodes --no-headers 2>/dev/null | grep -c ' Ready' || true)
  [ "${ready:-0}" -ge 1 ] && break
  [ $(( $(date +%s) - t0 )) -ge 300 ] && break
  sleep 10
done
kubectl --request-timeout=15s get nodes --no-headers -o custom-columns=NAME:.metadata.name,TYPE:.metadata.labels.node\.kubernetes\.io/instance-type || true
[ "${ready:-0}" -ge 1 ] || fail "the node did not become Ready"
kubectl -n kube-system rollout status deploy/coredns --timeout="$(cap 90 600)s" >/dev/null || true

echo "== 2. Installing the Splunk OTel Collector (chart 0.163.1) as the agent that receives the app's traces"
for i in 1 2 3; do
  helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart >/dev/null 2>&1 && helm repo update >/dev/null 2>&1 && break
  sleep 10
done
helm upgrade --install splunk-otel-collector splunk-otel-collector-chart/splunk-otel-collector \
  --version 0.163.1 --namespace splunk --create-namespace \
  --set splunkObservability.realm="$SPLUNK_REALM" \
  --set splunkObservability.accessToken="$SPLUNK_ACCESS_TOKEN" \
  --set clusterName="$LAB_NAME" \
  --set environment="$LAB_NAME" \
  --set cloudProvider=aws \
  --set distribution=eks \
  >/dev/null || fail "collector install failed"
kubectl -n splunk rollout status daemonset/splunk-otel-collector-agent --timeout="$(cap 150 560)s" >/dev/null || fail "collector agent not ready"
echo "collector agent ready on $(kubectl -n splunk get daemonset splunk-otel-collector-agent -o jsonpath='{.status.numberReady}') node(s)"

echo "== 3. The app: the capped lab key as a Kubernetes secret (never printed), the agent, the packages"
kubectl create namespace demo --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n demo create secret generic grok-lab --from-literal=key="$XAI_API_KEY" --dry-run=client -o yaml | kubectl apply -f - >/dev/null || fail "could not store the key"
grep -o 'pip install [^&]*' k8s/20-agent.yaml | head -1
echo "the question and the agent's instructions, as the script holds them:"
grep -E '^ +(SYSTEM|QUESTION) = |^ +"Call one tool' k8s/10-app.yaml | sed 's/^ */  /'
echo "the tools: $(grep -o '"name": "[a-z_]*", "description": "[^"]*"' k8s/12-tools.yaml | sed 's/"name": //; s/, "description": / = /' | tr '\n' ';')"

echo "== 4. Run plain: the OpenTelemetry OpenAI instrumentation only"
agent_run plain 480
show_steps plain trace

echo "== Figures, plain"
run_figures plain
hero_lines plain
echo "plain: trace IDs per task from the chat spans: $(jq -s -r 'group_by(.task) | map("task \(.[0].task): \(map(.trace_id) | unique | length) traces for \(length) model calls") | join("; ")' steps-plain.jsonl)"
ok=1
[ "$n_tasks" -ge 3 ] || ok=0                                                          # at least 3 of 4 tasks finished
awk -v c="$calls_avg" 'BEGIN { exit !(c > 1) }' || ok=0                              # a task takes more than one model call
jq -s -e 'group_by(.task) | all((map(.trace_id) | unique | length) == length)' steps-plain.jsonl >/dev/null || ok=0   # one trace per call
awk -v g="$growth" 'BEGIN { exit !(g > 1) }' || ok=0                                  # the last call's prompt is larger than the first's
[ "$ok" = 1 ] && emit reproduced || emit not_reproduced
