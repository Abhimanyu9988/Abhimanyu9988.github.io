# Shared by check.sh, reproduce.sh and fix.sh: the clock, starting the clients, and reading what they logged.
# Sourced, never run alone. BACKEND=k8s (default) runs each client as a pod from k8s/20-pod.yaml; BACKEND=docker (check.sh)
# runs the same images and scripts as two Docker containers sharing one network namespace, so the free check runs the same steps.
export LC_ALL=C
NS=credlab
CLIENTS="py-old py-new js-old js-new"
NEW_CLIENTS="py-new js-new"
# The stand-in outage: one set of 12-minute credentials, HTTP 500 from second 60 to the end of the run.
LIFETIME=720
FAIL_AT=60
RUN_S=690             # reproduce.sh: the run ends 30 s before the credentials expire, because moto would accept them after
FIX_RUN_S=690         # fix.sh: the same window
# The real-credentials part (paid run on EKS only, report only): 15-minute credentials from sts:AssumeRole, endpoint down
# from second 60 to second 960 (a minute after they expire), real STS GetCallerIdentity calls until second 1140.
AWS_LIFETIME=900
AWS_RECOVER_AT=960
AWS_RUN_S=1140
# A warning the SDK logged: every WARNING record of the botocore.credentials logger (client.py prints the logger's name), and
# every warn line the JavaScript SDK wrote to the client logger or to console.warn (client.mjs tags the channel).
WARN_LINE='^LOG t=[0-9]+ (WARNING botocore\.credentials|WARN (client-logger|console)):'
# A failed call caused by credentials: the credential errors of botocore and of the JavaScript SDK's providers, or a service
# refusing expired credentials. Any other failed call is counted apart, as other_errors.
CRED_ERR='err=(CredentialRetrievalError|NoCredentialsError|PartialCredentialsError|CredentialsProviderError|ProviderError|RefreshWithMFAUnsupportedError)|code=(ExpiredToken|ExpiredTokenException|RequestExpired|InvalidClientTokenId)'
# The versions each flavor must have installed, checked on its VERSION line. JavaScript: client-sqs, and @aws-sdk/core and
# @aws-sdk/credential-provider-http from before the change (3.981 and 3.972) or after it (3.982 and 3.973 or later).
version_re() { case $1 in
  py-old) echo 'boto3=1\.44\.23 botocore=1\.44\.23$' ;;
  py-new) echo 'boto3=1\.45\.11 botocore=1\.45\.11$' ;;
  js-old) echo 'client-sqs=3\.1189\.0 core=3\.981\.[0-9]+ credential-provider-http=3\.972\.[0-9]+$' ;;
  js-new) echo 'client-sqs=3\.1200\.0 core=3\.9(8[2-9]|9[0-9])\.[0-9]+ credential-provider-http=3\.97[3-9]\.[0-9]+$' ;;
esac; }
BACKEND=${BACKEND:-k8s}
LAB_NAME=${LAB_NAME:-local}

start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }
measure() { echo "HERO_MEASURE: $1[$2]=$3"; }
why() { kubectl -n "$NS" get pods -o wide 2>/dev/null | cut -c1-140 | head -30; kubectl -n "$NS" get events --sort-by=.lastTimestamp 2>/dev/null | tail -8 | cut -c1-180; }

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

image_of() { case $1 in py-*) echo python:3.13-slim ;; js-*) echo node:24.24.0-slim ;; esac; }

# start_client NAME FLAVOR BATCH OTEL SOURCE LIFETIME FAIL_AT RECOVER_AT DURATION OP [ROLE_ARN]
start_client() {
  local name=$1 f=$2 batch=$3 otel=$4 src=$5 life=$6 fail_at=$7 rec=$8 dur=$9 op=${10} role=${11:-none} ep
  [ "$op" = sts ] && ep=https://sts.eu-central-1.amazonaws.com || ep=http://moto:5000
  if [ "$BACKEND" = docker ]; then
    docker volume create "$name" >/dev/null
    docker run -d --name "$name-cred" --label batch="$batch" --network credlab -v "$PWD/c/app:/app:ro" -v "$name:/shared" \
      -e SOURCE="$src" -e LIFETIME="$life" -e FAIL_AT="$fail_at" -e RECOVER_AT="$rec" -e CRED_READY=/shared/cred.ready \
      python:3.13-slim sh /app/cred.sh >/dev/null
    docker run -d --name "$name" --label batch="$batch" --network "container:$name-cred" -v "$PWD/c/app:/app:ro" -v "$name:/shared" \
      -e AWS_CONTAINER_CREDENTIALS_FULL_URI=http://127.0.0.1:8099/creds -e AWS_ENDPOINT_URL="$ep" -e AWS_REGION=eu-central-1 \
      -e CRED_READY=/shared/cred.ready -e DURATION="$dur" -e INTERVAL=10 -e OP="$op" -e OTEL="$otel" -e CLIENT="$name" \
      -e LAB_NAME="$LAB_NAME" -e npm_config_cache=/tmp/npm "$(image_of "$f")" sh /app/app.sh "$f" "$otel" >/dev/null
  else
    sed -e "s|__NAME__|$name|g" -e "s|__BATCH__|$batch|g" -e "s|__SOURCE__|$src|g" -e "s|__LIFETIME__|$life|g" \
        -e "s|__FAIL_AT__|$fail_at|g" -e "s|__RECOVER_AT__|$rec|g" -e "s|__ROLE__|$role|g" -e "s|__IMAGE__|$(image_of "$f")|g" \
        -e "s|__FLAVOR__|$f|g" -e "s|__OTEL__|$otel|g" -e "s|__ENDPOINT__|$ep|g" -e "s|__DURATION__|$dur|g" -e "s|__OP__|$op|g" \
        -e "s|__LAB__|$LAB_NAME|g" k8s/20-pod.yaml | kubectl apply -f - >/dev/null
  fi
}

logs_of() {   # NAME container (app or cred)
  if [ "$BACKEND" != docker ]; then
    kubectl -n "$NS" logs "$1" -c "$2" 2>/dev/null
  elif [ "$2" = app ]; then
    docker logs "$1" 2>&1
  else
    docker logs "$1-cred" 2>&1
  fi
}

# Waits until every client of a batch has printed DONE (or failed), at most LIMIT seconds.
wait_done() {   # batch-names-list seconds
  local names=$1 limit=$2 t0 n all; t0=$(date +%s)
  while [ $(( $(date +%s) - t0 )) -lt "$limit" ]; do
    all=1
    for n in $names; do logs_of "$n" app | grep -E '^(DONE|INSTALL FAILED)' >/dev/null || { all=0; break; }; done
    [ "$all" = 1 ] && return 0
    sleep 15
  done
  return 1
}

# save NAME: the app's and the sidecar's logs, as files in the lab directory.
save() { logs_of "$1" app > "out-$1.app"; logs_of "$1" cred > "out-$1.cred"; }

# What one client's logs show. Prints, space separated: calls before the outage, of them ok; calls in the outage (second
# FAIL_AT to the end), of them ok, failed for credentials, failed otherwise; the second of the first credential failure (-
# when none); endpoint requests in the outage; warnings in the outage; the second of the first warning (- when none).
summarize() {   # NAME fail_at
  local n=$1 f=$2
  WL="$WARN_LINE" awk -v f="$f" -v ce="$CRED_ERR" '
    FILENAME ~ /\.app$/ && /^CALL t=/ { t = substr($2, 3) + 0
      if (t < f) { pc++; if ($3 == "ok") pok++; next }
      c++; if ($3 == "ok") ok++; else if ($0 ~ ce) { e++; if (fe == "") fe = t } else oe++ }
    FILENAME ~ /\.app$/ && $0 ~ ENVIRON["WL"] { t = substr($2, 3) + 0; if (t < f) next; w++; if (fw == "") fw = t }
    FILENAME ~ /\.cred$/ && /^CRED t=/ { t = substr($2, 3) + 0; if (t >= f) cr++ }
    END { printf "%d %d %d %d %d %d %s %d %d %s\n", pc, pok, c, ok, e, oe, (fe == "" ? "-" : fe), cr, w, (fw == "" ? "-" : fw) }' "out-$n.app" "out-$n.cred"
}
first_line() { grep -m1 -E "$2" "out-$1.app" | cut -c1-260 || true; }
# The distinct warnings of a client in the outage, numbers masked, with how often each came.
distinct_warns() { grep -E "$WARN_LINE" "out-$1.app" | awk -v f="$2" '{ t = substr($2, 3) + 0; if (t >= f) print }' | cut -d' ' -f3- \
  | sed -E 's/[0-9]+(\.[0-9]+)? seconds/N seconds/g' | cut -c1-230 | sort | uniq -c | sort -rn | head -4 || true; }
version_line() { grep -m1 '^VERSION ' "out-$1.app" | cut -c9- || true; }
version_ok() {   # NAME FLAVOR -> 1 or 0
  version_line "$1" | grep -qE "$(version_re "$2")" && echo 1 || echo 0
}
