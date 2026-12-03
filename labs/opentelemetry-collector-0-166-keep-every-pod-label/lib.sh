# Shared by reproduce.sh and fix.sh. Sourced, never run alone. A run = the contrib Collector restarted with one image and
# one exporter config, both orders pods restarted with counters at 0, 20 s at 10 orders a second, then /metrics read.
# Runs: v165-legacy-1/2 (0.165.0, resource_to_telemetry_conversion), v166-legacy-1/2 (0.166.0, the same config),
# v166-constant-1/2 (0.166.0, resource_constant_labels included ["*"]). The pods, their resource and the load never change.
export LC_ALL=C

# A run's label: the lab's name, this execution's start time (lab-start.txt, written by reproduce.sh) and the run, so no
# older series is counted, even when a lab name is used twice (a re-run rehearsal keeps its name; the first one showed it).
tag() { echo "$LAB_NAME-$(cat lab-start.txt 2>/dev/null)-$1"; }
version_of() { case "$1" in v165-*) echo 0.165.0 ;; *) echo 0.166.0 ;; esac; }
config_of() { case "$1" in *-constant-*) echo constant ;; *) echo legacy ;; esac; }

# The Splunk OTel Collector agent with values.yaml, once. Its rendered ConfigMap is saved and checked: one scrape job for
# the Collector's port 8889, with a field selector for the agent's own node, in a pipeline to Splunk.
set_agent() {   # seconds allowed
  local args=(--version 0.163.1 --namespace splunk --create-namespace
    --set splunkObservability.realm="$SPLUNK_REALM" --set splunkObservability.accessToken="$SPLUNK_ACCESS_TOKEN"
    --set clusterName="$LAB_NAME" --set cloudProvider=aws --set distribution=eks -f values.yaml)
  helm upgrade --install splunk-otel-collector splunk-otel-collector-chart/splunk-otel-collector "${args[@]}" >/dev/null || fail "helm could not apply values.yaml"
  kubectl -n splunk rollout status daemonset/splunk-otel-collector-agent --timeout="$(cap "$1" 300)s" >/dev/null || { why_agent; fail "the agent did not roll out"; }
  kubectl -n splunk get configmap splunk-otel-collector-otel-agent -o jsonpath='{.data.relay}' > config-agent.yaml || fail "could not read the agent's ConfigMap"
  grep -A40 'prometheus/otelcol:' config-agent.yaml | grep -q 'honor_labels: true' || fail "config-agent.yaml doesn't honor the exporter's job and instance"
  grep -A40 'prometheus/otelcol:' config-agent.yaml | grep -q 'spec.nodeName=' || fail "config-agent.yaml has no node-scoped job for the Collector"
  grep -A40 'prometheus/otelcol:' config-agent.yaml | grep -q 8889 || fail "config-agent.yaml doesn't keep port 8889"
  grep -A40 'prometheus/otelcol:' config-agent.yaml | grep -q 'target_label: lab_run' || fail "config-agent.yaml doesn't set lab_run"
  grep -A12 'metrics/otelcol:' config-agent.yaml | grep -q signalfx || fail "config-agent.yaml has no metrics/otelcol pipeline to Splunk"
  echo "agent: chart $(helm -n splunk list -o json | jq -r '.[0].chart'), ready on $(kubectl -n splunk get daemonset splunk-otel-collector-agent -o jsonpath='{.status.numberReady}') nodes, job otelcol-prometheus-exporter (node-scoped, port 8889, 10s, honor_labels, lab_run from the pod annotation) to signalfx"
}

# Restarts the Collector with the run's image and config, and waits until it is Ready, or until its container has exited
# twice (it is not going to start), at most 60 s. Prints the image, the exporter block it was given and its state.
start_collector() {   # run label
  local v c t0 ready rc
  v=$(version_of "$1"); c=$(config_of "$1")
  kubectl -n demo scale deploy/otelcol --replicas=0 >/dev/null 2>&1
  kubectl -n demo wait --for=delete pod -l app=otelcol --timeout="$(cap 60 300)s" >/dev/null 2>&1 || true
  sed -e "s/NODE_B/$NODE_B/" -e "s/VERSION/$v/" -e "s/CONFIG/$c/" -e "s/\"RUN\"/\"$(tag "$1")\"/" k8s/15-collector.yaml |
    kubectl apply -f - >/dev/null 2>&1 || fail "could not apply the Collector for $1"
  kubectl -n demo scale deploy/otelcol --replicas=1 >/dev/null
  t0=$(date +%s)
  while [ $(( $(date +%s) - t0 )) -lt "$(cap 60 300)" ]; do
    ready=$(kubectl -n demo get deploy otelcol -o jsonpath='{.status.readyReplicas}' 2>/dev/null)
    [ "${ready:-0}" = 1 ] && break
    rc=$(kubectl -n demo get pods -l app=otelcol -o jsonpath='{.items[0].status.containerStatuses[0].restartCount}' 2>/dev/null)
    [ "${rc:-0}" -ge 2 ] && break
    sleep 3
  done
  echo "$1 Collector: image $(kubectl -n demo get pods -l app=otelcol -o jsonpath='{.items[0].spec.containers[0].image}'), args $(kubectl -n demo get pods -l app=otelcol -o jsonpath='{.items[0].spec.containers[0].args[0]}'), Ready ${ready:-0} after $(( $(date +%s) - t0 ))s, restarts ${rc:-0}"
  kubectl -n demo get configmap otelcol-conf -o jsonpath="{.data.$c\.yaml}" | grep -A3 '^  prometheus:' | sed 's/^ *//' | tr '\n' ' ' | sed "s/^/  $c.yaml exporter: /"; echo
}

collector_state() {   # run label. Sets col_ready, col_restarts, col_minor, col_gate; prints the Collector's own error line if it has one
  col_ready=$(kubectl -n demo get deploy otelcol -o jsonpath='{.status.readyReplicas}' 2>/dev/null); col_ready=${col_ready:-0}
  col_restarts=$(kubectl -n demo get pods -l app=otelcol -o jsonpath='{.items[0].status.containerStatuses[0].restartCount}' 2>/dev/null)
  col_minor=$(kubectl -n demo get pods -l app=otelcol -o jsonpath='{.items[0].spec.containers[0].image}' | sed -n 's/.*:0\.\([0-9]*\)\..*/\1/p')
  local digest; digest=$(kubectl -n demo get pods -l app=otelcol -o jsonpath='{.items[0].status.containerStatuses[0].imageID}' | sed 's/.*@//' | cut -c1-19)
  echo "$1 Collector at the end of the run: Ready $col_ready, restarts ${col_restarts:-0}, image 0.$col_minor (digest $digest)"
  local err=""
  if [ "$col_ready" != 1 ]; then
    err=$({ kubectl -n demo logs deploy/otelcol --previous 2>/dev/null; kubectl -n demo logs deploy/otelcol 2>/dev/null; } |
      grep -iE 'error|invalid|cannot' | tail -1 | cut -c1-420)
    [ -n "$err" ] && echo "  $1 Collector log: $err"
  fi
  col_gate=0; grep -q 'DisableResourceToTelemetryConversion' <<<"$err" && col_gate=1
}

# Reads the Collector's /metrics from inside the cluster (from orders-a, which has Python) and summarises every series:
# the POST request count series, which of them carry k8s_pod_name, the label names, the summed count, and target_info.
reader_py() { cat <<'PY'
import json, re, sys, urllib.request
url = sys.argv[1] if len(sys.argv) > 1 else "http://otelcol.demo.svc:8889/metrics"
out = {"reachable": 0}
try:
    text = urllib.request.urlopen(url, timeout=5).read().decode()
    out["reachable"] = 1
except Exception as e:
    out["error"] = (type(e).__name__ + ": " + str(e))[:160]
    print(json.dumps(out)); sys.exit(0)
LBL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)="((?:[^"\\]|\\.)*)"')
series = []
for line in text.splitlines():
    m = re.match(r'([^{\s#]+)(\{(.*)\})?\s+(\S+)', line)
    if m:
        series.append((m[1], dict(LBL.findall(m[3] or "")), float(m[4])))
post = [s for s in series if re.match(r"^http_server_request_duration.*_count$", s[0]) and s[1].get("http_request_method") == "POST"]
out.update(
    names=sorted({s[0] for s in series if s[0].startswith("http_server_request_duration")}),
    all_series=len(series),
    post_series=len(post),
    pod_label_series=sum(1 for s in post if "k8s_pod_name" in s[1]),
    all_pod_label_series=sum(1 for s in series if "k8s_pod_name" in s[1]),
    label_names=sorted({k for s in post for k in s[1]}),
    post_count=int(sum(s[2] for s in post if s[1].get("http_response_status_code") == "200")),
    target_info_series=sum(1 for s in series if s[0] == "target_info"),
    pods=sorted({s[1].get("k8s_pod_name", "-") for s in post}),
)
print(json.dumps(out))
PY
}

start_run() {   # run label, seconds allowed
  kubectl -n demo scale deploy/orders-a deploy/orders-b --replicas=0 >/dev/null 2>&1
  kubectl -n demo wait --for=delete pod -l app=orders --timeout="$(cap 60 300)s" >/dev/null 2>&1 || true
  start_collector "$1"
  kubectl -n demo set env deployment/orders-a deployment/orders-b "LAB_RUN=$(tag "$1")" >/dev/null || fail "could not set the run on the orders pods"
  kubectl -n demo scale deploy/orders-a deploy/orders-b --replicas=1 >/dev/null || fail "could not start the orders pods"
  kubectl -n demo rollout status deploy/orders-a --timeout="$(cap "$2" 300)s" >/dev/null || { why; fail "orders-a did not roll out"; }
  kubectl -n demo rollout status deploy/orders-b --timeout="$(cap "$2" 300)s" >/dev/null || { why; fail "orders-b did not roll out"; }
  date +%s > "start-$1.txt"
  sleep 5
}

load_run() {   # run label, seconds allowed
  kubectl -n demo delete pod load --ignore-not-found --wait=true >/dev/null 2>&1
  sed -e "s/NODE_A/$NODE_A/" -e "s/value: \"RUN\"/value: \"$1\"/" -e "s/value: \"FIRST\"/value: \"$(first_order "$1")\"/" k8s/20-load.yaml |
    kubectl apply -f - >/dev/null || fail "could not start the load"
  kubectl -n demo wait pod/load --for=jsonpath='{.status.phase}'=Succeeded --timeout="$2s" >/dev/null || { kubectl -n demo logs load --tail=10; why; fail "the load did not finish"; }
  kubectl -n demo logs load > "load-$1.txt"
  sleep 22   # two more OTLP exports (10 s) and two more agent scrapes (10 s) after the last order
}

pod_count() {   # pod: the run and the orders the pod counted itself
  kubectl -n demo exec "$1" -- /lab/venv/bin/python -c 'import json, urllib.request
d = json.load(urllib.request.urlopen("http://localhost:8080/scrapes", timeout=5))
print(d["run"], d["pod"], d["orders"])' 2>/dev/null
}

measures() {   # run label: the load, each pod's own count, the Collector's state and every series at its /metrics
  local sent ok p r pod orders n=0 pod_orders=0 j a d
  : > "pods-$1.txt"
  sent=$(sed -n 's/^LOAD end=.* sent=\([0-9]*\).*/\1/p' "load-$1.txt"); ok=$(sed -n 's/^LOAD end=.* ok=\([0-9]*\).*/\1/p' "load-$1.txt")
  for p in $(kubectl -n demo get pods -l app=orders --field-selector=status.phase=Running -o name); do
    read -r r pod orders <<<"$(pod_count "$p")"
    [ "$r" = "$(tag "$1")" ] || continue
    n=$(( n + 1 )); pod_orders=$(( pod_orders + orders )); echo -n "$pod $orders; " >> "pods-$1.txt"
  done
  [ "$n" = 2 ] || fail "found $n orders pods of $1, expected 2"
  echo "$pod_orders" > "truth-$1.txt"
  echo "$1: orders sent ${sent:-0}, ok ${ok:-0}; the pods counted $pod_orders ($(cat "pods-$1.txt"))"
  echo "HERO_MEASURE: orders_ok[$1]=${ok:-0}"
  [ "${ok:-0}" -gt 0 ] || fail "no order succeeded in $1"
  collector_state "$1"
  echo "HERO_MEASURE: collector_minor[$1]=$col_minor"
  echo "HERO_MEASURE: collector_ready[$1]=$col_ready"
  echo "$col_ready" > "ready-$1.txt"
  echo "HERO_MEASURE: collector_restarts[$1]=${col_restarts:-0}"
  echo "HERO_MEASURE: collector_error_names_gate[$1]=$col_gate"
  j=$(kubectl -n demo exec -i deploy/orders-a -- /lab/venv/bin/python - < <(reader_py) 2>/dev/null)
  jq -e .reachable >/dev/null 2>&1 <<<"$j" || fail "could not run the /metrics reader in orders-a"
  echo "$j" > "metrics-$1.json"
  a=$(jq -r .reachable <<<"$j")
  echo "HERO_MEASURE: metrics_reachable[$1]=$a"
  if [ "$a" = 1 ]; then
    jq -r '"\(.post_series) POST count series, \(.pod_label_series) with k8s_pod_name (pods: \(.pods | join(","))), POST 200 count \(.post_count); every metric: \(.all_series) series, \(.all_pod_label_series) with k8s_pod_name; target_info series \(.target_info_series); names \(.names | join(","))"' <<<"$j" | sed "s/^/$1 \/metrics: /"
    jq -r '.label_names | join(",")' <<<"$j" > "labels-$1.txt"
    jq -r '[.names[] | select(endswith("_count"))] | join(",")' <<<"$j" > "names-$1.txt"
    [ "$1" = v165-legacy-1 ] && echo "$1 /metrics label names on the POST count series ($(jq -r '.label_names | length' <<<"$j")): $(cat "labels-$1.txt")"
    for k in pod_label_series post_count; do echo "HERO_MEASURE: metrics_$k[$1]=$(jq -r ".$k" <<<"$j")"; done
    if [ -s labels-v165-legacy-1.txt ]; then
      d=$(diff <(tr ',' '\n' < labels-v165-legacy-1.txt) <(tr ',' '\n' < "labels-$1.txt") | grep -c '^[<>]')
      echo "$1 label names that differ from v165-legacy-1: $d $(diff <(tr ',' '\n' < labels-v165-legacy-1.txt) <(tr ',' '\n' < "labels-$1.txt") | grep '^[<>]' | tr '\n' ' ')"
    fi
    # The promise "the same pod labels and counts as on 0.165.0", checked only where it is claimed: the 0.165.0 runs (the
    # reference) and the resource_constant_labels runs. What 0.166.0 does with the old config is measured above, unjudged.
    case "$1" in
      v165-*|*-constant-*)
        echo "HERO_MEASURE: kept_pod_label_series[$1]=$(jq -r .pod_label_series <<<"$j")"
        echo "HERO_MEASURE: kept_label_names_differing[$1]=${d:-0}"
        echo "$1 /metrics count minus pods: $(jq -r .post_count <<<"$j") - $pod_orders = $(( $(jq -r .post_count <<<"$j") - pod_orders ))"
        echo "HERO_MEASURE: kept_count_minus_pods[$1]=$(( $(jq -r .post_count <<<"$j") - pod_orders ))" ;;
    esac
  else
    echo "$1 /metrics: not reachable ($(jq -r '.error // "?"' <<<"$j"))"
  fi
}

# Splunk's view of one run, found by lab_run (set by the agent's scrape job, not by the exporter): the request count
# series the agent scraped from the Collector, how many carry a k8s_pod_name dimension, the dimension names, the newest
# POST 200 value of each series summed (counters start at 0), and the agent's own `up` for the target.
splunk_run() {   # run label. Sets sp_series, sp_pod, sp_count, sp_names, sp_up_series, sp_up
  local s t f got
  s=$(cat "start-$1.txt"); t=$(date +%s)
  sp_up_series=$(series "sf_metric:up AND lab_run:\"$(tag "$1")\"" | jq -r '.results // [] | length' 2>/dev/null)
  sp_up=$(sf_max "data('up', filter=filter('lab_run', '$(tag "$1")'), rollup='latest').max().publish()" "$s" "$t")
  got=$(series "sf_metric:http_server_request_duration* AND lab_run:\"$(tag "$1")\"")
  if ! jq -e '.results' >/dev/null 2>&1 <<<"$got"; then sp_series=error; return; fi
  got=$(jq -c '{results: [.results[] | select(.metric | endswith("_count"))]}' <<<"$got")
  echo "$got" > "series-$1.json"
  sp_names=$(jq -r '[.results[].metric] | unique | join(",")' <<<"$got")
  sp_series=$(jq -r '.results | length' <<<"$got")
  # The pod label as a dimension: k8s_pod_name as the exporter writes it (a translation rule could rename it, so the other
  # usual spellings count too, and the dimension names are printed).
  sp_pod=$(jq -r '[.results[] | select(.dimensions | (.k8s_pod_name // .kubernetes_pod_name // .["k8s.pod.name"]) != null)] | length' <<<"$got")
  # Pods with a labelled series: distinct k8s_pod_name values. A pod with more than one series is printed with the
  # dimensions whose values differ between its series, so any extra series is explained, not hidden.
  sp_pods=$(jq -r '[.results[].dimensions.k8s_pod_name // empty] | unique | length' <<<"$got")
  sp_split=$(jq -r '[.results[].dimensions] | group_by(.k8s_pod_name) | map(select(length > 1) | . as $g | ((map(keys) | add | unique) | map(select(. as $k | ($g | map(.[$k]) | unique | length) > 1))) as $d
           | "\(.[0].k8s_pod_name // "-"): \(length) series, differing in " + ($d | map(. as $k | $k + "=" + ([$g[] | .[$k] // "-" | tostring] | join("|"))) | join(" ")) ) | join("; ")' <<<"$got" 2>/dev/null)
  jq -r '[.results[].dimensions | keys[]] | unique | join(",")' <<<"$got" > "dims-$1.txt"
  f="filter('lab_run', '$(tag "$1")') and filter('http_request_method', 'POST') and filter('http_response_status_code', '200')"
  local name; name=$(jq -r '[.results[].metric] | unique | .[0] // "http_server_request_duration_seconds_count"' <<<"$got")
  sp_window="$(( s - 20 ))-$t"
  sp_count=$(sf_max "data('$name', filter=$f, rollup='latest', extrapolation='last_value', maxExtrapolations=6).sum().publish()" "$(( s - 20 ))" "$t")
}

splunk_run_patiently() {   # run label, seconds allowed. Splunk takes a minute or so to hold the newest points.
  local t0 want e w; t0=$(date +%s); want=$(cat "truth-$1.txt")
  e=$(sed -n 's/^LOAD end=\([0-9]*\).*/\1/p' "load-$1.txt"); w=$(( ${e:-0} + 50 - t0 ))
  [ "$w" -gt 0 ] && [ "$w" -lt "$2" ] && sleep "$w"
  for try in 1 2 3 4 5 6; do
    splunk_run "$1"
    [ "$sp_series" != error ] && [ "${sp_count:-0}" -ge "$want" ] && break
    [ "$(jq -r .reachable "metrics-$1.json")" = 1 ] || break     # the Collector never served this run: nothing will arrive
    [ $(( $(date +%s) - t0 + 25 )) -lt "$2" ] || break
    sleep 20
  done
  if [ "$sp_series" = error ]; then echo "$1 in Splunk: the series API gave no answer"; return; fi
  echo "$1 in Splunk by lab_run: up ${sp_up_series:-0} series, max $sp_up; ${sp_names:-no request count metric}: $sp_series series, $sp_pod with k8s_pod_name; POST 200 $sp_count (max 10 s point, epoch $sp_window); pods counted $want"
  echo "  $1 pods with a labelled series: ${sp_pods:-0}"
  [ -n "$sp_split" ] && echo "  $1 $sp_split" | cut -c1-400
  [ "$1" = v165-legacy-1 ] && echo "  $1 dimensions: $(cut -c1-600 "dims-$1.txt")"
}

# The largest point SignalFlow returns between start and stop (10 s resolution), each point summed across series.
sf_max() {   # program, start s, stop s
  local out n
  for try in 1 2 3; do
    out=$(signalflow "$1" "$(( $2 * 1000 ))" "$(( $3 * 1000 ))")
    [ -n "$out" ] && break
    sleep 5
  done
  n=$(awk 'BEGIN {m = 0} $2 > m {m = $2} END {printf "%.0f", m}' <<<"$out")
  echo "${n:-0}"
}

# Generic helpers: the clock, pods, and each run's first order number.
start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }

why() { kubectl -n demo get pods -o wide | tail -6; kubectl -n demo get events --sort-by=.lastTimestamp | tail -6 | cut -c1-180; }
why_agent() { kubectl -n splunk get pods -o wide | tail -6; kubectl -n splunk logs daemonset/splunk-otel-collector-agent --tail=15 2>&1 | cut -c1-220; }

first_order() { case "$1" in v165-legacy-1) echo 1 ;; v165-legacy-2) echo 10001 ;; v166-legacy-1) echo 20001 ;; v166-legacy-2) echo 30001 ;; v166-constant-1) echo 40001 ;; v166-constant-2) echo 50001 ;; esac; }
