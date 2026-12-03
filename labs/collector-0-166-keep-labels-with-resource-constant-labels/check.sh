#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS is paid for. It runs the lab's real code (the files the
# manifests carry): two orders containers with the pinned packages and zero-code OpenTelemetry pushing OTLP to one contrib
# Collector, the real load, and the lab's own /metrics reader (reader_py in lib.sh). Three steps, as in the paid runs:
#   0.165.0 + legacy.yaml (resource_to_telemetry_conversion)   0.166.0 + legacy.yaml   0.166.0 + constant.yaml
# It proves, before AWS: each pod counts every order; on 0.165.0 both pods' request count series at /metrics carry
# k8s_pod_name and add up to the orders; 0.166.0 with the same config behaves differently (does not start, or drops the
# label), and the Collector's own message says why; 0.166.0 with resource_constant_labels gives both labelled series and
# the same count. The Splunk agent's scrape needs Kubernetes, so the rehearsal and the paid lab show that.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p c/app c/load c/conf c/venv

python3 - <<'PY'
import re
def block(path, key):
    text = open(path).read()
    m = re.search(rf"^  {re.escape(key)}: \|\n((?:    .*\n|\n)+)", text, re.M)
    return "\n".join(line[4:] for line in m[1].splitlines()) + "\n"
for k in ("requirements.txt", "orders.py"):
    open(f"c/app/{k}", "w").write(block("k8s/00-build.yaml", k))
open("c/load/load.py", "w").write(block("k8s/20-load.yaml", "load.py"))
for k in ("legacy.yaml", "constant.yaml"):
    open(f"c/conf/{k}", "w").write(block("k8s/15-collector.yaml", k))
lib = open("lib.sh").read()
open("c/app/read_metrics.py", "w").write(lib.split("reader_py() { cat <<'PY'\n")[1].split("\nPY\n")[0] + "\n")
PY
IMAGE=$(grep -m1 -oE 'python:[^ "]+' k8s/10-app.yaml)
docker network create lab >/dev/null

echo "== One virtualenv with the pinned packages, as the build Jobs make it"
docker run --rm -v "$PWD/c/app:/app:ro" -v "$PWD/c/venv:/lab/venv" "$IMAGE" sh -c '
  python -m venv /lab/venv && /lab/venv/bin/pip install -q --no-cache-dir -r /app/requirements.txt &&
  /lab/venv/bin/pip freeze | grep -iE "^(flask|waitress|opentelemetry-(distro|sdk|exporter-otlp-proto-http|instrumentation-flask))==" | tr "\n" " "'
echo
for v in 0.165.0 0.166.0; do
  docker pull -q "otel/opentelemetry-collector-contrib:$v" >/dev/null
  echo "image $v: $(docker run --rm "otel/opentelemetry-collector-contrib:$v" --version)"
done

step() {   # name, Collector version, config
  local name=$1 v=$2 cfg=$3 run="check-$1" p
  echo "== $name: Collector $v with $cfg.yaml ($(grep -A3 '^  prometheus:' "c/conf/$cfg.yaml" | sed 's/^ *//' | tr '\n' ' '))"
  docker run -d --name col --network lab -v "$PWD/c/conf:/conf:ro" "otel/opentelemetry-collector-contrib:$v" "--config=/conf/$cfg.yaml" >/dev/null
  sleep 6
  echo "$name Collector: running $(docker inspect -f '{{.State.Running}}' col), exit code $(docker inspect -f '{{.State.ExitCode}}' col), restarts 0 (no restart policy)" | tee "c/$name-state.txt"
  docker logs col 2>&1 | grep -iE 'error|invalid|cannot' | tail -1 | cut -c1-420 | sed "s/^/  $name Collector log: /" || true
  for p in orders-a orders-b; do
    docker run -d --name "$p" --network lab -v "$PWD/c/app:/lab/app:ro" -v "$PWD/c/venv:/lab/venv:ro" \
      -e POD_NAME="$p" -e LAB_RUN="$run" -e OTEL_SERVICE_NAME=orders -e OTEL_EXPORTER_OTLP_ENDPOINT=http://col:4318 \
      -e OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \
      -e "OTEL_RESOURCE_ATTRIBUTES=deployment.environment=check,deployment.environment.name=check,k8s.pod.name=$p,k8s.node.name=node-$p,k8s.namespace.name=demo,run=$run" \
      -e OTEL_TRACES_EXPORTER=none -e OTEL_METRICS_EXPORTER=otlp -e OTEL_METRIC_EXPORT_INTERVAL=10000 -e OTEL_LOGS_EXPORTER=none \
      -e OTEL_SEMCONV_STABILITY_OPT_IN=http -e OTEL_PYTHON_FLASK_EXCLUDED_URLS=metrics,scrapes,healthz -e PYTHONUNBUFFERED=1 \
      "$IMAGE" /lab/venv/bin/opentelemetry-instrument /lab/venv/bin/python /lab/app/orders.py >/dev/null
  done
  for p in orders-a orders-b; do
    for i in $(seq 1 60); do docker exec "$p" /lab/venv/bin/python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz', timeout=2)" 2>/dev/null && break; sleep 1; done
  done
  docker run -d --name load-a --network lab -v "$PWD/c/load:/load:ro" -e RATE=5 -e LOAD_SECONDS=10 -e RUN="$run" -e FIRST=1 -e ORDERS_HOST=orders-a "$IMAGE" python /load/load.py >/dev/null
  docker run --rm --network lab -v "$PWD/c/load:/load:ro" -e RATE=5 -e LOAD_SECONDS=10 -e RUN="$run" -e FIRST=1001 -e ORDERS_HOST=orders-b "$IMAGE" python /load/load.py > "c/$name-load-b.txt"
  docker wait load-a >/dev/null; docker logs load-a > "c/$name-load-a.txt"
  sleep 14
  : > "c/$name-pods.txt"
  for p in orders-a orders-b; do
    docker exec "$p" /lab/venv/bin/python -c 'import json, urllib.request
d = json.load(urllib.request.urlopen("http://localhost:8080/scrapes", timeout=5)); print(d["pod"], d["orders"])' >> "c/$name-pods.txt"
  done
  docker exec -i orders-a /lab/venv/bin/python - "http://col:8889/metrics" < c/app/read_metrics.py > "c/$name-metrics.json"
  echo "$name /metrics: $(cat "c/$name-metrics.json" | cut -c1-700)"
  docker rm -f col orders-a orders-b load-a >/dev/null
}
step v165-legacy 0.165.0 legacy
step v166-legacy 0.166.0 legacy
step v166-constant 0.166.0 constant

python3 - <<'PY'
import json, re, sys
fail = lambda m: (print(f"CHECK FAILED: {m}"), sys.exit(1))
res = {}
for n in ("v165-legacy", "v166-legacy", "v166-constant"):
    ok = sum(int(re.search(r"ok=(\d+)", open(f"c/{n}-load-{x}.txt").read())[1]) for x in "ab")
    pods = sum(int(l.split()[1]) for l in open(f"c/{n}-pods.txt"))
    m = json.load(open(f"c/{n}-metrics.json"))
    running = "running true" in open(f"c/{n}-state.txt").read()
    res[n] = (ok, pods, m, running)
    print(f"{n}: Collector running {running}; orders ok {ok}, the pods counted {pods}; /metrics reachable {m['reachable']}, "
          f"POST series {m.get('post_series')}, with k8s_pod_name {m.get('pod_label_series')}, POST 200 count {m.get('post_count')}, "
          f"target_info {m.get('target_info_series')}")
    pods == ok or fail(f"{n}: the pods didn't count every order")
ok, pods, m, running = res["v165-legacy"]
(running and m["reachable"] == 1 and m["post_series"] == 2 and m["pod_label_series"] == 2 and m["post_count"] == pods) or \
    fail("0.165.0 with resource_to_telemetry_conversion should serve both pods' labelled series adding up to the orders")
before = set(m["label_names"])
ok, pods, m, running = res["v166-legacy"]
(not running or m["reachable"] != 1 or m["pod_label_series"] < 2) or \
    fail("0.166.0 with the same config behaved like 0.165.0, so the topic's change didn't show")
ok, pods, m, running = res["v166-constant"]
(running and m["reachable"] == 1 and m["post_series"] == 2 and m["pod_label_series"] == 2 and m["post_count"] == pods) or \
    fail("0.166.0 with resource_constant_labels should serve both pods' labelled series adding up to the orders")
after = set(m["label_names"])
print(f"label names on 0.165.0 legacy: {sorted(before)}")
print(f"label names on 0.166.0 constant that differ: only 0.165.0 {sorted(before - after)}, only 0.166.0 {sorted(after - before)}")
print("CHECK PASSED")
PY
