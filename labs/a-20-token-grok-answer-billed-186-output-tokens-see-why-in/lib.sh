# Shared by reproduce.sh and fix.sh. Sourced, never run alone.
# A run = the asker pod in one MODE (plain or fixed): grok-4.7 asked the same question 6 times at reasoning effort low and
# 6 at high, alternating call by call, every call traced by the official OpenTelemetry OpenAI instrumentation and sent to the Splunk
# agent on the node. The pod prints one CALL line per request (xAI's usage) and one SPAN line per span (what the trace
# carries). Efforts alternate call by call. Everything is measured from those lines with jq and awk; the same trace IDs are read back from Splunk APM.
export LC_ALL=C
PRICE_IN=2 PRICE_OUT=6          # grok-4.7 list prices, USD per million tokens (docs.x.ai models page). The page lists no cached-input
                                # price, so a call with cached prompt tokens is flagged and left out of the bill reconstruction.

start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }
why() { kubectl -n demo get pods -o wide | tail -6; kubectl -n demo get events --sort-by=.lastTimestamp | tail -6 | cut -c1-180; kubectl -n demo logs "$1" --tail=15 2>/dev/null | cut -c1-240; }

ask_run() {   # mode (plain or fixed), seconds allowed. Leaves calls-<mode>.jsonl and spans-<mode>.jsonl.
  local mode=$1 pod="asker-$1"
  kubectl -n demo delete pod "$pod" --ignore-not-found --wait=true >/dev/null 2>&1
  sed -e "s/asker-MODE/$pod/" -e "s/value: \"MODE\"/value: \"$mode\"/" -e "s/value: \"RUN\"/value: \"$mode\"/" \
      -e "s/value: \"LAB_ENV\"/value: \"$LAB_NAME\"/" k8s/20-asker.yaml | kubectl apply -f - >/dev/null || fail "could not start $pod"
  date +%s > "start-$mode.txt"
  kubectl -n demo wait pod/"$pod" --for=jsonpath='{.status.phase}'=Succeeded --timeout="$(cap "$2" 120)s" >/dev/null || { why "$pod"; fail "$pod did not finish"; }
  date +%s > "end-$mode.txt"
  kubectl -n demo logs "$pod" > "log-$mode.txt" 2>/dev/null
  sed -n 's/^CALL //p' "log-$mode.txt" > "calls-$mode.jsonl"
  sed -n 's/^SPAN //p' "log-$mode.txt" > "spans-$mode.jsonl"
  grep '^ERROR ' "log-$mode.txt" | head -3 | cut -c1-300
  grep '^DONE ' "log-$mode.txt" || fail "$pod printed no DONE line"
  echo "$mode: $(wc -l < "calls-$mode.jsonl") calls answered, $(wc -l < "spans-$mode.jsonl") spans printed, in $(( $(cat "end-$mode.txt") - $(cat "start-$mode.txt") )) s including pip install"
}

show_calls() {   # mode: every call, raw, as xAI reported it next to the chat span's token counts
  echo "$1: per call (xAI usage | the instrumentation's chat span):"
  jq -sr --slurpfile spans "spans-$1.jsonl" --argjson pin "$PRICE_IN" --argjson pout "$PRICE_OUT" '
    ($spans | map(select(.name | startswith("chat"))) | map({(.trace_id): .attributes}) | add // {}) as $chat
    | .[] | ($chat[.trace_id] // {}) as $s
    | (if .total_tokens == (.prompt_tokens + .completion_tokens + .reasoning_tokens) then .completion_tokens + .reasoning_tokens else .completion_tokens end) as $bo
    | "  \(.effort) #\(.call) \(.ms) ms | prompt \(.prompt_tokens) cached \(.cached_tokens) completion \(.completion_tokens) reasoning \(.reasoning_tokens) total \(.total_tokens) | billed ticks \(.cost_in_usd_ticks) list-price ticks \(((.prompt_tokens - .cached_tokens) * $pin + $bo * $pout) * 10000 | round)\(if .cached_tokens > 0 then " (cached prompt tokens: not priced)" else "" end) | span input \($s["gen_ai.usage.input_tokens"] // "-") output \($s["gen_ai.usage.output_tokens"] // "-") | answer \(.answer_chars) chars: \(.answer[0:70])"' "calls-$1.jsonl"
}

effort_figures() {   # mode, effort. Prints one figures line and sets the shell variables the HERO lines read.
  local mode=$1 effort=$2 out
  out=$(jq -sr --arg e "$effort" --slurpfile spans "spans-$mode.jsonl" --argjson pin "$PRICE_IN" --argjson pout "$PRICE_OUT" '
    ($spans | map(select(.name | startswith("chat"))) | map({(.trace_id): .attributes}) | add // {}) as $chat
    | [ .[] | select(.effort == $e) ] as $c
    | def r1: (. * 10 | round) / 10;  def r4: (. * 10000 | round) / 10000;
      def usd1k(t): t / 10000000000 * 1000;
      ($c | map(($chat[.trace_id] // {}) as $s | . + {s_in: ($s["gen_ai.usage.input_tokens"] // -1), s_out: ($s["gen_ai.usage.output_tokens"] // -1),
                                                    s_rsn: ($s["gen_ai.usage.reasoning.output_tokens"] // null)})) as $c
    | ($c | map(.total_tokens == (.prompt_tokens + .completion_tokens + .reasoning_tokens)) | all) as $apart
    | ($c | map(. + {billed_out: (if $apart then .completion_tokens + .reasoning_tokens else .completion_tokens end)})) as $c
    | ($c | map(. + {unseen: (if .s_out < 0 then -1 else (.billed_out - .s_out) / .billed_out * 100 end),
                     billed: usd1k(.cost_in_usd_ticks // 0),
                     recon: (((.prompt_tokens - .cached_tokens) * $pin + .billed_out * $pout) / 1000000 * 1000),
                     rticks: (((.prompt_tokens - .cached_tokens) * $pin + .billed_out * $pout) * 10000),
                     est: (if .s_out < 0 then -1 else ((.s_in * $pin + .s_out * $pout) / 1000000 * 1000) end)})) as $c
    | def st(f): ($c | map(f)) as $v | if ($v | length) == 0 then [-1, -1, -1] else [($v | add / length), ($v | min), ($v | max)] end;
      (st(.reasoning_tokens)) as $r | (st(.unseen)) as $u | (st(.billed)) as $b
    | ($c | map(.ms) | sort) as $ms
    | [ ($c | length), (st(.completion_tokens)[0] | r1),
        ($r[0] | r1), $r[1], $r[2],
        (st(.s_out)[0] | r1), ($c | map(select(.s_rsn != null)) | length),
        (if $apart then 1 else 0 end),
        ($u[0] | r1), ($u[1] | r1), ($u[2] | r1),
        ($b[0] | r4), ($b[1] | r4), ($b[2] | r4),
        (st(.recon)[0] | r4), (st(.est)[0] | r4), (st(.cached_tokens)[0] | r1),
        ($c | map(select(.cached_tokens == 0 and .cost_in_usd_ticks != null and .cost_in_usd_ticks > 0
                         and ((.rticks - .cost_in_usd_ticks) | fabs) <= 0.01 * .cost_in_usd_ticks)) | length),
        ($c | map(select(.cached_tokens > 0)) | length),
        (if ($ms | length) == 0 then -1 else $ms[(($ms | length) - 1) / 2 | floor] end) ] | @tsv' "calls-$mode.jsonl")
  read -r n c_avg r_avg r_min r_max so_avg so_rsn apart unseen u_min u_max billed b_min b_max recon est cached rmatch ncached p50 <<< "$out"
  failed=$(grep -c "\"effort\": \"$effort\"" <(grep '^ERROR ' "log-$mode.txt") || true)
  echo "$mode-$effort: $n calls, completion_tokens avg $c_avg, reasoning_tokens avg $r_avg (min $r_min, max $r_max), cached prompt tokens avg $cached, reasoning counted apart $apart, chat span output_tokens avg $so_avg, chat spans carrying reasoning.output_tokens $so_rsn"
  echo "$mode-$effort: unseen output $unseen % (min $u_min, max $u_max), billed USD per 1,000 calls $billed (min $b_min, max $b_max), list-price reconstruction of the full usage $recon (within 1% of the bill in $rmatch of $n calls; calls with cached prompt tokens: $ncached), span-only estimate $est, median $p50 ms, failed $failed"
}

hero_lines() {   # mode, effort: the HERO_MEASURE lines for the figures just printed
  local e="$1-$2"
  echo "HERO_MEASURE: completion_tokens[$e]=$c_avg"
  echo "HERO_MEASURE: reasoning_tokens[$e]=$r_avg"
  echo "HERO_MEASURE: reasoning_counted_apart[$e]=$apart"
  echo "HERO_MEASURE: unseen_output_pct[$e]=$unseen"
  echo "HERO_MEASURE: billed_usd_per_1000_calls[$e]=$billed"
  echo "HERO_MEASURE: recon_match_calls[$e]=$rmatch"
  echo "HERO_MEASURE: span_estimate_usd_per_1000_calls[$e]=$est"
  echo "HERO_MEASURE: calls_failed[$e]=$failed"
}

overlap() {   # mode: whether the low and high ranges (min to max) of reasoning tokens and billed cost overlap.
              # Run after effort_figures for low, then high, saving each range in LOW_* and HIGH_*.
  local r b
  r=$(awk -v a="$LOW_RMAX" -v b="$HIGH_RMIN" -v c="$HIGH_RMAX" -v d="$LOW_RMIN" 'BEGIN { print (a >= b && c >= d) ? 1 : 0 }')
  b=$(awk -v a="$LOW_BMAX" -v b="$HIGH_BMIN" -v c="$HIGH_BMAX" -v d="$LOW_BMIN" 'BEGIN { print (a >= b && c >= d) ? 1 : 0 }')
  echo "$1: low and high ranges overlap: reasoning tokens $r, billed cost $b (1 = overlap, so a low-vs-high difference is not shown by these calls)"
}

cache_price() {   # mode: the cached-input price each call's bill implies, in USD per million tokens:
                  # (billed ticks - uncached input and billed output at list prices) / cached tokens, for calls with cached tokens
  jq -sr --argjson pin "$PRICE_IN" --argjson pout "$PRICE_OUT" '
    map(select(.cached_tokens > 0 and .cost_in_usd_ticks != null)
        | (if .total_tokens == (.prompt_tokens + .completion_tokens + .reasoning_tokens) then .completion_tokens + .reasoning_tokens else .completion_tokens end) as $bo
        | (.cost_in_usd_ticks - ((.prompt_tokens - .cached_tokens) * $pin + $bo * $pout) * 10000) / .cached_tokens / 10000) as $p
    | if ($p | length) == 0 then "none" else "\($p | length) calls, avg \($p | add / length * 10000 | round / 10000), min \($p | min * 10000 | round / 10000), max \($p | max * 10000 | round / 10000)" end' "calls-$1.jsonl"
}
