#!/usr/bin/env bash
# THE FIX: the same agent, question and tools, plus the OpenTelemetry GenAI agent spans: an "invoke_agent order-checker" span around
# each task, carrying the task's totals when it ends (gen_ai.usage.input_tokens, gen_ai.usage.output_tokens = answer + reasoning,
# xai.usage.cost_usd), and an "execute_tool {name}" span around each tool call. Then every trace of both runs is read back from
# Splunk APM by trace ID, waiting until Splunk holds them all (or the time runs out).
# Fixed when at least 3 of 4 fixed tasks finish and, for every finished one, Splunk APM holds exactly one trace with all of the
# task's chat spans, one execute_tool span per tool call, and an invoke_agent span whose input tokens, output tokens and cost equal
# the sums of xAI's usage for that task (the app sets them, so this proves they reach Splunk intact); and, for every finished plain
# task, each model call is its own trace in Splunk APM. A failed call's chat span is counted apart, against the ERROR lines.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 820 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
[ -s steps-plain.jsonl ] || fail "reproduce.sh left no model calls"

echo "== The fix, as the script runs it: a span around each task and each tool call, and the task's totals on the task's span"
grep -A5 '^    def agent_span' k8s/11-telemetry.yaml | sed 's/^/  /'
grep -A5 '^    def tool_span' k8s/11-telemetry.yaml | sed 's/^/  /'
grep -A4 'if aspan is not None:' k8s/10-app.yaml | sed 's/^/  /'

echo "== The Splunk agent's trace pipeline, as deployed (nothing in it drops or renames span attributes)"
kubectl -n splunk get configmap splunk-otel-collector-otel-agent -o jsonpath='{.data.relay}' 2>/dev/null \
  | sed -n '/^    traces:/,/^    [a-z]/p' | head -12 | sed 's/^/  /'

echo "== Run fixed"
agent_run fixed 480
show_steps fixed

echo "== Figures, fixed"
run_figures fixed
hero_lines fixed

echo "== Every trace of both runs, read back from Splunk APM by trace ID"
sleep "$(cap 100 300)"
for m in plain fixed; do
  want_chat=$(wc -l < "steps-$m.jsonl")
  for try in 1 2 3 4; do
    splunk_read "$m"
    got_chat=$(awk -F'\t' '{s += $4} END {print s + 0}' "splunk-$m.tsv")
    [ "$sp_found" -ge "$sp_wanted" ] && [ "$got_chat" -ge "$want_chat" ] && break
    echo "$m: $sp_found of $sp_wanted traces and $got_chat of $want_chat chat spans in Splunk APM so far, reading again"
    sleep "$(cap 40 150)"
  done
  echo "$m: Splunk APM holds $sp_found of $sp_wanted trace IDs and $got_chat of $want_chat chat spans. Per trace: task, spans, chat, chat with an error, execute_tool, invoke_agent, and the invoke_agent span's input tokens, output tokens, cost"
  [ "$m" = fixed ] && sed 's/^/  /' "splunk-$m.tsv"
  echo "$m: span names in task 1's first trace, as Splunk APM holds them: $(splunk_ops "$m")"
done

echo "== From Splunk APM"
ok=1
for m in plain fixed; do
  # per task: what the app made (model calls, tool calls, finished 1/0, failed calls), then what Splunk APM holds for it
  errs=$(sed -n 's/^ERROR //p' "log-$m.txt" | jq -sc 'group_by(.task) | map({(.[0].task | tostring): length}) | add // {}')
  jq -r --argjson e "$errs" '[.task, .steps, (.tools | length), .prompt_tokens, .billed_output, .cost_in_usd_ticks,
                              (if .finish_reason == "error" or .steps == 0 then 0 else 1 end), ($e[.task | tostring] // 0)] | @tsv' "tasks-$m.jsonl" > "want-$m.tsv"
  awk -F'\t' '
    NR == FNR { steps[$1] = $2; tools[$1] = $3; inp[$1] = $4; out[$1] = $5; ticks[$1] = $6; done[$1] = $7; err[$1] = $8; next }
    { if ($4 > 0) tr[$2]++; chat[$2] += $4; cerr[$2] += $5; tool[$2] += $6; agent[$2] += $7
      want = ticks[$2] / 10000000000; d = $10 - want; if (d < 0) d = -d
      if ($7 > 0 && $8 == inp[$2] && $9 == out[$2] && $10 >= 0 && d <= want * 1e-9) mt[$2] = 1 }
    END { for (k in steps) printf "%s\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\n", k, steps[k], tools[k], done[k], err[k], tr[k] + 0, chat[k] + 0, cerr[k] + 0, tool[k] + 0, agent[k] + 0, mt[k] + 0 }' \
    "want-$m.tsv" "splunk-$m.tsv" | sort -n > "per-task-$m.tsv"
  echo "$m: per task: task, model calls, tool calls, finished, failed calls | in Splunk APM: traces, chat spans, chat spans with an error, execute_tool spans, invoke_agent spans, totals match"
  sed 's/^/  /' "per-task-$m.tsv"
  read -r fin traces tools_sp agents_ok complete excluded <<< "$(awk -F'\t' '
    $4 == 1 { n++; t += $6; if ($6 >= 1 && $7 == $2) c++ } $4 != 1 { x = x (x ? "," : "") $1 }
    { s += $9; a += $11 }
    END { printf "%d %s %d %d %d %s\n", n, (n ? int(t / n * 100 + 0.5) / 100 : -1), s, a, c, (x ? x : "none") }' "per-task-$m.tsv")"
  made_tools=$(wc -l < "tools-$m.jsonl")
  echo "$m: $fin finished tasks (left out of the checks: $excluded); traces per finished task in Splunk APM avg $traces; tasks with every chat span in Splunk $complete of $fin; execute_tool spans in Splunk APM $tools_sp for $made_tools tool calls; invoke_agent spans carrying the task's exact totals $agents_ok"
  echo "$m: failed model calls $(grep -c '^ERROR ' "log-$m.txt" || true), chat spans with an error in Splunk APM $(awk -F'\t' '{s += $5} END {print s + 0}' "splunk-$m.tsv") (a plain failed call is its own trace and isn't read)"
  echo "HERO_MEASURE: traces_per_task[$m]=$traces"
  if [ "$m" = fixed ]; then        # the plain run makes no agent or tool spans, so these two are fixed-only readbacks
    echo "HERO_MEASURE: tool_spans_in_splunk[fixed]=$tools_sp"
    echo "HERO_MEASURE: agent_spans_with_totals[fixed]=$agents_ok"
  fi
  if [ "$m" = fixed ]; then
    # every finished task: one trace, all its chat spans, one execute_tool span per tool call, the invoke_agent totals equal xAI's sums
    [ "$fin" -ge 3 ] && [ "$complete" = "$fin" ] && awk -F'\t' '$4 == 1 && ($6 != 1 || $9 != $3 || $11 != 1) {exit 1}' "per-task-$m.tsv" || ok=0
  else
    # every finished task: each of its model calls is its own trace in Splunk APM
    [ "$fin" -ge 3 ] && [ "$complete" = "$fin" ] && awk -F'\t' '$4 == 1 && $6 != $2 {exit 1}' "per-task-$m.tsv" || ok=0
  fi
done
[ "$ok" = 1 ] && emit fixed || emit not_fixed
