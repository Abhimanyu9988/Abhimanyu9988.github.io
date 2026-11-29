# Shared by reproduce.sh and fix.sh. Sourced, never run alone.
# A run = a fresh gateway with one config, the relay up, 50 s of load at 60 single-span requests a second, a 30 s outage
# (relay scaled to 0) from 10 s, and the gateway pod deleted at 25 s. The StatefulSet starts the replacement on the same
# node once the old pod is gone. The relay returns at 40 s, or 2 s after the old pod is gone if later. Watcher: every 2 s.
# Counters restart at 0 in a new pod, so the old pod's final counts (the scrape sidecar's last read, taken until the old
# gateway stopped answering) are added to the new pod's. The relay also writes every span it gets to a file, counted per run.
# After the load, the final counts wait until the queue reads 0 and sent hasn't moved for 3 reads in a row (6 s, longer than
# the 5 s retry cap), for 60 s at most. Runs: memory-1/2, disk-1/2. Nothing else differs.
# runs.txt holds each run's window ("<run> <load start> <drain end> <relay down> <relay up>"), and runs are at least 30 s
# apart, so Splunk is read per run with no overlap.
export LC_ALL=C
OUTAGE_AFTER=10 OUTAGE_S=30 DELETE_AT=25 DRAIN_MAX=60 GAP=30

start_run() {   # run label, seconds allowed
  local cfg=${1%-*} last
  last=$(awk 'END {print $3}' runs.txt 2>/dev/null)
  kubectl -n demo scale deploy/relay --replicas=1 >/dev/null || fail "could not start the relay"
  kubectl -n demo rollout status deploy/relay --timeout="$(cap "$2" 300)s" >/dev/null || { why relay; fail "the relay is not up"; }
  kubectl -n demo set env statefulset/gateway -c otel "CONFIG=$cfg.yaml" "LAB_RUN=$1" >/dev/null || fail "could not set the gateway config"
  kubectl -n demo set env statefulset/gateway -c scrape "LAB_RUN=$1" >/dev/null || fail "could not set the scrape sidecar's run"
  kubectl -n demo rollout status statefulset/gateway --timeout="$(cap "$2" 300)s" >/dev/null || { why gateway; fail "the gateway did not roll out"; }
  kubectl -n demo wait pod/gateway-0 --for=condition=Ready --timeout=60s >/dev/null || { why gateway; fail "the gateway is not ready"; }
  for i in $(seq 1 30); do kubectl -n demo logs gateway-0 -c otel 2>/dev/null | grep -q 'Everything is ready' && break; sleep 1; done
  echo "$1: gateway $(kubectl -n demo get pod gateway-0 -o jsonpath='{.spec.containers[0].image}') --config=/conf/$cfg.yaml, LAB_RUN=$(kubectl -n demo get pod gateway-0 -o jsonpath='{.spec.containers[0].env[1].value}')"
  # Previous drain and this load at least GAP s apart, so Splunk windows can't overlap.
  if [ -n "$last" ]; then local w=$(( last + GAP - $(date +%s) )); [ "$w" -gt 0 ] && sleep "$w"; fi
  return 0
}

outage_run() {   # run label
  kubectl -n demo wait pod/stats --for=condition=Ready --timeout=60s >/dev/null || fail "the stats pod is not ready"
  kubectl -n demo delete pod load --ignore-not-found --wait=true >/dev/null 2>&1; rm -f "gone-$1.txt"
  kubectl -n demo exec stats -- python /stats/gwstats.py > "gw-$1-start.txt" || fail "could not read the gateway's metrics"
  local t_load t_down t_up sent prev same q restarter
  sed -e "s/LOAD_NODE/$LOAD_NODE/" -e "s/LAB_ENV/$LAB_NAME/" -e "s/lab.run=\"RUN\"/lab.run=\"$1\"/" k8s/20-load.yaml |
    kubectl apply -f - >/dev/null || fail "could not start the load"
  kubectl -n demo wait pod/load --for=condition=Ready --timeout=60s >/dev/null || { why gateway; fail "the load did not start"; }
  t_load=$(date +%s)
  timeout 220 kubectl -n demo exec stats -- python /stats/gwstats.py watch 70 > "q-$1.txt" 2>/dev/null &
  local watcher=$!
  sleep "$OUTAGE_AFTER"
  kubectl -n demo scale deploy/relay --replicas=0 >/dev/null || fail "could not stop the relay"
  t_down=$(date +%s)
  kubectl -n demo wait pod -l app=relay --for=delete --timeout=12s >/dev/null 2>&1
  echo "$1: relay scaled to 0 at +$(( t_down - t_load ))s; relay endpoints now: [$(kubectl -n demo get endpoints relay -o jsonpath='{.subsets[*].addresses[*].ip}' 2>/dev/null || true)]"
  local w=$(( t_load + DELETE_AT - $(date +%s) )); [ "$w" -gt 0 ] && sleep "$w"
  restart_gateway "$1" "$t_load" &
  restarter=$!
  w=$(( OUTAGE_S - ($(date +%s) - t_down) )); [ "$w" -gt 0 ] && sleep "$w"
  # The relay returns only once the old pod is gone (plus 2 s), so the old pod can't send its queue on its way out.
  for i in $(seq 1 60); do [ -s "gone-$1.txt" ] && break; sleep 1; done
  [ -s "gone-$1.txt" ] && w=$(( $(cat "gone-$1.txt") + 2 - $(date +%s) )) && [ "$w" -gt 0 ] && sleep "$w"
  kubectl -n demo scale deploy/relay --replicas=1 >/dev/null || fail "could not restart the relay"
  t_up=$(date +%s)
  kubectl -n demo rollout status deploy/relay --timeout=60s >/dev/null || { why relay; fail "the relay did not come back"; }
  echo "$1: relay scaled to 1 at +$(( t_up - t_load ))s, ready at +$(( $(date +%s) - t_load ))s (outage $(( t_up - t_down ))s)"
  wait "$restarter"
  [ -s "restart-$1.txt" ] || { why gateway; fail "$1: the restart was not timed"; }
  local t_del t_gone t_ready rc replaced
  read -r _ t_del t_gone t_ready rc replaced < "restart-$1.txt"
  echo "$1: gateway pod deleted at +$(( t_del - t_load ))s, old pod gone at +$(( t_gone - t_load ))s, new pod Ready at +$(( t_ready - t_load ))s (container restarts: ${rc:-?}, a new pod: ${replaced:-0})"
  # Without a new pod the old pod's counts would be added twice, so the run stops here rather than report them.
  [ "${replaced:-0}" = 1 ] || { why gateway; fail "$1: the gateway pod was not replaced"; }
  kubectl -n demo logs gateway-0 -c otel 2>/dev/null | grep -iE 'error|persistent|storage|queue' | grep -v 'Exporting failed' | head -4 | cut -c1-220
  kubectl -n demo wait pod/load --for=jsonpath='{.status.phase}'=Succeeded --timeout=90s >/dev/null || { kubectl -n demo logs load --tail=10; fail "the load did not finish"; }
  kubectl -n demo logs load > "load-$1.txt" 2>/dev/null
  prev=-1 same=0
  for i in $(seq 1 $(( DRAIN_MAX / 2 ))); do
    kubectl -n demo exec stats -- python /stats/gwstats.py > "gw-$1-now.txt" 2>/dev/null
    q=$(sed -n 's/^GW queue_size=//p' "gw-$1-now.txt"); sent=$(sed -n 's/^GW sent=//p' "gw-$1-now.txt")
    if [ "${q:-1}" = 0 ] && [ "${sent:-x}" = "$prev" ]; then same=$(( same + 1 )); else same=0; fi
    prev=${sent:--1}
    [ "$same" -ge 2 ] && break
    sleep 2
  done
  # Drained: queue 0 and sent no longer moving. Whether everything accepted got through is the run's finding, counted apart.
  drain_complete=0
  [ "$same" -ge 2 ] && drain_complete=1
  echo "$1: drain $( [ "$drain_complete" = 1 ] && echo complete || echo "INCOMPLETE after ${DRAIN_MAX}s"): queue ${q:-?}, sent by the new pod ${sent:-?}"
  sleep 3   # the relay's file exporter flushes every second
  for i in 1 2 3; do   # two reads 2 s apart must agree, so the file is complete
    kubectl -n demo exec gateway-0 -c scrape -- python /stats/relaycount.py "$1" > "relay-$1.txt" 2>/dev/null
    sleep 2
    kubectl -n demo exec gateway-0 -c scrape -- python /stats/relaycount.py "$1" > "relay-$1-b.txt" 2>/dev/null
    [ "$(cat "relay-$1.txt")" = "$(cat "relay-$1-b.txt")" ] && break
  done
  [ "$(cat "relay-$1.txt")" = "$(cat "relay-$1-b.txt")" ] || fail "$1: the relay's count kept changing after the drain"
  kubectl -n demo exec stats -- python /stats/gwstats.py > "gw-$1-end.txt" || fail "could not read the gateway's metrics"
  kill "$watcher" 2>/dev/null; wait "$watcher" 2>/dev/null
  echo "$1 $t_load $(date +%s) $t_down $t_up" >> runs.txt
}

# Generic helpers.
start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }

why() {
  kubectl -n demo get pods -o wide | tail -8; kubectl -n demo get events --sort-by=.lastTimestamp | tail -8 | cut -c1-180
  if [ "$1" = gateway ]; then kubectl -n demo logs pod/gateway-0 -c otel --tail=20 2>/dev/null | cut -c1-200
  else kubectl -n demo logs deploy/"$1" --tail=20 2>/dev/null | cut -c1-200; fi
}

. ./restart.sh
