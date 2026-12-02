#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS. The lab's real code (the files the manifests carry) in
# python:3.12-slim: both virtualenvs, orders under gunicorn with zero-code OpenTelemetry, drive.py's downloads per version.
# Spans go to a stand-in OTLP endpoint (export works after gunicorn forks) and to the console, where this script reads them. Asserted: 0.66b2 writes the three SigV4 values into url.full, http.url, url.query and http.target;
# 0.66b3 writes REDACTED in all four, no span shows a value anywhere, and the bucket, key, X-Amz-Date and X-Amz-Expires stay.
# The failed download (an endpoint that refuses the connection) is printed, not asserted: that is a finding, not the fix.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p c/src c/drive

python3 - <<'PY'
import re
def block(path, key):
    text = open(path).read()
    m = re.search(rf"^  {re.escape(key)}: \|\n((?:    .*\n|\n)+)", text, re.M)
    return "\n".join(line[4:] for line in m[1].splitlines()) + "\n"
for k in ("common.txt", "otel-0.66b2.txt", "otel-0.66b3.txt", "orders.py"):
    open(f"c/src/{k}", "w").write(block("k8s/00-build.yaml", k))
open("c/drive/drive.py", "w").write(block("k8s/20-load.yaml", "drive.py"))
PY
IMAGE=$(grep -m1 -oE 'python:[^ "]+' k8s/10-app.yaml)
docker network create lab >/dev/null

echo "== The two virtualenvs, built as the build Job builds them"
for v in 0.66b2 0.66b3; do
  mkdir -p "c/venv-$v"
  docker run --rm -v "$PWD/c/src:/src:ro" -v "$PWD/c/venv-$v:/lab/venv-$v" "$IMAGE" sh -c "
    python -m venv /lab/venv-$v && /lab/venv-$v/bin/pip install -q --no-cache-dir -r /src/common.txt -r /src/otel-$v.txt &&
    /lab/venv-$v/bin/pip freeze --all | sort" > "c/freeze-$v.txt"
done
echo "packages that differ (< 0.66b2, > 0.66b3):"; diff c/freeze-0.66b2.txt c/freeze-0.66b3.txt | grep '^[<>]' || true
if diff c/freeze-0.66b2.txt c/freeze-0.66b3.txt | grep '^[<>]' | grep -viq '^[<>] opentelemetry-'; then echo "CHECK FAILED: a package other than OpenTelemetry differs"; exit 1; fi

cat > c/sink.py <<'PY'
import http.server
n = {"posts": 0}
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0))); n["posts"] += 1
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
    def do_GET(self):
        b = str(n["posts"]).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("0.0.0.0", 4318), H).serve_forever()
PY

# Reads the console exporter's span JSON from a container log and prints one line per download trace.
cat > c/spans.py <<'PY'
import json, re, sys
text, dec, spans, i = open(sys.argv[1]).read(), json.JSONDecoder(), [], 0
for m in re.finditer(r"(?m)^\{$", text):
    if m.start() < i:
        continue
    try:
        obj, end = dec.raw_decode(text, m.start())
    except ValueError:
        continue
    i = end
    if isinstance(obj, dict) and "context" in obj:
        spans.append(obj)
SIG, CRED, TOK = r"X-Amz-Signature=[0-9a-f]{64}", "X-Amz-Credential=<access-key>", "X-Amz-Security-Token=IQoJb3JpZ2luX2VjEXAMPLELABTOKEN"
def secret(v): return bool(re.search(SIG, v) or CRED in v or TOK in v)
def redacted(v): return all(f"{k}=REDACTED" in v for k in ("X-Amz-Signature", "X-Amz-Credential", "X-Amz-Security-Token"))
def kept(v): return bool(re.match(r"https://showmerit-presign-lab-receipts\.s3\.eu-central-1\.amazonaws\.com/receipts/\d+\.json\?", v)) and "X-Amz-Expires=300" in v and bool(re.search(r"X-Amz-Date=\d{8}T\d{6}Z", v))
def skept(path, target, query): return bool(re.fullmatch(r"/download/receipts/\d+\.json", path)) and bool(re.match(r"/download/receipts/\d+\.json\?", target)) and "X-Amz-Expires=300" in query and bool(re.search(r"X-Amz-Date=\d{8}T\d{6}Z", query))
def strings(o, path=""):
    if isinstance(o, str):
        yield path, o
    elif isinstance(o, dict):
        for k, v in o.items(): yield from strings(v, f"{path}.{k}" if path else k)
    elif isinstance(o, list):
        for n, v in enumerate(o): yield from strings(v, f"{path}.{n}")
def loose(v): return bool(re.search(SIG, v) or "<access-key>" in v or "IQoJb3JpZ2luX2VjEXAMPLELABTOKEN" in v)
def where(s): return sorted({p for p, v in strings(s) if loose(v)})
traces = {}
for s in spans:
    traces.setdefault(s["context"]["trace_id"], []).append(s)
for tid, ss in traces.items():
    hits = sum(1 for s in ss if where(s))
    down = next((s for s in ss if s.get("name", "").startswith("GET /download-down/")), None)
    if down:
        print(f"FAILEDTRACE {tid[2:10]} hits={hits} where={'; '.join(sorted({s['name'] + ': ' + p for s in ss for p in where(s)}))[:400]}")
        continue
    c = next((s for s in ss if "url.full" in (s.get("attributes") or {})), None)
    v = next((s for s in ss if s.get("name", "").startswith("GET /download/")), None)
    if not v:
        continue
    ca, va = (c or {}).get("attributes") or {}, v.get("attributes") or {}
    uf, hu, uq, ht, up = ca.get("url.full", ""), ca.get("http.url", ""), va.get("url.query", ""), va.get("http.target", ""), va.get("url.path", "")
    print(f"TRACE {tid[2:10]} client={int(c is not None)} client_secret={int(secret(uf) or secret(hu))} client_redacted={int(bool(c) and redacted(uf) and redacted(hu))} "
          f"server_secret={int(secret(uq) or secret(ht))} server_redacted={int(redacted(uq) and redacted(ht))} debug_kept={int(kept(uf))} server_debug_kept={int(skept(up, ht, uq))} hits={hits} spans={len(ss)} status={ca.get('http.response.status_code')}")
PY

for v in 0.66b2 0.66b3; do
  run=b${v#0.66b}-1
  echo "== $run: OpenTelemetry Python $v"
  docker rm -f sink orders >/dev/null 2>&1 || true
  docker run -d --name sink --network lab -v "$PWD/c/sink.py:/sink.py:ro" "$IMAGE" python /sink.py >/dev/null
  docker run -d --name orders --network lab -v "$PWD/c/src/orders.py:/lab/app/orders.py:ro" -v "$PWD/c/venv-$v:/lab/venv-$v:ro" \
    -e OTEL_SERVICE_NAME=orders -e OTEL_EXPORTER_OTLP_ENDPOINT=http://sink:4318 -e OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf \
    -e OTEL_TRACES_EXPORTER=otlp,console -e OTEL_METRICS_EXPORTER=none -e OTEL_LOGS_EXPORTER=none \
    -e OTEL_SEMCONV_STABILITY_OPT_IN=http/dup -e PYTHONUNBUFFERED=1 -e AWS_REGION=eu-central-1 \
    "$IMAGE" "/lab/venv-$v/bin/opentelemetry-instrument" "/lab/venv-$v/bin/gunicorn" --chdir /lab/app --workers 1 --bind 0.0.0.0:8080 orders:app >/dev/null
  up=0
  for i in $(seq 1 60); do
    docker exec orders python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz', timeout=2)" 2>/dev/null && { up=1; break; }
    sleep 1
  done
  [ "$up" = 1 ] || { docker logs orders 2>&1 | tail -30; echo "CHECK FAILED: orders didn't start"; exit 1; }
  docker run --rm --network lab -v "$PWD/c/drive:/drive:ro" "$IMAGE" python /drive/drive.py "$run" 101 5 | tee "c/downloads-$run.txt" | sed 's/ trace_id=\(.\{8\}\).*/ trace_id=\1.../'
  sleep 7   # one more batch export (5 s)
  posts=$(docker exec sink python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:4318/').read().decode())")
  docker logs orders > "c/orders-$run.log" 2>&1
  docker rm -f orders sink >/dev/null
  echo "$run: OTLP trace exports the stand-in endpoint received: $posts"
  [ "${posts:-0}" -gt 0 ] || { echo "CHECK FAILED: zero-code OpenTelemetry exported nothing after gunicorn forked"; exit 1; }
  python3 c/spans.py "c/orders-$run.log" | tee "c/spans-$run.txt"
  [ "$(grep -c "^DOWNLOAD .* http=200 .*trace_id=[0-9a-f]\{32\}" "c/downloads-$run.txt")" = 5 ] || { echo "CHECK FAILED: not every download answered"; exit 1; }
  [ "$(grep -c '^TRACE .* client=1 ' "c/spans-$run.txt")" = 5 ] || { echo "CHECK FAILED: not every download trace has its requests client span"; exit 1; }
  [ "$(grep -c ' debug_kept=1 ' "c/spans-$run.txt")" = 5 ] || { echo "CHECK FAILED: url.full lost its bucket, key, date or expiry"; exit 1; }
  [ "$(grep -c ' server_debug_kept=1 ' "c/spans-$run.txt")" = 5 ] || { echo "CHECK FAILED: the server span lost its path, date or expiry"; exit 1; }
  grep -q '^FAILEDTRACE ' "c/spans-$run.txt" || { echo "CHECK FAILED: the failed download left no trace"; exit 1; }
  grep -q "^FAILED run=$run .*error=ConnectionError" "c/downloads-$run.txt" || { echo "CHECK FAILED: the failed download didn't fail to connect"; exit 1; }
  if [ "$v" = 0.66b2 ]; then
    [ "$(grep -c ' client_secret=1 .* server_secret=1 .* hits=[1-9]' "c/spans-$run.txt")" = 5 ] || { echo "CHECK FAILED: 0.66b2 didn't write the values the release note says it does"; exit 1; }
  else
    [ "$(grep -c ' client_secret=0 client_redacted=1 server_secret=0 server_redacted=1 .* hits=0 ' "c/spans-$run.txt")" = 5 ] || { echo "CHECK FAILED: 0.66b3 didn't redact all three in all four attributes, or a value shows elsewhere in a span"; exit 1; }
  fi
done
echo "CHECK PASSED"
