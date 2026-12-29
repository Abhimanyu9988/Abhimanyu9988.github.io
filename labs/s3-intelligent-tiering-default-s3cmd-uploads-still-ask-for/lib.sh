# Shared by reproduce.sh and fix.sh: the clock, the pods, one run of every tool, and the reads. Sourced, never run alone.
export LC_ALL=C
NS=s3lab
TOOLS="awscli boto3 s3cmd js rclone terraform"
# put 64 KiB; multipart 24 MiB; copy of put (a Standard source); copyit: copy of srcit, a source uploaded with
# INTELLIGENT_TIERING (it stands in for an object the bucket default put in Intelligent-Tiering). Terraform: put only.
OPS="put multipart copy copyit"
PER_RUN=21          # 5 tools x 4 creating requests, plus Terraform's put

start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }
measure() { echo "HERO_MEASURE: $1[$2]=$3"; }
why() { kubectl -n "$NS" get pods -o wide 2>/dev/null | cut -c1-140; kubectl -n "$NS" get events --sort-by=.lastTimestamp 2>/dev/null | tail -8 | cut -c1-180
        kubectl -n "$NS" logs deploy/moto --tail=6 2>/dev/null | cut -c1-180; }

pod_of() { case $1 in boto3|s3cmd) echo python ;; *) echo "$1" ;; esac; }
ops_of() { [ "$1" = terraform ] && echo put || echo "$OPS"; }
# Entity names in HERO_MEASURE lines: tool-op-run with short names (aws, tf; mpu = multipart, cp = copy, cpit = copyit).
ent() { local t=$1 o=$2; t=${t/awscli/aws}; t=${t/terraform/tf}; o=${o/multipart/mpu}; o=${o/copyit/cpit}; o=${o/copy/cp}; echo "$t-$o-r$3"; }

wait_nodes() {
  local ready=0 t0; t0=$(date +%s)
  while [ $(( $(date +%s) - t0 )) -lt "$1" ]; do
    ready=$(kubectl --request-timeout=15s get nodes --no-headers 2>/dev/null | grep -c ' Ready' || true)
    [ "${ready:-0}" -ge 1 ] && break
    sleep 10
  done
  [ "${ready:-0}" -ge 1 ] || fail "no node became Ready"
  kubectl get nodes -o custom-columns='NAME:.metadata.name,TYPE:.metadata.labels.node\.kubernetes\.io/instance-type,KUBELET:.status.nodeInfo.kubeletVersion' | cut -c1-100
}

# Tool versions as each pod installed them (tool.sh setup prints them).
versions() {
  local p
  for p in awscli python js rclone terraform otel; do
    kubectl -n "$NS" get pod "$p" >/dev/null 2>&1 || continue
    echo "  $p: $(kubectl -n "$NS" exec "$p" -- cat /tmp/setup.log 2>/dev/null | grep -v '^WARNING' | tr '\n' ' ' | cut -c1-150)"
  done
}

# One run of one tool, inside its pod. Prints only the tool's own failures (an OP line with rc other than 0).
run_tool() {   # tool mode run
  kubectl -n "$NS" exec "$(pod_of "$1")" -- timeout "$(cap 240 60)" sh /tools/tool.sh run "$1" "$2" "$3" 2>&1 | grep -E '^(OP|js error|ERROR|Traceback|  )' | grep -v ' rc=0$' | cut -c1-200
  return 0
}

# What the endpoint recorded, one REQ line per request that created an object (see summary.py in k8s/10-moto.yaml).
record() { kubectl -n "$NS" exec deploy/moto -- python /moto/summary.py > record.tsv 2>/dev/null; wc -l < record.tsv | tr -d ' '; }
# Field of the request that created MODE/RUN/TOOL/OP: 3 kind, 4 header (or -), 5 UploadPart count. Empty if none recorded.
field_of() { awk -F'\t' -v k="$1/$2/$3/$4" -v f="$5" '$2 == k { print $f; exit }' record.tsv; }
header_of() { field_of "$@" 4; }
# The header as a number, because a measurement must be one: 0 none sent, 1 STANDARD, 2 INTELLIGENT_TIERING, 3 any other.
sc_code() { case $1 in -) echo 0 ;; STANDARD) echo 1 ;; INTELLIGENT_TIERING) echo 2 ;; "") echo "" ;; *) echo 3 ;; esac; }
# 1 when the recorded request is the kind the op must be: put a PutObject, multipart a CreateMultipartUpload with at least
# two UploadPart requests, copy and copyit a CopyObject (not a download and new upload).
kind_ok() {   # op kind parts
  case $1 in
    put) [ "$2" = put ] ;;
    multipart) [ "$2" = mpu ] && [ "${3:-0}" -ge 2 ] ;;
    *) [ "$2" = copy ] ;;
  esac && echo 1 || echo 0
}

# How many objects of a run had their creating request recorded (a retried request counts once), and how many carried a
# header. srcit, the Intelligent-Tiering source, is not counted.
counts() { awk -F'\t' -v p="$1/$2/" 'index($2, p) == 1 && $2 !~ /\/srcit$/ && !seen[$2]++ { n++; if ($4 != "-") h++ } END { printf "%d %d", n, h }' record.tsv; }
