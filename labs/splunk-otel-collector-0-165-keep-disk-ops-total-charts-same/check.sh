#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker and helm, before AWS is paid for. No secrets.
# 1. helm template of the Splunk OTel Collector chart 0.164.0 and 0.165.0 with the lab's one values.yaml: host_metrics must
#    read 10s in both (with the lab's own interval_of), the agent images must be 0.164.0 and 0.165.1, the signalfx exporter
#    block must be the same in both, and the DaemonSet selector must match, so the in-place helm upgrade can roll out.
# 2. Runs both Collector images (quay.io/signalfx/splunk-otel-collector 0.164.0 and 0.165.1) with the host metrics disk
#    scraper and the signalfx exporter pointed at a local ingest stand-in, while dd writes on the runner: 0.164.0 must send
#    disk_ops.total and system.disk.operations, 0.165.1 system.disk.operations and no disk_ops.total.
# 3. Runs the lab's io.sh in python:3.12-slim, as kubectl exec does on EKS, and parses it with the lab's io_field.
# Splunk's sums for a node need a cluster, so the rehearsal and the paid lab test that.
set -euo pipefail
cd "$(dirname "$0")"
for f in lib.sh clock.sh splunk.sh reproduce.sh fix.sh cleanup.sh; do bash -n "$f"; done
. ./lib.sh
mkdir -p c/render c/io

echo "== 1. helm template of charts 0.164.0 and 0.165.0 with values.yaml"
helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart >/dev/null
helm repo update >/dev/null
python3 -c 'import yaml' 2>/dev/null || pip install -q pyyaml
for v in 0.164.0 0.165.0; do
  helm template splunk-otel-collector splunk-otel-collector-chart/splunk-otel-collector --version "$v" --namespace splunk \
    --set splunkObservability.realm=us0 --set splunkObservability.accessToken=dummy --set clusterName=check \
    --set cloudProvider=aws --set distribution=eks -f values.yaml > "c/render/$v.yaml"
  python3 - "$v" <<'PY'
import json, sys, yaml
v = sys.argv[1]
agent = ds = None
for d in yaml.safe_load_all(open(f"c/render/{v}.yaml")):
    if not d:
        continue
    if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "splunk-otel-collector-otel-agent":
        agent = d["data"]["relay"]
    if d.get("kind") == "DaemonSet" and d["metadata"]["name"] == "splunk-otel-collector-agent":
        ds = d
if agent is None or ds is None:
    sys.exit(f"CHECK FAILED: no agent ConfigMap or DaemonSet in the {v} render")
open(f"c/render/agent-{v}.yaml", "w").write(agent)
cfg = yaml.safe_load(agent)
open(f"c/render/signalfx-{v}.json", "w").write(json.dumps(cfg["exporters"]["signalfx"], sort_keys=True))
open(f"c/render/selector-{v}.json", "w").write(json.dumps(ds["spec"]["selector"], sort_keys=True))
open(f"c/render/image-{v}.txt", "w").write(ds["spec"]["template"]["spec"]["containers"][0]["image"] + "\n")
PY
  h=$(interval_of "c/render/agent-$v.yaml" host_metrics)
  echo "chart $v: agent image $(cat "c/render/image-$v.txt"), host_metrics collection_interval $h ($(seconds_of "$h")s)"
  [ "$(seconds_of "$h")" = 10 ] || { echo "CHECK FAILED: chart $v gives host_metrics $h, not 10s"; exit 1; }
done
grep -q ':0.164.0$' c/render/image-0.164.0.txt && grep -q ':0.165.1$' c/render/image-0.165.0.txt || { echo "CHECK FAILED: unexpected agent images"; exit 1; }
cmp -s c/render/signalfx-0.164.0.json c/render/signalfx-0.165.0.json || { echo "CHECK FAILED: the signalfx exporter config differs between the charts"; exit 1; }
cmp -s c/render/selector-0.164.0.json c/render/selector-0.165.0.json || { echo "CHECK FAILED: the DaemonSet selector changes, so helm upgrade can't roll out"; exit 1; }
echo "signalfx exporter config (same in both): $(cat c/render/signalfx-0.165.0.json | sed 's/"access_token": "[^"]*"/"access_token": "..."/' | cut -c1-300)"
echo "agent config lines that differ: $(diff c/render/agent-0.164.0.yaml c/render/agent-0.165.0.yaml | grep -c '^[<>]' || true); host_metrics block identical: $(diff <(awk '/^  host_metrics:/ {f = 1; print; next} f && /^  [a-z]/ {f = 0} f' c/render/agent-0.164.0.yaml) <(awk '/^  host_metrics:/ {f = 1; print; next} f && /^  [a-z]/ {f = 0} f' c/render/agent-0.165.0.yaml) >/dev/null && echo yes || echo no)"

echo "== 2. Both Collector images, host metrics disk scraper, signalfx exporter to a local stand-in"
cat > c/otel.yaml <<'YAML'
receivers:
  hostmetrics:
    collection_interval: 5s
    scrapers:
      disk:
exporters:
  signalfx:
    access_token: dummy
    ingest_url: http://127.0.0.1:9943
    api_url: http://127.0.0.1:9943
    sync_host_metadata: false
service:
  telemetry:
    metrics:
      level: none
  pipelines:
    metrics:
      receivers: [hostmetrics]
      exporters: [signalfx]
YAML
cat > c/stand-in.py <<'PY'
# Answers the signalfx exporter like the ingest API and records which metric names arrive (protobuf keeps names as text).
import gzip, http.server
NAMES = (b"disk_ops.total", b"disk_ops.pending", b"system.disk.operations")
class H(http.server.BaseHTTPRequestHandler):
    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        if self.path.startswith("/v2/datapoint"):
            with open("c/seen.txt", "a") as f:
                f.write(" ".join(n.decode() for n in NAMES if n in body) + "\n")
        self.send_response(200); self.end_headers(); self.wfile.write(b'"OK"')
    do_POST = do_PUT = do_PATCH = answer
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", 9943), H).serve_forever()
PY
python3 c/stand-in.py &
server=$!
trap 'kill $server 2>/dev/null || true' EXIT
for tag in 0.164.0 0.165.1; do
  docker pull -q "quay.io/signalfx/splunk-otel-collector:$tag" >/dev/null
  : > c/seen.txt
  docker run -d --name "c$tag" --network host -v "$PWD/c:/c:ro" -e SPLUNK_ACCESS_TOKEN=dummy -e SPLUNK_REALM=us0 \
    "quay.io/signalfx/splunk-otel-collector:$tag" --config=/c/otel.yaml >/dev/null
  for i in $(seq 1 25); do dd if=/dev/zero of=c/io/dd.bin bs=4096 count=256 oflag=direct conv=notrunc 2>/dev/null || true; sleep 1; done
  docker logs "c$tag" 2>&1 | grep -iE 'error|fail' | head -3 || true
  docker rm -f "c$tag" >/dev/null
  posts=$(grep -c . c/seen.txt || true)
  has_old=$(grep -c 'disk_ops.total' c/seen.txt || true); has_new=$(grep -c 'system.disk.operations' c/seen.txt || true)
  echo "$tag: $posts datapoint posts; with disk_ops.total $has_old; with system.disk.operations $has_new"
  [ "$has_new" -gt 0 ] || { echo "CHECK FAILED: $tag sent no system.disk.operations"; exit 1; }
  case "$tag" in
    0.164.0) [ "$has_old" -gt 0 ] || { echo "CHECK FAILED: 0.164.0 sent no disk_ops.total"; exit 1; } ;;
    0.165.1) [ "$has_old" = 0 ] || { echo "CHECK FAILED: 0.165.1 still sent disk_ops.total"; exit 1; } ;;
  esac
done

echo "== 3. io.sh in python:3.12-slim, as on EKS"
python3 - <<'PY'
import re
text = open("k8s/10-io.yaml").read()
m = re.search(r"^  io.sh: \|\n((?:    .*\n|\n)+)", text, re.M)
open("c/io/io.sh", "w").write("\n".join(line[4:] for line in m[1].splitlines()) + "\n")
PY
docker run --rm -v "$PWD/c/io:/io:ro" python:3.12-slim sh /io/io.sh 4 2 2 | tee io-check.txt
for f in t0 t1 dd_start dd_end mode dd_writes node_all node_whole disk node_disk idle_all idle_after_all; do printf '%s=%s ' "$f" "$(io_field check "$f")"; done; echo
[ "$(io_field check dd_writes)" -gt 0 ] && [ "$(io_field check node_all)" -gt 0 ] && [ "$(io_field check node_whole)" -gt 0 ] && [ "$(io_field check node_disk)" -gt 0 ] || { echo "CHECK FAILED: io.sh recorded no disk work"; exit 1; }
rm -f io-check.txt
echo "CHECK PASSED"
