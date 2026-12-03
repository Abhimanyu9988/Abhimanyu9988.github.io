#!/usr/bin/env bash
# AFTER: the same 0.166.0 Collector with one exporter setting changed, resource_to_telemetry_conversion enabled: true
# replaced by resource_constant_labels included: ["*"] (constant.yaml, the README's equivalent). Two runs. Then every run,
# reproduce.sh's too, is read back from Splunk: the request count series the agent scraped, their pod dimension and the
# count, against what the pods counted.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 880 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done
NODE_A=$(cat node-a.txt) && NODE_B=$(cat node-b.txt) || fail "no nodes recorded"
for r in v165-legacy-1 v165-legacy-2 v166-legacy-1 v166-legacy-2; do [ -s "truth-$r.txt" ] && [ -s "metrics-$r.json" ] || fail "reproduce.sh's run $r is missing"; done

echo "== 1. The one change: the exporter block in legacy.yaml and in constant.yaml (nothing else differs)"
kubectl -n demo get configmap otelcol-conf -o jsonpath='{.data.legacy\.yaml}' > legacy.yaml
kubectl -n demo get configmap otelcol-conf -o jsonpath='{.data.constant\.yaml}' > constant.yaml
diff legacy.yaml constant.yaml | grep '^[<>]' | sed 's/^/  /'
[ "$(diff legacy.yaml constant.yaml | grep -c '^[<>]')" = 4 ] || fail "legacy.yaml and constant.yaml differ in more than the exporter setting"

for run in v166-constant-1 v166-constant-2; do
  echo "== Run $run (Collector $(version_of "$run"), $(config_of "$run").yaml)"
  start_run "$run" 150
  load_run "$run" "$(cap 90 200)"
  measures "$run"
done

echo "== 2. Every run in Splunk"
problems=0
e=$(sed -n 's/^LOAD end=\([0-9]*\).*/\1/p' load-v166-constant-2.txt); w=$(( ${e:-0} + 50 - $(date +%s) ))
[ "$w" -gt 0 ] && [ "$w" -lt 120 ] && sleep "$w"   # the newest run's last scrape has reached Splunk by then
for run in v165-legacy-1 v165-legacy-2 v166-legacy-1 v166-legacy-2 v166-constant-1 v166-constant-2; do
  d=""; nm=""
  splunk_run_patiently "$run" "$(cap 90 100)"
  want=$(cat "truth-$run.txt")
  if [ "$sp_series" = error ]; then problems=$((problems + 1)); continue; fi
  echo "HERO_MEASURE: pod_orders[$run]=$want"
  echo "HERO_MEASURE: splunk_post_series[$run]=$sp_series"
  echo "HERO_MEASURE: splunk_pod_dim_series[$run]=$sp_pod"
  echo "HERO_MEASURE: splunk_pods_labelled[$run]=${sp_pods:-0}"
  echo "HERO_MEASURE: splunk_post_count[$run]=$sp_count"
  [ "${sp_up_series:-0}" -gt 0 ] && echo "HERO_MEASURE: splunk_up_max[$run]=$sp_up"
  # The request count metric's name, at /metrics and in Splunk, against v165-legacy-1 (0.166.0 makes add_metric_suffixes
  # stable, so a renamed metric would show here and not be mistaken for a label change). Runs with data only.
  if [ "$sp_series" -gt 0 ] && [ -s "names-$run.txt" ] && case "$run" in v166-legacy-*) false ;; esac; then
    nm=0; [ "$(cat "names-$run.txt")" = "$(cat names-v165-legacy-1.txt)" ] && [ "$sp_names" = "$(cat sp-names-v165-legacy-1.txt 2>/dev/null || echo "$sp_names")" ] && nm=1
    [ "$run" = v165-legacy-1 ] && echo "$sp_names" > sp-names-v165-legacy-1.txt
    echo "  $run metric name: /metrics $(cat "names-$run.txt"), Splunk $sp_names, match $nm"
    echo "HERO_MEASURE: metric_name_matches_v165[$run]=$nm"
  fi
  if [ -s dims-v165-legacy-1.txt ] && [ "$sp_series" -gt 0 ]; then
    d=$(diff <(tr ',' '\n' < dims-v165-legacy-1.txt) <(tr ',' '\n' < "dims-$run.txt") | grep -c '^[<>]')
    echo "  $run dimension names that differ from v165-legacy-1: $d $(diff <(tr ',' '\n' < dims-v165-legacy-1.txt) <(tr ',' '\n' < "dims-$run.txt") | grep '^[<>]' | tr '\n' ' ' | cut -c1-200)"
  fi
  case "$run" in
    v166-legacy-*) ;;
    *) echo "  $run Splunk count minus pods: $sp_count - $want = $(( sp_count - want ))"
       echo "HERO_MEASURE: kept_splunk_pods_labelled[$run]=$sp_pods"
       echo "HERO_MEASURE: kept_splunk_count_minus_pods[$run]=$(( sp_count - want ))" ;;
  esac
  case "$run" in
    v166-legacy-*) ;;   # measured, not a condition: what Splunk holds after the upgrade with the old config is the finding
    *) [ "$sp_count" = "$want" ] || { echo "  $run: Splunk's POST 200 count $sp_count, the pods counted $want"; problems=$((problems + 1)); }
       [ "${d:-1}" = 0 ] || { echo "  $run: dimension names differ from v165-legacy-1"; problems=$((problems + 1)); }
       [ "$sp_pods" = 2 ] && [ "$sp_pod" = "$sp_series" ] || { echo "  $run: $sp_series series, $sp_pod with k8s_pod_name, from $sp_pods pods; expected both pods, every series labelled"; problems=$((problems + 1)); } ;;
  esac
done

echo "== 3. resource_constant_labels on 0.166.0 against resource_to_telemetry_conversion on 0.165.0, at /metrics"
for run in v166-constant-1 v166-constant-2; do
  want=$(cat "truth-$run.txt")
  jq -e --argjson w "$want" '.reachable == 1 and .pod_label_series == 2 and .post_series == 2 and .post_count == $w' "metrics-$run.json" >/dev/null ||
    { echo "  $run: /metrics did not show both pods' labelled series adding up to $want"; problems=$((problems + 1)); }
  # The same labels as before the upgrade: no label name added or missing against v165-legacy-1.
  [ "$(diff <(tr ',' '\n' < labels-v165-legacy-1.txt) <(tr ',' '\n' < "labels-$run.txt") | grep -c '^[<>]')" = 0 ] ||
    { echo "  $run: label names at /metrics differ from v165-legacy-1"; problems=$((problems + 1)); }
done
echo "problems: $problems"
[ "$problems" = 0 ] && emit fixed || emit not_fixed
