#!/usr/bin/env bash
# THE FIX: the same app and calls, plus a span processor that adds two attributes to the instrumentation's chat span,
# read from xAI's response: gen_ai.usage.reasoning.output_tokens (the OpenTelemetry GenAI attribute) and
# xai.usage.cost_usd (this app's own attribute: cost_in_usd_ticks / 10,000,000,000). Then every trace of both runs is
# read back from Splunk APM by trace ID, waiting until Splunk holds them all (or the time runs out).
# Fixed when, at both efforts, every answered fixed-run trace is in Splunk APM with a chat span whose
# gen_ai.usage.reasoning.output_tokens equals xAI's reasoning tokens for that call and whose xai.usage.cost_usd equals
# xAI's billed cost, and no plain-run chat span carries either attribute.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 820 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
[ -s calls-plain.jsonl ] || fail "reproduce.sh left no calls"

echo "== The fix, as the script runs it: the processor holds the chat span, then adds what the response says"
grep -A12 'class AddUsage' k8s/20-asker.yaml | sed 's/^    /  /'
grep -A3 'if MODE == "fixed":$' k8s/20-asker.yaml | sed 's/^    /  /'

echo "== The Splunk agent's trace pipeline, as deployed (nothing in it drops or renames span attributes)"
kubectl -n splunk get configmap splunk-otel-collector-otel-agent -o jsonpath='{.data.relay}' 2>/dev/null \
  | sed -n '/^    traces:/,/^    [a-z]/p' | head -12 | sed 's/^/  /'

echo "== Run fixed"
ask_run fixed 420
show_calls fixed

echo "== Figures, fixed"
for e in low high; do
  effort_figures fixed "$e"
  hero_lines fixed "$e"
  if [ "$e" = low ]; then LOW_RMIN=$r_min LOW_RMAX=$r_max LOW_BMIN=$b_min LOW_BMAX=$b_max; else HIGH_RMIN=$r_min HIGH_RMAX=$r_max HIGH_BMIN=$b_min HIGH_BMAX=$b_max; fi
done
overlap fixed
echo "fixed: cached-input price the bill implies, USD per million tokens (cached calls only): $(cache_price fixed)"
echo "fixed: prompt_tokens per call: $(jq -s 'map(.prompt_tokens) | unique | map(tostring) | join(", ")' -r calls-fixed.jsonl), for a question of $(grep -A1 'QUESTION = (' k8s/20-asker.yaml | tr -d '\"()' | sed 's/QUESTION = //' | wc -w) words"

echo "== Every trace of both runs, read back from Splunk APM by trace ID"
sleep "$(cap 100 300)"
for m in plain fixed; do
  want=$(wc -l < "calls-$m.jsonl")
  for try in 1 2 3 4; do
    splunk_read "$m"
    [ "$sp_found" -ge "$want" ] && break
    echo "$m: $sp_found of $want traces in Splunk APM so far, reading again"
    sleep "$(cap 40 150)"
  done
  echo "$m: Splunk APM holds $sp_found of $want answered calls' traces. Per trace: effort, and on the chat span: output_tokens, reasoning.output_tokens, xai.usage.cost_usd"
  sed 's/^/  /' "splunk-$m.tsv"
done

echo "== From Splunk APM"
ok=1
for m in plain fixed; do
  for e in low high; do
    asked=$(jq -r --arg e "$e" 'select(.effort == $e) | .trace_id' "calls-$m.jsonl" | wc -l)
    read -r tout found rsn <<< "$(awk -F'\t' -v e="$e" '$2 == e && $3 >= 0 {s += $3; n++} $2 == e && $4 >= 0 {r++} END {printf "%s %d %d\n", (n ? int(s / n * 10 + 0.5) / 10 : -1), n, r}' "splunk-$m.tsv")"
    # per trace: the chat span's reasoning.output_tokens equals xAI's reasoning_tokens, and its xai.usage.cost_usd equals
    # cost_in_usd_ticks / 10,000,000,000 (to within one part in a billion)
    read -r rsame csame cpresent <<< "$(jq -r '[.trace_id, .reasoning_tokens, (.cost_in_usd_ticks // -1)] | @tsv' "calls-$m.jsonl" | awk -F'\t' '
      NR == FNR {r[$1] = $2; t[$1] = $3; next}
      ($1 in r) { if ($4 >= 0 && r[$1] == $4) rs++; if ($5 >= 0) cp++
                  want = t[$1] / 10000000000; d = $5 - want; if (d < 0) d = -d
                  if ($5 >= 0 && want > 0 && d <= want * 1e-9) cs++ }
      END {print rs + 0, cs + 0, cp + 0}' - <(awk -F'\t' -v e="$e" '$2 == e' "splunk-$m.tsv"))"
    usage=$(( rsame < csame ? rsame : csame ))
    echo "$m-$e: $found of $asked traces in Splunk APM; chat span output_tokens avg $tout; chat spans with reasoning.output_tokens $rsn (equal to xAI's $rsame), with xai.usage.cost_usd $cpresent (equal to xAI's billed cost $csame)"
    echo "HERO_MEASURE: trace_output_tokens[$m-$e]=$tout"
    echo "HERO_MEASURE: chat_spans_with_usage[$m-$e]=$usage"
    if [ "$m" = fixed ]; then
      [ "$asked" -ge 5 ] && [ "$found" = "$asked" ] && [ "$rsame" = "$asked" ] && [ "$csame" = "$asked" ] || ok=0
    else
      [ "$rsn" = 0 ] && [ "$cpresent" = 0 ] || ok=0
    fi
  done
done
[ "$ok" = 1 ] && emit fixed || emit not_fixed
