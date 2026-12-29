#!/usr/bin/env bash
# AFTER: each tool's own storage class setting, and how to see the class each write sent in Splunk APM.
#  1. The same six tools and requests as reproduce.sh, runs 1 and 2, now with each tool's setting set to INTELLIGENT_TIERING:
#     aws s3 cp --storage-class, boto3 ExtraArgs={"StorageClass": ...}, JavaScript StorageClass on PutObjectCommand,
#     lib-storage Upload and CopyObjectCommand, rclone --s3-storage-class, s3cmd --storage-class, Terraform storage_class.
#     sc_explicit is 1 when the creating request carried x-amz-storage-class: INTELLIGENT_TIERING.
#  2. OpenTelemetry: boto3 with the botocore instrumentation and a before-send handler that copies the x-amz-storage-class
#     header boto3 actually sends onto that call's span (aws.s3.storage_class, "none" when it sends none). Per run, put,
#     multipart and copy, with no storage class (unset) and with INTELLIGENT_TIERING (it), each its own trace, straight to
#     Splunk Observability Cloud over OTLP. Each PutObject, CreateMultipartUpload or CopyObject span is read back from
#     Splunk APM by trace ID. span_sc: the attribute is what the call asked for. span_vs_record: the attribute equals the
#     header moto recorded for the same object key in the same run, so the span shows what went on the wire.
# Fixed when all 42 requests carry INTELLIGENT_TIERING and all 12 spans pass both checks.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 820 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done
kubectl -n "$NS" wait pod -l app=tool --for=condition=Ready --timeout="$(cap 120 600)s" >/dev/null || { why; fail "the tools are not running"; }

echo "== 1. Every tool with its own storage class setting set to INTELLIGENT_TIERING, runs 1 and 2"
for run in 1 2; do
  for t in $TOOLS; do run_tool "$t" explicit "$run"; done
done
echo "creating requests recorded so far: $(record)"
it=0
for run in 1 2; do for t in $TOOLS; do for o in $(ops_of "$t"); do
  h=$(header_of explicit "$run" "$t" "$o"); e=$(ent "$t" "$o" "$run")
  [ -n "$h" ] || { echo "  $e: no request recorded"; continue; }
  v=$([ "$h" = INTELLIGENT_TIERING ] && echo 1 || echo 0)
  echo "  $e $(field_of explicit "$run" "$t" "$o" 3) $h ok=$v"
  measure sc_explicit "$e" "$v"
  it=$(( it + v ))
done; done; done
read -r n1 h1 <<< "$(counts explicit 1)"; read -r n2 h2 <<< "$(counts explicit 2)"
echo "run 1: $n1 of $PER_RUN recorded; run 2: $n2 of $PER_RUN; requests carrying INTELLIGENT_TIERING: $it of $(( 2 * PER_RUN ))"

echo "== 2. Splunk APM: the class each write sent, on its span"
for run in r1 r2; do
  kubectl -n "$NS" exec otel -- timeout "$(cap 120 260)" sh /tools/tool.sh otel - "$run" > "otel-$run.txt" 2>&1
  grep -cE '^TRACE' "otel-$run.txt" | sed "s/^/  $run traced uploads: /"
  grep -E 'rror|Failed' "otel-$run.txt" | head -3 | cut -c1-160
done
record >/dev/null
spans_ok=1
for run in r1 r2; do
  wait_spans "$(cap 240 40)" "$run" || echo "  $run: not every span came back from Splunk APM in time"
  while IFS=$'\t' read -r key tid spans hits attr; do
    m=$(cut -d/ -f3 <<< "$key"); o=$(cut -d/ -f4 <<< "$key")
    want=$([ "$m" = it ] && echo INTELLIGENT_TIERING || echo none)
    rec=$(awk -F'\t' -v k="$key" '$2 == k { print $4; exit }' record.tsv); [ "$rec" = - ] && rec=none
    a=$([ "$hits" -ge 1 ] && [ "$attr" = "$want" ] && echo 1 || echo 0)
    b=$([ "$hits" -ge 1 ] && [ -n "$rec" ] && [ "$attr" = "$rec" ] && echo 1 || echo 0)
    e="$m-${o/multipart/mpu}-$run"; e=${e/-copy-/-cp-}
    echo "  $e trace ${tid:0:12} spans=$spans aws.s3.storage_class=$attr moto=${rec:-none recorded} asked=$a matches=$b"
    measure span_sc "$e" "$a"
    measure span_vs_record "$e" "$b"
    [ "$a" = 1 ] && [ "$b" = 1 ] || spans_ok=0
  done < "splunk-$run.tsv"
  [ "$(wc -l < "splunk-$run.tsv" | tr -d ' ')" = 6 ] || spans_ok=0
done

echo "== Result"
echo "explicit: $n1 + $n2 of $(( 2 * PER_RUN )) recorded, $it with INTELLIGENT_TIERING; Splunk APM spans right and matching the record: $spans_ok"
if [ "$n1" = "$PER_RUN" ] && [ "$n2" = "$PER_RUN" ] && [ "$it" = $(( 2 * PER_RUN )) ] && [ "$spans_ok" = 1 ]; then
  emit fixed
else
  emit not_fixed
fi
