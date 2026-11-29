# Sourced by lib.sh: the gateway restart, run in the background in the middle of the outage.
restart_gateway() {   # run label, load start. Runs in the background: delete the pod, time the replacement, read its queue.
  local old t_del t_gone t_ready
  old=$(kubectl -n demo get pod gateway-0 -o jsonpath='{.metadata.uid}')
  kubectl -n demo exec stats -- python /stats/gwstats.py > "gw-$1-pre.txt" 2>/dev/null
  sleep 1   # the sidecar reads every 0.25 s, so its last read comes after the read above
  t_del=$(date +%s)
  kubectl -n demo delete pod gateway-0 --wait=false >/dev/null 2>&1
  for i in $(seq 1 80); do
    [ "$(kubectl -n demo get pod gateway-0 -o jsonpath='{.metadata.uid}' 2>/dev/null)" != "$old" ] && break; sleep 0.5
  done
  t_gone=$(date +%s); echo "$t_gone" > "gone-$1.txt"
  kubectl -n demo wait pod/gateway-0 --for=condition=Ready --timeout=90s >/dev/null 2>&1
  t_ready=$(date +%s)
  kubectl -n demo exec stats -- python /stats/gwstats.py > "gw-$1-new.txt" 2>/dev/null
  # The old pod's final count: the scrape sidecar's last read, taken until its gateway stopped answering.
  kubectl -n demo exec gateway-0 -c scrape -- python /stats/gwstats.py file "/q/last-$1-$old.prom" > "gw-$1-old.txt" 2>/dev/null
  kubectl -n demo exec gateway-0 -c scrape -- cat "/q/last-$1-$old.meta" > "last-$1.meta" 2>/dev/null
  local new; new=$(kubectl -n demo get pod gateway-0 -o jsonpath='{.metadata.uid}' 2>/dev/null)
  echo "$1 $t_del $t_gone $t_ready $(kubectl -n demo get pod gateway-0 -o jsonpath='{.status.containerStatuses[0].restartCount}' 2>/dev/null) $( [ -n "$new" ] && [ "$new" != "$old" ] && echo 1 || echo 0)" > "restart-$1.txt"
}
