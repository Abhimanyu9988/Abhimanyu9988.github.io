#!/usr/bin/env bash
# The free check, on a GitHub runner with Docker, before AWS is paid for. No secrets, no AWS.
# 1. Syntax of every script and manifest, and of tool.sh and otel.py as the pods get them.
# 2. The same moto endpoint and the same tool images as the lab, as Docker containers on one network, running the same
#    tool.sh: each tool's effective settings, runs 1 and 2 with no storage class, the aws s3 cp control, runs 1 and 2 with
#    each tool's own setting, and otel.py (no Splunk token here, so only its uploads are checked). The record must hold all
#    21 creating requests of every run, each the right kind (a multipart upload with several parts, a copy as CopyObject),
#    runs 1 and 2 must agree, every srcit, the control and every explicit request must carry INTELLIGENT_TIERING, and
#    otel.py's requests must carry what it asked for. What the tools send by default is printed, not assumed.
# 3. The Splunk APM span reader (splunk.sh) on the two shapes Splunk's trace JSON uses for tags.
set -euo pipefail
cd "$(dirname "$0")"
for f in lib.sh splunk.sh reproduce.sh fix.sh cleanup.sh; do bash -n "$f"; done
python3 -c 'import yaml' 2>/dev/null || pip install -q pyyaml
mkdir -p c/tools c/moto c/otel
python3 - <<'EOF'
import yaml
docs = [d for p in ("k8s/10-moto.yaml", "k8s/15-tool.yaml", "k8s/16-otel.yaml", "k8s/20-tools.yaml") for d in yaml.safe_load_all(open(p)) if d]
for d in docs:
    if d["kind"] == "ConfigMap":
        for name, body in d["data"].items():
            open(f"c/{d['metadata']['name']}/{name}", "w").write(body)
images = {d["metadata"]["name"]: d["spec"]["containers"][0]["image"] for d in docs if d["kind"] == "Pod"}
open("c/images.txt", "w").write("".join(f"{k} {v}\n" for k, v in images.items()))
moto = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
open("c/moto.cmd", "w").write(moto["command"][-1])
print("pods:", ", ".join(f"{k}={v}" for k, v in images.items()))
EOF
sh -n c/tools/tool.sh
python3 -m py_compile c/otel/otel.py c/moto/motorun.py c/moto/summary.py

echo "== 2. moto and the six tools in Docker"
img() { awk -v p="$1" '$1 == p { print $2 }' c/images.txt; }
docker network create s3lab >/dev/null
docker run -d --name moto --network s3lab -e MOTO_ENABLE_RECORDING=1 -e MOTO_RECORDER_FILEPATH=/tmp/rec.jsonl \
  -v "$PWD/c/moto:/moto:ro" python:3.13-slim sh -c "$(cat c/moto.cmd)" >/dev/null
up=0
for i in $(seq 1 60); do docker exec moto python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:5000/moto-api/")' >/dev/null 2>&1 && { up=1; break; }; sleep 3; done
[ "$up" = 1 ] || { docker logs moto 2>&1 | tail -5; echo "CHECK FAILED: moto did not start"; exit 1; }
MOTO_IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' moto)
for p in awscli python js rclone terraform; do
  docker run -d --name "$p" --network s3lab --add-host "lab-bucket.moto:$MOTO_IP" -v "$PWD/c/tools:/tools:ro" --entrypoint sh "$(img "$p")" \
    -c "sh /tools/tool.sh setup $p > /tmp/setup.log 2>&1 && touch /tmp/ready; exec sleep 3000" >/dev/null
done
for p in awscli python js rclone terraform; do
  ok=0
  for i in $(seq 1 100); do docker exec "$p" test -f /tmp/ready 2>/dev/null && { ok=1; break; }; sleep 3; done
  echo "  $p: $(docker exec "$p" cat /tmp/setup.log | grep -v '^WARNING' | tr '\n' ' ' | cut -c1-160)"
  [ "$ok" = 1 ] || { echo "CHECK FAILED: $p did not install"; exit 1; }
done
docker exec awscli sh -c 'AWS_ACCESS_KEY_ID=lab AWS_SECRET_ACCESS_KEY=<redacted> aws --endpoint-url http://moto:5000 --region eu-central-1 s3api create-bucket --bucket lab-bucket --create-bucket-configuration LocationConstraint=eu-central-1 >/dev/null'
LAB_NAME=check
. ./lib.sh
dock() {   # tool mode run
  docker exec "$(pod_of "$1")" timeout 240 sh /tools/tool.sh run "$1" "$2" "$3" 2>&1 | grep -E '^(OP|js error|ERROR|Traceback|  )' | grep -v ' rc=0$' | cut -c1-200 || true
}
echo "  effective settings:"
for t in $TOOLS; do docker exec "$(pod_of "$t")" sh /tools/tool.sh config "$t" 2>/dev/null | grep '^CONFIG' | cut -c1-200 | sed 's/^/    /'; done
for run in 1 2; do for t in $TOOLS; do dock "$t" default "$run"; done; done
dock awscli explicit control
for run in 1 2; do for t in $TOOLS; do dock "$t" explicit "$run"; done; done
# otel.py with no Splunk token: its spans can't be sent, but its uploads and TRACE lines must work.
docker run -d --name otel --network s3lab -e LAB_NAME=check -e SPLUNK_REALM=us1 -e SPLUNK_ACCESS_TOKEN=none \
  -v "$PWD/c/tools:/tools:ro" -v "$PWD/c/otel:/otel:ro" --entrypoint sh "$(img otel)" \
  -c "sh /tools/tool.sh setup otel > /tmp/setup.log 2>&1 && touch /tmp/ready; exec sleep 3000" >/dev/null
for i in $(seq 1 100); do docker exec otel test -f /tmp/ready 2>/dev/null && break; sleep 3; done
docker exec otel timeout 120 sh /tools/tool.sh otel - r1 > c/otel-r1.txt 2>&1 || true
echo "  otel.py: $(grep -c '^TRACE' c/otel-r1.txt) traced uploads"
docker exec moto python /moto/summary.py > record.tsv
echo "creating requests recorded: $(wc -l < record.tsv)"
bad=0
for m in default explicit; do for run in 1 2; do
  for t in $TOOLS; do for o in $(ops_of "$t"); do
    h=$(header_of "$m" "$run" "$t" "$o"); k=$(field_of "$m" "$run" "$t" "$o" 3); n=$(field_of "$m" "$run" "$t" "$o" 5)
    [ "$(kind_ok "$o" "$k" "$n")" = 1 ] || { echo "  wrong request kind: $m $run $t $o ($k, parts ${n:-0})"; bad=1; }
    [ "$m" = default ] && [ "$run" = 1 ] && echo "  default $(ent "$t" "$o" 1): $k parts=$n header=$h"
    if [ "$m" = explicit ] && [ "$h" != INTELLIGENT_TIERING ]; then echo "  explicit not INTELLIGENT_TIERING: $t $o"; bad=1; fi
  done; done
  read -r n h <<< "$(counts "$m" "$run")"
  echo "$m run $run: $n of $PER_RUN recorded, $h with a storage class header"
  [ "$n" = "$PER_RUN" ] || bad=1
done; done
for t in $TOOLS; do for o in $(ops_of "$t"); do
  [ "$(header_of default 1 "$t" "$o")" = "$(header_of default 2 "$t" "$o")" ] || { echo "runs 1 and 2 differ: $t $o"; bad=1; }
done; [ "$t" = terraform ] || [ "$(header_of default 1 "$t" srcit)" = INTELLIGENT_TIERING ] || { echo "srcit not INTELLIGENT_TIERING: $t"; bad=1; }; done
for o in put multipart copy; do [ "$(header_of explicit control awscli "$o")" = INTELLIGENT_TIERING ] || { echo "control $o not recorded"; bad=1; }; done
for k in unset/put unset/multipart unset/copy it/put it/multipart it/copy; do
  h=$(awk -F'\t' -v k="otel/r1/$k" '$2 == k { print $4; exit }' record.tsv)
  echo "  otel/r1/$k: header=${h:-none recorded}"
  case $k in unset/*) [ "$h" = - ] || bad=1 ;; it/*) [ "$h" = INTELLIGENT_TIERING ] || bad=1 ;; esac
done
grep -q "otel/r1/unset/put" c/otel-r1.txt || bad=1
echo "sent a storage class with none set (run 1): $(awk -F'\t' 'index($2, "default/1/") == 1 && $2 !~ /srcit$/ && $4 != "-" { split($2, k, "/"); print k[3] "-" k[4] "=" $4 }' record.tsv | tr '\n' ' ')"
docker rm -f moto awscli python js rclone terraform otel >/dev/null 2>&1 || true
[ "$bad" = 0 ] || { echo "CHECK FAILED: the record is incomplete or wrong"; exit 1; }

echo "== 3. The Splunk APM span reader on both tag shapes"
SPLUNK_REALM=check
. ./splunk.sh
for shape in map list; do
  if [ "$shape" = map ]; then
    j='[{"operationName":"upload it multipart","tags":{}},{"operationName":"S3.CreateMultipartUpload","tags":{"aws.s3.storage_class":"INTELLIGENT_TIERING"}},{"operationName":"S3.UploadPart","tags":{}}]'
  else
    j='[{"operationName":"upload it multipart","tags":[]},{"operationName":"S3.CreateMultipartUpload","tags":[{"key":"aws.s3.storage_class","value":"INTELLIGENT_TIERING"}]},{"operationName":"S3.UploadPart","tags":[]}]'
  fi
  trace_items() { echo "$j"; }
  got=$(span_class x)
  echo "  $shape: $got"
  [ "$got" = "$(printf '3\t1\tINTELLIGENT_TIERING')" ] || { echo "CHECK FAILED: the span reader misread the $shape shape"; exit 1; }
done
echo "CHECK PASSED"
