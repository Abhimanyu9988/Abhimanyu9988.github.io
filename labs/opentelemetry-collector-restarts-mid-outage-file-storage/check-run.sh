# Sourced by check.sh: one short run of a config on Docker (gateway, sidecar, relay, load, stop and replace).
gateway() {   # config, run label, pod id: a gateway container on the shared queue mount, with the scrape sidecar beside it
  docker run -d --name gateway --network lab -e LAB_RUN="$2" -v "$PWD/c/conf:/conf:ro" -v "$PWD/c/q:/var/lib/otelcol/queue" \
    "$GATEWAY" "--config=/conf/$1" >/dev/null
  for i in $(seq 1 30); do docker logs gateway 2>&1 | grep -q 'Everything is ready' && break; sleep 1; done
  docker logs gateway 2>&1 | grep -q 'Everything is ready' || { docker logs gateway 2>&1 | tail -20; fail "the gateway didn't start with $1"; }
  docker run -d --name scrape --network container:gateway -e LAB_RUN="$2" -e POD_UID="$3" \
    -v "$PWD/c/q:/q" -v "$PWD/c/stats:/stats:ro" "$PY" python /stats/scrape.py >/dev/null
}

run() {   # config
  local cfg=$1 r=${1%.yaml}
  echo "== $r: 40 s of load, the relay stopped from 5 s to 25 s, the gateway replaced at 12 s"
  docker rm -f gateway scrape relay load >/dev/null 2>&1 || true
  docker run --rm -v "$PWD/c/q:/q" "$INIT" sh -c "$INIT_CMD"
  docker run --rm -v "$PWD/c/out:/out" "$INIT" sh -c "$RELAY_INIT_CMD"
  docker run -d --name relay --network lab -e POD_NAME="relay-$r" -v "$PWD/c/conf:/conf:ro" -v "$PWD/c/out:/out" "$GATEWAY" --config=/conf/relay.yaml >/dev/null
  for i in $(seq 1 30); do docker logs relay 2>&1 | grep -q 'Everything is ready' && break; sleep 1; done
  gateway "$cfg" "$r" old
  docker run -d --name load --network lab "$LOADGEN" $(sed "s/lab.run=\"check\"/lab.run=\"$r\"/" c/load-args.txt | tr '\n' ' ') >/dev/null
  local tl; tl=$(date +%s)
  sleep 5
  docker stop -t 2 relay >/dev/null
  sleep 7
  stats > "c/gw-$r-pre.txt"
  local rate; rate=$(awk -v a="$(val "c/gw-$r-pre.txt" accepted)" -v s="$(( $(date +%s) - tl ))" 'BEGIN { printf "%.1f", a / s }')
  echo "$r: load rate before the stop: $rate spans/s (accepted / seconds since the load started)"
  echo "$rate" > "c/rate-$r.txt"
  sleep 1   # the sidecar reads every 0.25 s, so its last read comes after the read above
  local t0; t0=$(date +%s)
  docker stop -t 30 gateway >/dev/null & docker stop -t 30 scrape >/dev/null & wait   # SIGTERM to both, as kubelet does
  echo "$r: old gateway stopped after $(( $(date +%s) - t0 ))s; queue directory now: $(qdir "$r" | tr '\n' ' ')"
  docker logs gateway 2>&1 | grep -iE 'shut|drop|storage|queue' | grep -v 'Exporting failed' | tail -3 | cut -c1-200 || true
  docker run --rm -v "$PWD/c/q:/q:ro" -v "$PWD/c/stats:/stats:ro" "$PY" python /stats/gwstats.py file "/q/last-$r-old.prom" > "c/gw-$r-old.txt"
  echo "$r: scrape sidecar meta: $(docker run --rm -v "$PWD/c/q:/q:ro" "$INIT" cat "/q/last-$r-old.meta" 2>/dev/null)"
  docker rm gateway scrape >/dev/null
  gateway "$cfg" "$r" new
  echo "$r: replacement ready $(( $(date +%s) - t0 ))s after the stop"
  stats > "c/gw-$r-new.txt"
  docker logs gateway 2>&1 | grep -iE 'storage|queue|persist' | grep -v 'Exporting failed' | head -3 | cut -c1-200 || true
  sleep 6
  # A new relay container with its own file, as a new relay pod has in the cluster.
  docker rm -f relay >/dev/null
  docker run -d --name relay --network lab -e POD_NAME="relay-$r-2" -v "$PWD/c/conf:/conf:ro" -v "$PWD/c/out:/out" "$GATEWAY" --config=/conf/relay.yaml >/dev/null
  for i in $(seq 1 40); do [ "$(docker inspect -f '{{.State.Running}}' load 2>/dev/null)" = true ] || break; sleep 1; done
  sleep 15   # the drain
  stats > "c/gw-$r-end.txt"
  docker logs load > "c/load-$r.txt" 2>&1
  docker stop -t 5 relay >/dev/null   # flushes its file
  docker run --rm -v "$PWD/c/out:/relay:ro" -v "$PWD/c/stats:/stats:ro" "$PY" python /stats/relaycount.py "$r" > "c/relay-$r.txt"
  local gen; gen=$(grep 'traces generated' "c/load-$r.txt" | grep -oE '"traces": ?[0-9]+|traces=[0-9]+' | grep -oE '[0-9]+$' | awk '{t += 2 * $1} END {print t + 0}')
  local qb qn an sn ap ao so ae se restored
  qb=$(val "c/gw-$r-pre.txt" queue_size); ap=$(val "c/gw-$r-pre.txt" accepted)
  ao=$(val "c/gw-$r-old.txt" accepted); so=$(val "c/gw-$r-old.txt" sent)
  qn=$(val "c/gw-$r-new.txt" queue_size); an=$(val "c/gw-$r-new.txt" accepted); sn=$(val "c/gw-$r-new.txt" sent)
  ae=$(val "c/gw-$r-end.txt" accepted); se=$(val "c/gw-$r-end.txt" sent)
  restored=$(awk -v q="$qn" -v a="$an" -v s="$sn" 'BEGIN { printf "%.0f", q - a + s }')
  echo "CHECK $r: generated $gen; old pod before the stop: accepted $ap, queue $qb; old pod's final read: accepted $ao, sent $so; replacement first read: queue $qn, accepted $an, sent $sn (brought back $restored); replacement at the end: accepted $ae, sent $se; relay: $(cat "c/relay-$r.txt") (printed, not asserted)"
  echo "$qb $restored $gen ${ap:-0} ${ao:-0}" > "c/result-$r.txt"
  docker rm -f load gateway scrape relay >/dev/null 2>&1 || true
}

