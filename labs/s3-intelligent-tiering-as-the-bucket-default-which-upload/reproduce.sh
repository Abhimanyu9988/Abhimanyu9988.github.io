#!/usr/bin/env bash
# BEFORE: which storage class each upload tool puts on the request when nobody sets one.
# Since 29 Nov 2026 a general purpose bucket can default to S3 Intelligent-Tiering, and AWS's API page says a storage class
# sent on the write request takes precedence over that default. So the default only decides writes that send no
# x-amz-storage-class header. The lab records requests, not stored objects: the lab account can't set a bucket's default,
# and nothing is written to real S3.
#  1. Each tool's effective settings: every storage class setting it would read (config files, environment, s3cmd
#     --dump-config, rclone config show, the Terraform plan). effective_config is 1 when none sets a storage class.
#  2. moto 5.2.7 (an S3-compatible server, in a pod) records every request's headers. Six tools, each in its own pod at the
#     pinned versions in k8s/15-tool.yaml, with no storage class set anywhere: AWS CLI v2 (aws s3 cp), boto3 (upload_file,
#     copy), the AWS SDK for JavaScript v3 (PutObjectCommand, lib-storage Upload, CopyObjectCommand), rclone (copyto), s3cmd
#     (put, cp) and Terraform's aws_s3_object. Per tool: put (64 KiB), multipart (24 MiB), copy of put, and copyit, a copy
#     of an object first uploaded with INTELLIGENT_TIERING (srcit, standing in for an object the bucket default put there).
#     Terraform has put only. Runs 1 and 2 must agree. For every request: the header as a number (sc_value: 0 none,
#     1 STANDARD, 2 INTELLIGENT_TIERING, 3 other) and whether it is the request kind it should be (op_kind).
#  3. A control, aws s3 cp --storage-class INTELLIGENT_TIERING, proves the record shows a header when one is sent.
# Reproduced when all 21 creating requests of each run were recorded as the right kind, runs 1 and 2 agree, every srcit
# is Intelligent-Tiering, the control shows its header, and at least one request sends its own storage class with nothing
# set (that write would skip the bucket default). fix.sh sets each tool's own storage class setting.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh

start_clock 820 not_reproduced

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done

echo "== Waiting for the node"
wait_nodes "$(cap 300 500)"

echo "== The recording endpoint and the six tools"
kubectl apply -f k8s/10-moto.yaml >/dev/null || fail "could not apply k8s/10-moto.yaml"
kubectl -n "$NS" rollout status deploy/moto --timeout="$(cap 240 420)s" >/dev/null || { why; fail "moto did not start"; }
MOTO_IP=$(kubectl -n "$NS" get svc moto -o jsonpath='{.spec.clusterIP}')
[ -n "$MOTO_IP" ] || fail "no moto Service address"
kubectl -n "$NS" create secret generic splunk --from-literal=realm="$SPLUNK_REALM" --from-literal=token="$SPLUNK_ACCESS_TOKEN" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null || fail "could not store the Splunk settings"
kubectl apply -f k8s/15-tool.yaml >/dev/null && kubectl apply -f k8s/16-otel.yaml >/dev/null || fail "could not apply the tool scripts"
sed -e "s/MOTO_IP/$MOTO_IP/" -e "s/LAB_NAME_VALUE/$LAB_NAME/" k8s/20-tools.yaml | kubectl apply -f - >/dev/null || fail "could not start the tools"
kubectl -n "$NS" wait pod -l app=tool --for=condition=Ready --timeout="$(cap 420 300)s" >/dev/null || { why; versions; fail "a tool did not install"; }
echo "moto 5.2.7 at $MOTO_IP:5000. Versions as installed:"
versions
AWSM="AWS_ACCESS_KEY_ID=lab AWS_SECRET_ACCESS_KEY=<redacted> AWS_CONFIG_FILE=/tmp/aws/config aws --endpoint-url http://moto:5000 --region eu-central-1"
kubectl -n "$NS" exec awscli -- sh -c "$AWSM s3api create-bucket --bucket lab-bucket --create-bucket-configuration LocationConstraint=eu-central-1 >/dev/null 2>&1; $AWSM s3api head-bucket --bucket lab-bucket >/dev/null" \
  || fail "no lab-bucket in moto"

echo "== 1. Effective settings (env: names only)"
cfg_ok=1
for t in $TOOLS; do
  line=$(kubectl -n "$NS" exec "$(pod_of "$t")" -- sh /tools/tool.sh config "$t" 2>/dev/null | grep '^CONFIG' | head -1)
  n=$(sed -n 's/^CONFIG [a-z0-9]*: storage settings: \([0-9]*\);.*/\1/p' <<< "$line")
  [ -n "$n" ] || { echo "  $t: no settings read"; cfg_ok=0; continue; }
  v=$([ "$n" = 0 ] && echo 1 || echo 0)
  echo "  $(cut -c8-215 <<< "$line") -> $v"
  measure effective_config "$t" "$v"
done

echo "== 2. Every tool with no storage class set, runs 1 and 2"
for run in 1 2; do
  for t in $TOOLS; do run_tool "$t" default "$run"; done
done
run_tool awscli explicit control
echo "creating requests recorded: $(record)  (code: 0 none, 1 STANDARD, 2 INTELLIGENT_TIERING, 3 other)"
kinds=1
for run in 1 2; do for t in $TOOLS; do for o in $(ops_of "$t"); do
  h=$(header_of default "$run" "$t" "$o")
  e=$(ent "$t" "$o" "$run")
  [ -n "$h" ] || { echo "  $e: no request recorded"; kinds=0; continue; }
  k=$(field_of default "$run" "$t" "$o" 3); n=$(field_of default "$run" "$t" "$o" 5); c=$(sc_code "$h"); ok=$(kind_ok "$o" "$k" "$n")
  echo "  $e $k parts=$n $h v=$c ok=$ok"
  measure sc_value "$e" "$c"
  measure op_kind "$e" "$ok"
  [ "$ok" = 1 ] || kinds=0
done; done; done
src=1
for run in 1 2; do for t in $TOOLS; do
  [ "$t" = terraform ] && continue
  h=$(header_of default "$run" "$t" srcit)
  hd=$(kubectl -n "$NS" exec awscli -- sh -c "$AWSM s3api head-object --bucket lab-bucket --key default/$run/$t/srcit --query StorageClass --output text" 2>/dev/null)
  v=$([ "$h" = INTELLIGENT_TIERING ] && [ "$hd" = INTELLIGENT_TIERING ] && echo 1 || echo 0)
  e=$(ent "$t" x "$run"); e=${e/-x-/-}
  echo "  srcit $e sent=${h:-none} head=${hd:-none} ok=$v"
  measure source_it "$e" "$v"
  [ "$v" = 1 ] || src=0
done; done
echo "  HeadObject of a put sent with no class: $(kubectl -n "$NS" exec awscli -- sh -c "$AWSM s3api head-object --bucket lab-bucket --key default/1/awscli/put --query StorageClass --output text" 2>/dev/null) (S3 leaves the field out for Standard too)"

echo "== 3. Control: aws s3 cp --storage-class INTELLIGENT_TIERING"
ctl=1
for o in put multipart copy; do
  h=$(header_of explicit control awscli "$o"); v=$([ "$h" = INTELLIGENT_TIERING ] && echo 1 || echo 0)
  e=$(ent awscli "$o" 1); e=${e%-r1}
  echo "  control $e header=${h:-none recorded} ok=$v"
  measure capture_control "$e" "$v"
  [ "$v" = 1 ] || ctl=0
done

same=1
for t in $TOOLS; do for o in $(ops_of "$t"); do
  [ -n "$(header_of default 1 "$t" "$o")" ] && [ "$(header_of default 1 "$t" "$o")" = "$(header_of default 2 "$t" "$o")" ] || same=0
done; done
read -r n1 h1 <<< "$(counts default 1)"; read -r n2 h2 <<< "$(counts default 2)"
echo "== Result"
echo "run 1: $n1 of $PER_RUN recorded, $h1 with a storage class header; run 2: $n2 of $PER_RUN, $h2; same in both runs: $same; kinds right: $kinds; srcit Intelligent-Tiering: $src; control: $ctl; settings read: $cfg_ok"
echo "sent a storage class with none set (run 1): $(awk -F'\t' 'index($2, "default/1/") == 1 && $2 !~ /srcit$/ && $4 != "-" { split($2, k, "/"); print k[3] "-" k[4] "=" $4 }' record.tsv | tr '\n' ' ')"
if [ "$n1" = "$PER_RUN" ] && [ "$n2" = "$PER_RUN" ] && [ "$same" = 1 ] && [ "$kinds" = 1 ] && [ "$src" = 1 ] && [ "$ctl" = 1 ] \
   && [ "$cfg_ok" = 1 ] && [ "$h1" -gt 0 ]; then
  emit reproduced
else
  emit not_reproduced
fi
