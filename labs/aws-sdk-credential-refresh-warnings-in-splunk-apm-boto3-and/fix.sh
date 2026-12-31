#!/usr/bin/env bash
# AFTER: keep the outage visible on the new SDKs. They report a recoverable refresh failure in their log by design, so the
# fix watches that log: otelhook.py (boto3 1.45.11) and otelhook.mjs (JavaScript v3 3.1200.0) turn every warning the SDK
# writes into an OpenTelemetry error span named aws.credentials.refresh_failed, sent straight to Splunk Observability Cloud.
#  1. The same outage and window as reproduce.sh (12-minute credentials, HTTP 500 from second 60, calls until second 690),
#     the two new SDKs with the hook, runs r1 and r2 at once. While they run, the first span of each is looked up in Splunk
#     APM every 10 s: signal_visible_s is the seconds from that span's time to the first read that returns it.
#  2. After the run, every span the hooks printed is read back by trace ID (up to 300 s): fix_spans, and fix_match when
#     Splunk APM holds one error span per warning the app logged.
#  3. The real-credentials part reproduce.sh started on EKS (report only): what each SDK's app got from real STS before
#     and after its cached credentials expired, and when it recovered once the endpoint answered again.
# Fixed when, in both runs, both new SDKs' apps had no call fail for credentials, every warning has its span in Splunk APM,
# and each first span became readable during the run.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh
. ./splunk.sh

start_clock 945 not_fixed

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done
kubectl -n "$NS" rollout status deploy/moto --timeout="$(cap 120 800)s" >/dev/null || { why; fail "moto is not running"; }

echo "== The new SDKs with the warning-to-span hook, runs r1 and r2 at once"
NAMES=""
for r in 1 2; do for c in $NEW_CLIENTS; do
  start_client "$c-fix-r$r" "$c" fix 1 fake "$LIFETIME" "$FAIL_AT" 0 "$FIX_RUN_S" sqs; NAMES="$NAMES $c-fix-r$r"
done; done
# While they run: each client's first span, looked up in Splunk APM until it is there.
declare -A SEEN
deadline=$(( $(date +%s) + $(cap 840 100) )); all=0    # fixed once, so the wait doesn't shrink as the clock runs
while [ "$(date +%s)" -lt "$deadline" ]; do
  all=1
  for n in $NAMES; do
    logs_of "$n" app | grep -E '^(DONE|INSTALL FAILED)' >/dev/null || all=0
    [ -n "${SEEN[$n]:-}" ] && continue
    first=$(logs_of "$n" app | grep -m1 -E '^TRACE t=[0-9]+ epoch=[0-9]+ trace_id=[0-9a-f]{32}$' || true)
    [ -n "$first" ] || continue
    ep=$(sed 's/.* epoch=\([0-9]*\) .*/\1/' <<< "$first"); tid=${first##*trace_id=}
    if [ "$(cut -f1 <<< "$(refresh_span "$tid")")" -ge 1 ] 2>/dev/null; then
      SEEN[$n]=$(( $(date +%s) - ep )); echo "  $n: first span $tid readable in Splunk APM ${SEEN[$n]}s after it was made"
    fi
  done
  [ "$all" = 1 ] && break
  sleep 10
done
[ "$all" = 1 ] || { why; echo "not every client finished in time"; }

: > traces.tsv
for r in 1 2; do for c in $NEW_CLIENTS; do
  n="$c-fix-r$r"; save "$n"
  # Only spans made in the outage, the window the warnings are counted in.
  sed -n "s/^TRACE t=\([0-9]*\) epoch=[0-9]* trace_id=\([0-9a-f]\{32\}\)$/$n\t\1\t\2/p" "out-$n.app" | awk -F'\t' -v f="$FAIL_AT" '$2 >= f' >> traces.tsv
done; done
echo "spans the hooks made: $(wc -l < traces.tsv | tr -d ' ')"
wait_spans "$(cap 300 60)"

echo "== Per client and run (outage from second $FAIL_AT; calls until second $FIX_RUN_S)"
ok=1
for r in 1 2; do for c in $NEW_CLIENTS; do
  n="$c-fix-r$r"
  read -r pc pok calls good errs other fe creds warns fw <<< "$(summarize "$n" "$FAIL_AT")"
  made=$(awk -F'\t' -v n="$n" '$1 == n' traces.tsv | wc -l | tr -d ' ')
  found=$(awk -F'\t' -v n="$n" '$1 == n && $4 >= 1' spans.tsv | wc -l | tr -d ' ')
  echo "$n: $(version_line "$n"); before the outage $pok of $pc calls ok; in the outage $calls calls, $errs failed for credentials, $other otherwise"
  echo "  $warns warnings logged, $made spans made, $found found in Splunk APM"
  awk -F'\t' -v n="$n" '$1 == n { printf "  trace %s (second %s): %s error spans named aws.credentials.refresh_failed, otel.status_code %s\n", $3, $2, $4, $5 }' spans.tsv
  [ "$pc" -ge 5 ] && [ "$pok" = "$pc" ] && [ "$calls" -ge 55 ] && [ "$(version_ok "$n" "$c")" = 1 ] || { echo "  INVALID: versions, calls before the outage, or too few calls"; ok=0; }
  match=$([ "$found" = "$warns" ] && [ "$made" = "$warns" ] && echo 1 || echo 0)
  measure fix_app_errors "$n" "$errs"; measure fix_spans "$n" "$found"; measure fix_match "$n" "$match"
  if [ -n "${SEEN[$n]:-}" ]; then measure signal_visible_s "$n" "${SEEN[$n]}"; else echo "  the first span was not readable during the run"; ok=0; fi
  [ "$errs" = 0 ] && [ "$found" -ge 1 ] && [ "$match" = 1 ] || ok=0
done; done

echo "== Real credentials from sts:AssumeRole, real STS calls (report only)"
if [ "$(cat aws-part.txt 2>/dev/null)" = 1 ]; then
  A=""; for c in $CLIENTS; do A="$A $c-aws"; done
  wait_done "$A" "$(cap 600 20)" || echo "not every real-credentials client finished in time"
  for c in $CLIENTS; do
    n="$c-aws"; save "$n"
    echo "  $n: $(version_line "$n"); $(grep -m1 -E '^(SERVING|assume_role)' "out-$n.cred")"
    awk -v n="$n" -v rec="$AWS_RECOVER_AT" '/^CALL t=/ { t = substr($2, 3) + 0; s = ($3 == "ok") ? "ok" : $3 " " $4
        if (s != last) { printf "    from second %d: %s\n", t, s; last = s }
        if (t >= rec && $3 == "ok" && back == "") back = t }
      END { printf "    back to ok at second %s (endpoint answering again from second %d)\n", (back == "" ? "never" : back), rec }' "out-$n.app"
    echo "    endpoint called $(grep -c '^CRED t=' "out-$n.cred") times, $(grep -cE "$WARN_LINE" "out-$n.app") warnings"
    first_line "$n" '^CALL t=[0-9]+ err=' | sed 's/^/    first failed call: /'
  done
else
  echo "  not run here (it needs the EKS node role, so only the paid run has it)"
fi

[ "$ok" = 1 ] && emit fixed || emit not_fixed
