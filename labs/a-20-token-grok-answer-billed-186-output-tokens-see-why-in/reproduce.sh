#!/usr/bin/env bash
# BEFORE. An app calls grok-4.7 through xAI's OpenAI-compatible API, traced by the official OpenTelemetry OpenAI
# instrumentation (opentelemetry-instrumentation-openai-v2 2.4b0) and nothing else. Same question, 6 calls at reasoning
# effort low and 6 at high, alternating. For every call the log shows xAI's usage (prompt, completion, reasoning, total tokens and the
# billed cost_in_usd_ticks) next to the token counts the chat span carries.
# Reproduced when, at both efforts, xAI reports reasoning tokens, counts them apart from completion_tokens (total =
# prompt + completion + reasoning), and the chat span's gen_ai.usage.output_tokens equals completion_tokens, so the span
# leaves the reasoning part of the billed output out, and carries no reasoning attribute of its own. fix.sh adds two attributes and reads every trace back from Splunk APM.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh

start_clock 820 not_reproduced

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN XAI_API_KEY; do [ -n "${!v:-}" ] || fail "$v is not set"; done

echo "== 1. Waiting for the worker node"
ready=0
t0=$(date +%s)
while [ $(( $(date +%s) - t0 )) -lt 300 ]; do
  ready=$(kubectl --request-timeout=15s get nodes --no-headers 2>/dev/null | grep -c ' Ready' || true)
  [ "${ready:-0}" -ge 1 ] && break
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

echo "== 3. The app: the capped lab key as a Kubernetes secret (never printed), the script, the packages"
kubectl create namespace demo --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n demo create secret generic grok-lab --from-literal=key="$XAI_API_KEY" --dry-run=client -o yaml | kubectl apply -f - >/dev/null || fail "could not store the key"
grep -o 'pip install [^&]*' k8s/20-asker.yaml | head -1
echo "the question, as the script holds it:"; grep -A1 'QUESTION = (' k8s/20-asker.yaml | sed 's/^ */  /'

echo "== 4. Run plain: the OpenTelemetry instrumentation only"
ask_run plain 420
show_calls plain

echo "== Figures, plain"
ok=1
for e in low high; do
  effort_figures plain "$e"
  hero_lines plain "$e"
  if [ "$e" = low ]; then LOW_RMIN=$r_min LOW_RMAX=$r_max LOW_BMIN=$b_min LOW_BMAX=$b_max; else HIGH_RMIN=$r_min HIGH_RMAX=$r_max HIGH_BMIN=$b_min HIGH_BMAX=$b_max; fi
  [ "$n" -ge 5 ] || ok=0                                             # at least 5 of the 6 calls answered
  [ "$so_rsn" = 0 ] || ok=0                                          # the plain chat span carries no reasoning attribute
  awk -v r="$r_avg" 'BEGIN { exit !(r > 0) }' || ok=0                # xAI reported reasoning tokens
  [ "$apart" = 1 ] || ok=0                                           # ...apart from completion_tokens
  awk -v s="$so_avg" -v c="$c_avg" 'BEGIN { exit !(s == c) }' || ok=0  # the chat span carries completion_tokens only
done
overlap plain
echo "plain: cached-input price the bill implies, USD per million tokens (cached calls only): $(cache_price plain)"
echo "plain: prompt_tokens per call: $(jq -s 'map(.prompt_tokens) | unique | map(tostring) | join(", ")' -r calls-plain.jsonl), for a question of $(grep -A1 'QUESTION = (' k8s/20-asker.yaml | tr -d '\"()' | sed 's/QUESTION = //' | wc -w) words"
[ "$ok" = 1 ] && emit reproduced || emit not_reproduced
