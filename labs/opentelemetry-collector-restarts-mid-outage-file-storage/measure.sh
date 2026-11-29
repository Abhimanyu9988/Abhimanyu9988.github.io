# Shared by fix.sh and reproduce.sh, sourced after lib.sh: the per-run counts and the summary.
# A new pod's counters start at 0, so each count is (old pod's final read - old pod at the run's start) + new pod at the
# end. gw-<run>-start/pre/old/new/end.txt hold those reads: start of the run, just before the delete, the old pod's final
# read (scrape sidecar), the new pod's first read after Ready, and the end.

gv() { sed -n "s/^GW $2=//p" "gw-$1.txt" | head -1; }   # read file suffix, count name
both() {   # run label, count name: the old pod's part plus the new pod's part
  awk -v s="$(gv "$1-start" "$2")" -v o="$(gv "$1-old" "$2")" -v e="$(gv "$1-end" "$2")" 'BEGIN { printf "%.0f", (o - s) + e }'
}

traces() {   # run label: traces the load's 4 workers say they generated
  grep 'traces generated' "load-$1.txt" | grep -oE '"traces": ?[0-9]+|traces=[0-9]+' | grep -oE '[0-9]+$' | awk '{t += $1} END {printf "%.0f", t}'
}

# From the watcher's 2 s reads (only reads that reached a gateway): spans/s accepted from 2 s to 10 s (before the outage,
# the load rate check), the highest queue before the outage and in the run, and seconds from the relay's return until the
# queue is back at or below its pre-outage level for 3 reads in a row.
watch_figures() {   # run label. Sets rate, pre_peak, peak, drained.
  local t_load t_down t_up
  read -r _ t_load _ t_down t_up < <(awk -v r="$1" '$1 == r' runs.txt)
  read -r rate pre_peak peak drained < <(awk -v l="$t_load" -v d="$t_down" -v u="$t_up" '
    { t = $2; for (i = 3; i <= NF; i++) { split($i, kv, "="); v[kv[1]] = kv[2] + 0 }
      if (!v["up"]) next
      if (t >= l + 2 && a0 == "") { a0 = v["accepted"]; t0 = t }
      if (t <= l + 10) { a1 = v["accepted"]; t1 = t }
      if (v["size"] > pk) pk = v["size"]
      if (t < d && v["size"] > pp) pp = v["size"]
      if (t >= u && dr == "") { if (v["size"] <= pp + 0) { if (++low == 1) first = t; if (low >= 3) dr = first - u } else low = 0 } }
    END { r = (t1 > t0) ? (a1 - a0) / (t1 - t0) : 0; printf "%.1f %.0f %.0f %s\n", r, pp + 0, pk + 0, (dr == "" ? -1 : dr) }' "q-$1.txt")
}

measures() {   # run label: the sender's count, the gateway's counts across the restart, the relay's count, the restart
  local gen tr acc ref enq sent lost notacc qb qd qr ready workers t_del t_gone t_ready rc nu rt ru sig lr preacc
  tr=$(traces "$1"); gen=$(( ${tr:-0} * 2 )); workers=$(grep -c 'traces generated' "load-$1.txt")
  watch_figures "$1"
  read -r _ t_del t_gone t_ready rc _ < "restart-$1.txt"
  grep -q '^GW accepted=' "gw-$1-old.txt" || fail "$1: no final read of the old pod from the scrape sidecar"
  acc=$(both "$1" accepted); ref=$(both "$1" refused); enq=$(both "$1" enqueue_failed); sent=$(both "$1" sent)
  lost=$(( acc - sent )); notacc=$(( gen - acc ))
  qb=$(gv "$1-old" queue_size); qb=${qb%.*}; qd=$(gv "$1-pre" queue_size); qd=${qd%.*}; preacc=$(gv "$1-pre" accepted); preacc=${preacc%.*}
  nu=$(gv "$1-new" up)
  if [ "${nu:-0}" = 1 ]; then
    qr=$(awk -v q="$(gv "$1-new" queue_size)" -v a="$(gv "$1-new" accepted)" -v s="$(gv "$1-new" sent)" 'BEGIN { printf "%.0f", q - a + s }')
  else qr=-1; fi
  ready=$(( t_ready - t_del ))
  rt=$(sed -n 's/^RELAY total=\([0-9]*\).*/\1/p' "relay-$1.txt"); ru=$(sed -n 's/.*unique=\([0-9]*\)$/\1/p' "relay-$1.txt")
  sig=$(sed -n 's/^sigterm=\([0-9.]*\).*/\1/p' "last-$1.meta"); lr=$(sed -n 's/.*last_read=\([0-9.]*\)$/\1/p' "last-$1.meta")
  echo "$1 old pod read just before the delete: $(grep -E '^GW (accepted|sent|queue_size)=' "gw-$1-pre.txt" | tr '\n' ' ')"
  echo "$1 old pod's final read (scrape sidecar, $(awk -v s="${sig:-0}" -v l="${lr:-0}" 'BEGIN { printf "%.1f", l - s }')s after SIGTERM): $(grep -E '^GW (accepted|sent|queue_size)=' "gw-$1-old.txt" | tr '\n' ' ')"
  echo "$1 new pod at its first read after Ready: $(grep -E '^GW (up|accepted|sent|queue_size)=' "gw-$1-new.txt" | tr '\n' ' ')"
  echo "$1 new pod at the end: $(grep -E '^GW (accepted|refused|enqueue_failed|sent|send_failed|queue_size)=' "gw-$1-end.txt" | tr '\n' ' ')"
  echo "$1 queue reads: $(grep -c 'up=1' "q-$1.txt") answered, $(grep -c 'up=0' "q-$1.txt") unanswered (gateway restarting); highest size $peak (before the outage: $pre_peak)"
  echo "$1: the load ran at $rate spans/s from 2 s to 10 s (gateway accepted, before the outage) and generated $tr traces = $gen spans in 50 s ($workers workers reported, 2 spans a trace); the gateway accepted $acc across both pods, refused $ref attempts, failed to enqueue $enq, sent $sent"
  echo "$1: the relay received ${rt:-?} spans of this run, ${ru:-?} unique (gateway sent $sent, accepted $acc; accepted - relay unique = $(( acc - ${ru:-0} )))"
  echo "$1: queue_at_delete_cmd $qd, queue in the old pod's final read $qb; the new pod brought back $qr (its first queue read - what it accepted + what it sent; brought back - final queue = $(( qr - ${qb:-0} ))); Ready ${ready}s after the delete (old pod gone after $(( t_gone - t_del ))s)"
  echo "$1: accepted but never sent $lost; generated but never accepted $notacc; drain complete $drain_complete; queue back to its pre-outage level ${drained}s after the relay returned (-1: not within the reads)"
  echo "HERO_MEASURE: load_spans_generated[$1]=${gen:-0}"
  echo "HERO_MEASURE: gateway_spans_accepted[$1]=$acc"
  echo "HERO_MEASURE: queue_before_restart[$1]=${qb:-0}"
  echo "HERO_MEASURE: queue_restored[$1]=$qr"
  echo "HERO_MEASURE: seconds_to_ready[$1]=$ready"
  echo "HERO_MEASURE: gateway_spans_sent[$1]=$sent"
  echo "HERO_MEASURE: accepted_not_sent[$1]=$lost"
  echo "HERO_MEASURE: seconds_to_drain[$1]=$drained"
  echo "HERO_MEASURE: drain_complete[$1]=$drain_complete"
  echo "$1 ${gen:-0} $acc ${qb:-0} $qr $ready $sent $lost $drained $drain_complete $notacc ${ru:-0} ${rt:-0} $rate" >> results.txt
  [ "$workers" = 4 ] || fail "$1: $workers of 4 load workers reported a count, so the sender's total isn't known"
  awk -v r="$rate" 'BEGIN { exit !(r >= 54 && r <= 66) }' || fail "$1: the load ran at $rate spans/s before the outage, outside 54 to 66, so the stated 60 spans/s doesn't hold"
  [ "$acc" -gt 0 ] || fail "the gateway accepted no spans in $1"
  [ -n "$ru" ] || fail "$1: the relay's spans could not be counted"
  # The final read must hold at least what the read before the delete saw, or it isn't the old pod's last count.
  awk -v f="$(gv "$1-old" accepted)" -v p="${preacc:-0}" 'BEGIN { exit !(f + 0 >= p + 0) }' || fail "$1: the old pod's final accepted count is below the one read before the delete"
  [ "${qd:-0}" -gt 0 ] || echo "note: $1 had an empty queue at the delete, so the outage may not have reached the gateway"
}

# results.txt columns: 1 run, 2 generated, 3 accepted, 4 queue before restart, 5 restored, 6 seconds to ready, 7 sent,
# 8 accepted not sent, 9 seconds to drain, 10 drain complete, 11 generated not accepted, 12 relay unique, 13 relay total,
# 14 load rate before the outage (spans/s).
col() { awk -v r="$1" -v c="$2" '$1 == r {print $c}' results.txt; }   # run, column number
summary() {
  printf '%-9s %6s %9s %9s %7s %8s %8s %7s %7s %9s %9s %8s %8s\n' run rate/s generated accepted sent relay_unq relay_all q_before restored ready_s acc_unsent drain_s complete
  while read -r r a b c d e f g h i j k l m; do printf '%-9s %6s %9s %9s %7s %8s %8s %7s %7s %9s %9s %8s %8s\n' "$r" "$m" "$a" "$b" "$f" "$k" "$l" "$c" "$d" "$e" "$g" "$h" "$i"; done < results.txt
  echo "(acc_unsent = accepted by the gateway - sent by it. relay_unq = spans of the run the relay received, unique by trace and span ID.)"
  echo "(generated - accepted, mostly spans sent while no gateway pod was up: $(awk '{printf "%s %s  ", $1, $11}' results.txt))"
}
