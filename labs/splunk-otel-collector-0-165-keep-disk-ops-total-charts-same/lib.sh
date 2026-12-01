# Shared by reproduce.sh and fix.sh. Sourced, never run alone.
# One change between the two configs: the Splunk OTel Collector chart version, 0.164.0 (Splunk OTel Collector 0.164.0)
# then 0.165.0 (Splunk OTel Collector 0.165.1), with the same values.yaml, which pins host_metrics to 10 s in both.
# A run, the same for both versions: on node A, read /proc/diskstats, 20 s idle, 40 s of 4 KiB O_DIRECT writes, 30 s
# idle, read /proc/diskstats again (k8s/10-io.yaml). Then Splunk is read for node A over exactly that window:
#   disk_ops.total                      the metric 0.165 stops sending (points and their sum)
#   system.disk.operations              the release note's replacement: rollup='delta', .sum(by=['host.name'])
#   system.disk.operations, one device  the same query kept to the disk the writes went to
# and set beside the node's own counters for the same window. Runs: v164-1..3 (reproduce.sh), v165-1..3 (fix.sh).
export LC_ALL=C
. ./clock.sh   # start_clock, cap, fail, emit, why, interval_of, seconds_of: generic helpers
DD_S=40; IDLE_BEFORE=20; IDLE_AFTER=30

# ---------- the agent ----------
set_chart() {   # chart version, seconds allowed. Installs or upgrades the one release; values.yaml is the same every time.
  local args=(--version "$1" --namespace splunk --create-namespace
    --set splunkObservability.realm="$SPLUNK_REALM" --set splunkObservability.accessToken="$SPLUNK_ACCESS_TOKEN"
    --set clusterName="$LAB_NAME" --set cloudProvider=aws --set distribution=eks -f values.yaml)
  helm upgrade --install splunk-otel-collector splunk-otel-collector-chart/splunk-otel-collector "${args[@]}" >/dev/null || fail "helm could not apply chart $1"
  kubectl -n splunk rollout status daemonset/splunk-otel-collector-agent --timeout="$(cap "$2" 300)s" >/dev/null || { why_agent; fail "the agent did not roll out with chart $1"; }
  ROLLED=$(date +%s)
  IMAGE=$(kubectl -n splunk get daemonset splunk-otel-collector-agent -o jsonpath='{.spec.template.spec.containers[0].image}')
  MINOR=$(sed -n 's/.*:v\{0,1\}0\.\([0-9][0-9]*\)\..*/\1/p' <<<"$IMAGE")
  # The chart's rendered ConfigMap, saved whole; host_metrics read from it.
  kubectl -n splunk get configmap splunk-otel-collector-otel-agent -o jsonpath='{.data.relay}' > "config-agent-$1.yaml" || fail "could not read the agent's ConfigMap"
  HOST_INTERVAL=$(seconds_of "$(interval_of "config-agent-$1.yaml" host_metrics)")
  echo "chart $(helm -n splunk list -o json | jq -r '.[0].chart'): agent image $IMAGE ready on $(kubectl -n splunk get daemonset splunk-otel-collector-agent -o jsonpath='{.status.numberReady}') nodes"
  echo "  config-agent-$1.yaml: host_metrics collection_interval ${HOST_INTERVAL}s; scrapers: $(awk '/^  host_metrics:/ {f = 1; next} f && /^  [a-z]/ {f = 0} f && /^      [a-z]+:/ {printf "%s ", $1}' "config-agent-$1.yaml")"
  echo "  config-agent-$1.yaml signalfx exporter: $(awk '/^  signalfx:/ {f = 1; next} f && /^  [a-z]/ {f = 0} f && /^    [a-z_]+:/ {printf "%s ", $1}' "config-agent-$1.yaml")"
  [ "$HOST_INTERVAL" = 10 ] || fail "host_metrics runs every ${HOST_INTERVAL:-?}s with chart $1, not the pinned 10s"
  [ -n "$MINOR" ] || fail "could not read the agent's version from $IMAGE"
}

# ---------- Splunk reads, all for node A in one cluster ----------
nodef() { echo "filter('k8s.cluster.name', '$LAB_NAME') and filter('k8s.node.name', '$NODE_A')"; }
sf_read() {   # program, start s, stop s: one value per 10 s point, retried while empty (an empty answer can mean no data)
  local out try
  for try in 1 2 3; do out=$(signalflow "$1" "$(( $2 * 1000 ))" "$(( $3 * 1000 ))"); [ -n "$out" ] && break; sleep 4; done
  echo "$out"
}
total() { awk 'NF >= 2 {s += $2; n++} END {printf "%.0f %d", s, n}'; }     # the sum of the points, and how many points
most() { awk 'BEGIN {m = 0} NF >= 2 && $2 > m {m = $2} END {printf "%.0f", m}'; }

wait_points() {   # metric, newer than (epoch s), seconds allowed: wait until Splunk holds a point for node A after that time
  local t0 got; t0=$(date +%s)
  while [ $(( $(date +%s) - t0 )) -lt "$3" ]; do
    got=$(signalflow "data('$1', filter=$(nodef), rollup='count').sum().publish()" "$(( $2 * 1000 ))" "$(( $(date +%s) * 1000 ))" | wc -l)
    [ "${got:-0}" -ge 2 ] && { echo "  $1 for node A in Splunk after $(( $(date +%s) - t0 ))s ($got points since the agent started)"; return 0; }
    sleep 10
  done
  echo "  $1 for node A: no points in Splunk within $3s"; return 1
}

# ---------- one run ----------
io_run() {   # run label
  kubectl -n demo exec io -- sh /io/io.sh "$DD_S" "$IDLE_BEFORE" "$IDLE_AFTER" > "io-$1.txt" 2>&1 || { cat "io-$1.txt" | tail -3; fail "io.sh failed in $1"; }
  grep -q '^IO t0=' "io-$1.txt" || { tail -3 "io-$1.txt"; fail "io.sh printed no IO line in $1"; }
  echo "$IMAGE $MINOR $HOST_INTERVAL" > "agent-$1.txt"
  echo "$1 (agent 0.$MINOR): window $(io_field "$1" t0) to $(io_field "$1" t1), dd $(io_field "$1" mode) from $(io_field "$1" dd_start) to $(io_field "$1" dd_end), $(io_field "$1" dd_writes) writes"
}
io_field() { sed -n "s/^IO\(.* \)$2=\([^ ]*\).*/\2/p" "io-$1.txt" | head -1; }   # run label, field

measure_run() {   # run label: Splunk for the run's window next to the node's counters. Kept for the gates in result-<run>.txt.
  local run=$1 t0 t1 disk minor interval old new one old_sum old_n new_sum new_n one_sum old_mts new_mts all whole ndisk idle after writes p_node p_disk p_old m
  t0=$(io_field "$run" t0); t1=$(io_field "$run" t1); t0=${t0%.*}; t1=${t1%.*}
  disk=$(io_field "$run" disk); all=$(io_field "$run" node_all); whole=$(io_field "$run" node_whole)
  ndisk=$(io_field "$run" node_disk); idle=$(io_field "$run" idle_all); after=$(io_field "$run" idle_after_all); writes=$(io_field "$run" dd_writes)
  read -r _ minor interval < "agent-$run.txt"
  old=$(sf_read "data('disk_ops.total', filter=$(nodef), rollup='sum').sum().publish()" "$t0" "$t1")
  new=$(sf_read "data('system.disk.operations', filter=$(nodef), rollup='delta').sum(by=['host.name']).publish()" "$t0" "$t1")
  one=$(sf_read "data('system.disk.operations', filter=$(nodef) and filter('device', '$disk'), rollup='delta').sum(by=['host.name']).publish()" "$t0" "$t1")
  old_mts=$(sf_read "data('disk_ops.total', filter=$(nodef), rollup='count').count().publish()" "$t0" "$t1" | most)
  new_mts=$(sf_read "data('system.disk.operations', filter=$(nodef), rollup='count').count().publish()" "$t0" "$t1" | most)
  read -r old_sum old_n <<<"$(total <<<"$old")"; read -r new_sum new_n <<<"$(total <<<"$new")"; read -r one_sum _ <<<"$(total <<<"$one")"
  echo "== $run in Splunk, node A, $t0 to $t1 ($(( t1 - t0 ))s), agent 0.$minor, host_metrics ${interval}s"
  echo "  node A /proc/diskstats reads+writes: $all on every device line, $whole on non-partition devices, $ndisk on $disk alone; background: $idle in the 20 s before dd, $after in the 30 s after; dd wrote $writes blocks ($(io_field "$run" mode))"
  echo "  disk_ops.total: $old_n points over $old_mts series, sum $old_sum"
  echo "  system.disk.operations delta .sum(by=['host.name']): $new_n points over $new_mts series (device x direction), sum $new_sum; device $disk only: $one_sum"
  pct() { [ "${2:-0}" -gt 0 ] && [ "$3" -gt 0 ] && awk -v s="$1" -v n="$2" 'BEGIN {printf "%.1f", 100 * (s - n) / n}'; }   # (a - b) / b, or nothing
  p_node=$(pct "$new_sum" "$all" "$new_n"); p_disk=$(pct "$one_sum" "$ndisk" "$new_n"); p_old=$(pct "$old_sum" "$new_sum" "$old_n")
  echo "  compared, percent: query vs node every line ${p_node:-none}; one-disk query vs node $disk ${p_disk:-none}; disk_ops.total vs query ${p_old:-none}"
  for m in "agent_version_minor=$minor" "host_metrics_interval_s=$interval" "dd_writes=$writes" "node_disk_ops_all_lines=$all" \
           "node_disk_ops_whole_disks=$whole" "node_disk_ops_one_disk=$ndisk" "splunk_disk_ops_total_points=$old_n" "splunk_system_disk_operations_sum=$new_sum" \
           "splunk_system_disk_operations_series=$new_mts" "splunk_one_disk_query_sum=$one_sum"; do echo "HERO_MEASURE: ${m%%=*}[$run]=${m#*=}"; done
  [ "$old_n" -gt 0 ] && echo "HERO_MEASURE: splunk_disk_ops_total_sum[$run]=$old_sum"
  [ -n "$p_node" ] && echo "HERO_MEASURE: replacement_vs_node_pct[$run]=$p_node"
  [ -n "$p_disk" ] && echo "HERO_MEASURE: one_disk_vs_node_disk_pct[$run]=$p_disk"
  [ -n "$p_old" ] && echo "HERO_MEASURE: old_vs_replacement_pct[$run]=$p_old"
  echo "$minor $interval ${writes:-0} ${all:-0} $old_n $new_n ${new_sum:-0}" > "result-$run.txt"
}

io_pod() {   # seconds allowed: the io pod on node A, created once
  kubectl -n demo get pod io >/dev/null 2>&1 || { sed -e "s/NODE_A/$NODE_A/" k8s/10-io.yaml | kubectl apply -f - >/dev/null || fail "could not create the io pod"; }
  kubectl -n demo wait pod/io --for=condition=Ready --timeout="$(cap "$1" 300)s" >/dev/null || { why; fail "the io pod is not ready"; }
  echo "io pod on $(kubectl -n demo get pod io -o jsonpath='{.spec.nodeName}'); devices in /proc/diskstats: $(kubectl -n demo exec io -- awk '{printf "%s ", $3}' /proc/diskstats | cut -c1-200)"
}
