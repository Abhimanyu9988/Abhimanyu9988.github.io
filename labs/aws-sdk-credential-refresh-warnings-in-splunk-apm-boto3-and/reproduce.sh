#!/usr/bin/env bash
# BEFORE: what an app on an AWS SDK does when the container credentials endpoint fails, before and after the SDK change of
# 14 Dec 2026. Since then every AWS SDK keeps signing with cached credentials when a refresh fails and logs a warning
# instead of raising, until they expire (AWS: "Recoverable refresh failures appear there instead of as client-side errors").
#  1. moto 5.2.7 in a pod as the SQS endpoint, and four clients, each a pod with its own credentials sidecar on
#     127.0.0.1:8099 (AWS_CONTAINER_CREDENTIALS_FULL_URI, the provider an ECS task role uses): boto3 1.44.23 and 1.45.11,
#     AWS SDK for JavaScript v3 3.1189.0 and 3.1200.0. Runs r1 and r2 at the same time, 8 pods.
#  2. Each sidecar serves one set of credentials that expire 720 s after it starts, and answers HTTP 500 from second 60. Each
#     app sends one SQS message every 10 s until second 690. Per client and run, from the logs: how long before expiry the
#     app's first call failed for credentials, how many did, how often the SDK called the endpoint, and its warnings (raw).
#  3. Paid run on EKS only, report only: the same four clients with real 15-minute credentials from sts:AssumeRole (the
#     sidecar serves them, down from second 60 to 960), calling real STS until second 1140. fix.sh reads them at its end.
#     Every entity must have the intended versions and only ok calls before the outage (the sidecar starts once moto answers).
# Reproduced when, in both runs, boto3 1.44.23's app had calls fail for credentials, and each new SDK's app had none and
# logged at least one warning: an alarm on application errors sees boto3 1.44.23's outage, and the new SDKs report theirs
# in the log. JavaScript 3.1189.0 is reported, not decided on.
set -uo pipefail
cd "$(dirname "$0")"
. ./lib.sh

start_clock 945 not_reproduced

aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)" --region "$AWS_REGION" >/dev/null || fail "could not write kubeconfig"
for v in SPLUNK_REALM SPLUNK_ACCESS_TOKEN SPLUNK_API_TOKEN; do [ -n "${!v:-}" ] || fail "$v is not set"; done

echo "== Waiting for the node"
wait_nodes "$(cap 300 720)"

echo "== moto and the client scripts"
for m in 05-moto 10-app 11-sidecar 12-hook; do kubectl apply -f "k8s/$m.yaml" >/dev/null || fail "could not apply k8s/$m.yaml"; done
kubectl -n "$NS" create secret generic splunk --from-literal=realm="$SPLUNK_REALM" --from-literal=token="$SPLUNK_ACCESS_TOKEN" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null || fail "could not store the Splunk settings"

# The real-credentials part needs a node with an AWS role, so it runs on EKS and not in the rehearsal.
AWS_PART=0
if [ "$(kubectl get nodes -o jsonpath='{.items[0].spec.providerID}' 2>/dev/null | cut -c1-6)" = "aws://" ]; then
  ROLE=$(terraform output -raw cred_role_arn 2>/dev/null)
  if [ -n "$ROLE" ]; then
    AWS_PART=1
    for c in $CLIENTS; do start_client "$c-aws" "$c" aws 0 sts "$AWS_LIFETIME" "$FAIL_AT" "$AWS_RECOVER_AT" "$AWS_RUN_S" sts "$ROLE"; done
    echo "real-credentials part started (report only, read by fix.sh): ${CLIENTS// /-aws, }-aws"
  fi
fi
[ "$AWS_PART" = 1 ] || echo "real-credentials part not started: no EKS node role here (it runs in the paid run only)"
echo "$AWS_PART" > aws-part.txt

echo "== The outage, runs r1 and r2 at once"
NAMES=""
for r in 1 2; do for c in $CLIENTS; do
  start_client "$c-r$r" "$c" repro 0 fake "$LIFETIME" "$FAIL_AT" 0 "$RUN_S" sqs; NAMES="$NAMES $c-r$r"
done; done
# The clients install while moto starts; a call before moto answers is before the outage and not counted.
kubectl -n "$NS" rollout status deploy/moto --timeout="$(cap 300 700)s" >/dev/null || { why; fail "moto did not start"; }
wait_done "$NAMES" "$(cap 870 40)" || { why; echo "not every client finished in time"; }

echo "== Per client and run (outage from second $FAIL_AT; credentials expire at second $LIFETIME; calls until second $RUN_S)"
echo "Calls are 10 s apart, so the seconds of a failed call or a warning are accurate to about 10 s; the endpoint requests are exact."
ok=1
for r in 1 2; do for c in $CLIENTS; do
  n="$c-r$r"; save "$n"
  read -r pc pok calls good errs other fe creds warns fw <<< "$(summarize "$n" "$FAIL_AT")"
  v=$(version_ok "$n" "$c")
  bex=$([ "$fe" = - ] && echo 0 || echo $(( LIFETIME - fe ))); wex=$([ "$fw" = - ] && echo 0 || echo $(( LIFETIME - fw )))
  echo "$n: $(version_line "$n") (as expected: $v)"
  echo "  before the outage: $pok of $pc calls ok. In the outage: $calls calls, $good ok, $errs failed for credentials (first at second $fe, ${bex}s before expiry), $other failed otherwise"
  echo "  endpoint called $creds times in the outage, at seconds: $(awk -v f="$FAIL_AT" '/^CRED t=/ { t = substr($2, 3) + 0; if (t >= f) printf "%d ", t }' "out-$n.cred" | cut -c1-180)"
  echo "  $warns warnings in the outage (first at second $fw, ${wex}s before expiry); distinct, numbers masked:"
  distinct_warns "$n" "$FAIL_AT" | sed 's/^/    /'
  l=$(first_line "$n" '^CALL t=[0-9]+ err='); [ -n "$l" ] && echo "  first failed call: $l"
  l=$(first_line "$n" "$WARN_LINE"); [ -n "$l" ] && echo "  first warning, raw: $l"
  valid=1
  [ "$pc" -ge 5 ] && [ "$pok" = "$pc" ] || { echo "  INVALID: a call before the outage failed or too few were made"; valid=0; }
  [ "$calls" -ge 55 ] || { echo "  INVALID: too few calls in the outage"; valid=0; }
  [ "$v" = 1 ] || { echo "  INVALID: not the intended SDK versions"; valid=0; }
  measure version_ok "$n" "$v"; measure first_error_before_expiry_s "$n" "$bex"; measure app_errors "$n" "$errs"
  measure cred_calls "$n" "$creds"; measure refresh_warn "$n" "$warns"; measure first_warn_before_expiry_s "$n" "$wex"
  [ "$valid" = 1 ] || ok=0
  case $c in
    py-old) [ "$errs" -ge 1 ] || ok=0 ;;
    *-new) [ "$errs" = 0 ] && [ "$warns" -ge 1 ] || ok=0 ;;
  esac
done; done
echo "js-old (JavaScript 3.1189.0) is reported, not decided on."

[ "$ok" = 1 ] && emit reproduced || emit not_reproduced
