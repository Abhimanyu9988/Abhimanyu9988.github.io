#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS. It runs the lab's real parts: both gateway configs, the relay
# config (minus its Splunk exporter, so only its file exporter stays), both init commands, the scrape sidecar, the real
# telemetrygen flags and the real stats and relay-count scripts. Per config: 40 s of load, the relay stopped 5-25 s, and
# the gateway and its sidecar stopped (SIGTERM, as for a deleted pod) and replaced 12 s in, on the same mount.
# It proves: both configs are valid on contrib 0.165.0, file_storage writes as user 10001, a replacement on the same
# directory reports the queue it found, the sidecar's final read holds at least the read before the stop, and the relay's
# file is counted per run. What the memory config loses is printed, not asserted: that is the lab's finding.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p c/conf c/stats c/out c/q

python3 - <<'PY'
import re
def block(path, key):
    text = open(path).read()
    m = re.search(rf"^  {re.escape(key)}: \|\n((?:    .*\n|\n)+)", text, re.M)
    return "\n".join(line[4:] for line in m[1].splitlines()) + "\n"
gw = open("k8s/30-gateway.yaml").read()
for k in ("memory.yaml", "disk.yaml"):
    conf = block("k8s/30-gateway.yaml", k)
    assert "endpoint: http://relay:4318" in conf, k
    open(f"c/conf/{k}", "w").write(conf)
mem, disk = open("c/conf/memory.yaml").read(), open("c/conf/disk.yaml").read()
assert "storage:" not in mem and "storage: file_storage" in disk
relay = block("k8s/30-gateway.yaml", "relay.yaml")
open("c/conf/relay-real.yaml", "w").write(relay)
# The one change from the cluster: the relay has no Splunk agent to send to, so only its file exporter stays.
relay = relay.replace("  otlphttp:\n    endpoint: http://${env:HOST_IP}:4318\n", "")
relay = relay.replace("exporters: [otlphttp, file]", "exporters: [file]")
assert "otlphttp" not in relay and "/out/spans-${env:POD_NAME}.jsonl" in relay, relay
open("c/conf/relay.yaml", "w").write(relay)
for k in ("gwstats.py", "scrape.py", "relaycount.py"):
    open(f"c/stats/{k}", "w").write(block("k8s/40-stats.yaml", k))
for name, out in (("queue-dir", "c/init.txt"), ("out-dir", "c/init-relay.txt")):
    init = re.search(rf'name: {name}\n\s+image: (\S+)\n\s+command: \["sh", "-c", "([^"]+)"\]', gw)
    open(out, "w").write(init[1] + "\n" + init[2] + "\n")
load = open("k8s/20-load.yaml").read()
args = re.findall(r"^        - (.+)$", load, re.M)
assert args[0] == "traces" and "--batch=false" in args, args
args = [a.replace("gateway.demo.svc.cluster.local", "gateway").replace("--duration=50s", "--duration=40s")
         .replace("LAB_ENV", "check").replace('"RUN"', '"check"') for a in args]
open("c/load-args.txt", "w").write("\n".join(args) + "\n")
PY
GATEWAY=$(grep -m1 -oE 'otel/opentelemetry-collector-contrib:[0-9.]+' k8s/30-gateway.yaml)
LOADGEN=$(grep -m1 -oE 'ghcr.io/[^ ]+telemetrygen:v[0-9.]+' k8s/20-load.yaml)
PY=$(grep -m1 -oE 'python:[^ "]+' k8s/40-stats.yaml)
INIT=$(sed -n 1p c/init.txt); INIT_CMD=$(sed -n 2p c/init.txt); RELAY_INIT_CMD=$(sed -n 2p c/init-relay.txt)
for img in "$GATEWAY" "$LOADGEN" "$PY" "$INIT"; do
  for i in 1 2 3; do docker pull -q "$img" >/dev/null && break; sleep 10; done
done
fail() { echo "CHECK FAILED: $*"; exit 1; }
stats() { docker run --rm --network lab -v "$PWD/c/stats:/stats:ro" "$PY" python /stats/gwstats.py; }
val() { sed -n "s/^GW $2=//p" "$1" | head -1; }
# The queue directory is 10001's (mode 0750), so it's listed from a container.
qdir() { docker run --rm -v "$PWD/c/q:/q:ro" "$INIT" sh -c "ls -ln /q/$1 2>/dev/null" | awk 'NR > 1 {print $3":"$9" "$5"B"}' || true; }

echo "== Both configs are valid on $GATEWAY"
for k in memory.yaml disk.yaml relay-real.yaml relay.yaml; do
  docker run --rm -e HOST_IP=127.0.0.1 -e LAB_RUN=check -e POD_NAME=check -v "$PWD/c/conf:/conf:ro" "$GATEWAY" validate "--config=/conf/$k" || fail "$k is not valid"
  echo "valid: $k"
done
docker network create lab >/dev/null

. ./check-run.sh

run memory.yaml
run disk.yaml
for r in memory disk; do
  read -r qb restored gen ap ao < "c/result-$r.txt"
  for f in pre new end; do grep -q '^GW up=1$' "c/gw-$r-$f.txt" || fail "$r: the stats script could not read the gateway ($f)"; done
  grep -q '^GW accepted=[1-9]' "c/gw-$r-old.txt" || fail "$r: the scrape sidecar left no final read with accepted spans"
  awk -v f="$ao" -v p="$ap" 'BEGIN { exit !(f + 0 >= p + 0) }' || fail "$r: the sidecar's final accepted ($ao) is below the read before the stop ($ap)"
  grep -q '^GW queue_capacity=[1-9]' "c/gw-$r-pre.txt" || fail "$r: the stats script read no queue capacity"
  [ "${qb%.*}" -gt 0 ] || fail "$r: the queue was empty when the gateway stopped, so the outage didn't reach it"
  grep -q '^GW sent=[1-9]' "c/gw-$r-end.txt" || fail "$r: the replacement sent nothing after the relay came back"
  grep -qE '^RELAY total=[1-9][0-9]* unique=[1-9]' "c/relay-$r.txt" || fail "$r: relaycount.py found none of the run's spans in the relay's file"
  [ "$(grep -c 'traces generated' "c/load-$r.txt")" = 4 ] || fail "$r: telemetrygen did not log a count for each of its 4 workers"
  [ "$gen" -gt 0 ] || fail "$r: could not read the sender's count"
  # The lab stops a run outside 54-66 spans/s; this short read (startup included) gets a wider 50-70 band.
  awk -v x="$(cat "c/rate-$r.txt")" 'BEGIN { exit !(x >= 50 && x <= 70) }' || fail "$r: the load ran at $(cat "c/rate-$r.txt") spans/s, so --rate doesn't give 60 spans/s"
done
qdir disk | grep -q '^10001:' || fail "file_storage wrote no file owned by 10001 in the disk run's directory"
read -r qb restored _ < c/result-disk.txt
[ "$restored" -gt 0 ] || fail "disk: the replacement gateway reported no queue from before the stop (queue $qb at the stop)"
echo "CHECK PASSED"
