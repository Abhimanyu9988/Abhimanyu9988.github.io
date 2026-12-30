# Shared by check.sh, reproduce.sh and fix.sh: the clock, starting and invoking functions, and reading their answers.
# Sourced, never run alone. BACKEND=k8s (default) runs each function as a pod from k8s/20-pod.yaml; BACKEND=docker (check.sh)
# runs the same image, handler and install.sh as Docker containers, so the free check runs the same steps.
export LC_ALL=C
NS=lambdalab
RUNTIMES="22 24 26"
HANDLERS="async callback async3 done"
# A callback deprecation warning: any log line naming callbacks with WARN, deprecat, removed or support, except the error lines
# of a refused handler and their stack lines (those are counted by its answer). The first such line of each function is kept.
CB_ANY='callback'
CB_WORDS='warn|deprecat|removed|support'
CB_NOT='ERROR|Runtime\.CallbackHandlerDeprecated|errorType|^[[:space:]]+at '
TIMEOUT_LINE='Task timed out after 3.00 seconds'
OTEL_REQ="--require /var/task/otel.js"
OTEL_HOOK="--import /var/task/register.mjs --require /var/task/otel.js"
BACKEND=${BACKEND:-k8s}
LAB_NAME=${LAB_NAME:-local}
INVOKE_URL=http://127.0.0.1:8080/2015-03-31/functions/function/invocations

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

new_hex() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }

# fn_start NAME RUNTIME MODULE.HANDLER MODE NODE_OPTIONS BATCH [TIMEOUT]: one function on AWS's base image for that runtime.
# MODE otel installs the OpenTelemetry packages (install.sh in k8s/10-fn.yaml).
fn_start() {
  local name=$1 v=$2 handler=$3 mode=$4 opts=$5 batch=$6 to=${7:-30} image="public.ecr.aws/lambda/nodejs:$2"
  if [ "$BACKEND" = docker ]; then
    docker volume create "$name" >/dev/null
    # DEPS_ARGS: extra docker run arguments for the install step only (empty on the GitHub runner).
    docker run --rm ${DEPS_ARGS:-} -v "$PWD/c/fn:/fn:ro" -v "$name:/var/task" -e npm_config_cache=/tmp/npm --entrypoint sh \
      "$image" /fn/install.sh /var/task "$mode" > "c/$name.install" 2>&1 || { tail -5 "c/$name.install"; return 1; }
    docker run -d --name "$name" --label batch="$batch" --network lambdalab -e AWS_LAMBDA_FUNCTION_NAME="$name" \
      -e AWS_LAMBDA_FUNCTION_TIMEOUT="$to" -e NODE_OPTIONS="$opts" -e LAB_NAME="$LAB_NAME" -v "$name:/var/task" "$image" "$handler" >/dev/null
  else
    sed -e "s|__NAME__|$name|g" -e "s|__IMAGE__|$image|g" -e "s|__MODE__|$mode|g" -e "s|__HANDLER__|$handler|g" \
        -e "s|__TIMEOUT__|$to|g" -e "s|__NODEOPTS__|$opts|g" -e "s|__LAB__|$LAB_NAME|g" -e "s|__BATCH__|$batch|g" k8s/20-pod.yaml \
      | kubectl apply -f - >/dev/null
  fi
}

# Waits until every function of a batch listens on port 8080.
fn_ready() {   # batch seconds
  if [ "$BACKEND" = docker ]; then
    local n c ok t0; t0=$(date +%s)
    for n in $(docker ps -q --filter "label=batch=$1"); do
      ok=0
      while [ $(( $(date +%s) - t0 )) -lt "$2" ]; do
        c=$(docker exec "$n" curl -s -o /dev/null -m 3 -w '%{http_code}' http://127.0.0.1:8080/ 2>/dev/null)
        [ -n "$c" ] && [ "$c" != 000 ] && { ok=1; break; }
        sleep 1
      done
      [ "$ok" = 1 ] || return 1
    done
  else
    kubectl -n "$NS" wait pod -l batch="$1" --for=condition=Ready --timeout="$2s" >/dev/null
  fi
}
# fn_ready, and prints how long the batch took to start (image pulls and npm install included).
batch_ready() {   # batch seconds
  local t0 rc; t0=$(date +%s)
  fn_ready "$1" "$2"; rc=$?
  echo "  $1: ready after $(( $(date +%s) - t0 ))s"
  return $rc
}

fn_exec() { if [ "$BACKEND" = docker ]; then docker exec "$1" sh -c "$2"; else kubectl -n "$NS" exec "$1" -c fn -- sh -c "$2"; fi; }
fn_logs() { if [ "$BACKEND" = docker ]; then docker logs "$1" 2>&1; else kubectl -n "$NS" logs "$1" -c fn 2>/dev/null; fi; }
fn_install_log() { if [ "$BACKEND" = docker ]; then cat "c/$1.install"; else kubectl -n "$NS" logs "$1" -c code 2>/dev/null; fi; }
fn_stop() {   # batch
  if [ "$BACKEND" = docker ]; then
    local ids; ids=$(docker ps -aq --filter "label=batch=$1")
    [ -n "$ids" ] && docker rm -f $ids >/dev/null 2>&1
  else
    kubectl -n "$NS" delete pod -l batch="$1" --wait=false >/dev/null 2>&1
  fi
  return 0
}

# One invocation with a traceparent in event.headers. Writes the HTTP code and body to out/NAME.txt (code on line 1).
fn_invoke() {   # name trace_id
  local p; p="{\"headers\":{\"traceparent\":\"00-$2-$(new_hex 8)-01\"}}"
  fn_exec "$1" "c=\$(curl -s -m 30 -o /tmp/out -w '%{http_code}' -X POST -d '$p' $INVOKE_URL); echo \"\$c\"; cat /tmp/out" > "out/$1.txt" 2>&1
}
http_of() { head -1 "out/$1.txt"; }
body_of() { tail -n +2 "out/$1.txt"; }

# The answer as a number: 0 the handler's own 200 answer, 1 Runtime.CallbackHandlerDeprecated, 2 "context.done is not a
# function", 3 anything else.
code_of() {   # name handler
  local b; b=$(body_of "$1")
  if [ "$b" = "{\"statusCode\":200,\"body\":\"$2 ok\"}" ]; then echo 0
  elif grep -q 'Runtime.CallbackHandlerDeprecated' <<< "$b"; then echo 1
  elif grep -q 'context.done is not a function' <<< "$b"; then echo 2
  else echo 3; fi
}
warn_lines() { fn_logs "$1" | grep -i "$CB_ANY" | grep -iE "$CB_WORDS" | grep -vE "$CB_NOT" || true; }
warns_of() { warn_lines "$1" | grep -c . || true; }
first_warn() { warn_lines "$1" | head -1 | sed -e 's/^[^\t]*\t[^\t]*\t//' -e 's/\t/ /g' | cut -c1-110; }
# The error as the function returned it: errorType: errorMessage (first 120 characters), or "-" when it answered.
err_of() {
  local b; b=$(body_of "$1" | tr -d '\n\t')
  if grep -q '"errorType"' <<< "$b"; then
    printf '%s: %s' "$(sed -n 's/.*"errorType":"\([^"]*\)".*/\1/p' <<< "$b")" "$(sed -n 's/.*"errorMessage":"\([^"]*\)".*/\1/p' <<< "$b" | cut -c1-120)"
  elif [ "$(head -c 1 <<< "$b")" = "{" ]; then echo -; else cut -c1-120 <<< "$b"; fi
}
# The answer in a few words: the error type, or the body's own text.
short() {
  local b; b=$(body_of "$1" | tr -d '\n')
  if grep -q '"errorType"' <<< "$b"; then sed -n 's/.*"errorType":"\([^"]*\)".*/\1/p' <<< "$b" | cut -c1-60
  else sed -e 's/^{"statusCode":200,"body":"\(.*\)"}$/200 \1/' <<< "$b" | cut -c1-60; fi
}

# One batch of handler functions: start all, wait, invoke each once, save rows "kind run runtime handler http code warns
# error first_warning" to results.tsv, stop all. Every function is a fresh process, so every invocation is a cold start.
run_handlers() {   # kind (plain: index.js, fixed: fixed.js) run
  local kind=$1 run=$2 v h n mod b="$1-r$2"
  mod=$([ "$kind" = fixed ] && echo fixed || echo index)
  for v in $RUNTIMES; do for h in $HANDLERS; do
    fn_start "${kind:0:1}-$v-$h-r$run" "$v" "$mod.${h}Handler" plain "" "$b" || fail "could not start ${kind:0:1}-$v-$h-r$run"
  done; done
  batch_ready "$b" "$(cap 300 240)" || { why; fail "the $b functions did not start"; }
  for v in $RUNTIMES; do for h in $HANDLERS; do
    n="${kind:0:1}-$v-$h-r$run"
    fn_invoke "$n" "$(new_hex 16)"
    sleep 1
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$kind" "$run" "$v" "$h" "$(http_of "$n")" "$(code_of "$n" "$h")" "$(warns_of "$n")" \
      "$(err_of "$n")" "$(first_warn "$n")" >> results.tsv
    if [ "${VERBOSE:-0}" = 1 ]; then echo "  $n: HTTP $(http_of "$n") $(short "$n")"; fi
  done; done
  if [ "$run" = 1 ]; then for v in $RUNTIMES; do
    echo "  nodejs$v.x image: node $(fn_exec "${kind:0:1}-$v-async-r1" 'node -p process.versions.node' 2>/dev/null), runtime $(fn_exec "${kind:0:1}-$v-async-r1" 'sed -n s/^VERSION=//p /var/runtime/runtime-release' 2>/dev/null)"
  done; fi
  if [ "$run" = 1 ] && [ "$kind" = plain ]; then
    echo "  nodejs24.x callback, full message: $(body_of p-24-callback-r1 | sed -n 's/.*"errorMessage":"\([^"]*\)".*/\1/p' | cut -c1-240)"
    echo "  nodejs22.x callback, full warning: $(warn_lines p-22-callback-r1 | head -1 | sed 's/.*\(WARN: .*\)/\1/' | cut -c1-240)"
  fi
  fn_stop "$b"
}
row() { awk -F'\t' -v k="$1" -v r="$2" -v v="$3" -v h="$4" '$1 == k && $2 == r && $3 == v && $4 == h { print; exit }' results.tsv; }
code_at() { row "$@" | cut -f6; }
warn_at() { row "$@" | cut -f7; }
err_at() { row "$@" | cut -f8; }
wline_at() { row "$@" | cut -f9; }

# Lambda's default 3-second timeout, for the Short: a handler that waits 5 seconds, on nodejs24.x with a 3-second timeout.
# TIMEOUT_SEEN is 1 when the emulator's answer is "Task timed out after 3.00 seconds". Report only, not part of the result.
run_timeout() {   # run
  local n="t-24-slow-r$1"
  fn_start "$n" 24 index.slowHandler plain "" "slow-r$1" 3 || fail "could not start $n"
  fn_ready "slow-r$1" "$(cap 180 400)" || { why; fail "$n did not start"; }
  fn_invoke "$n" "$(new_hex 16)"; sleep 2
  echo "  $n: HTTP $(http_of "$n") $(short "$n")"
  fn_logs "$n" | grep -E 'Reset initiated|^REPORT' | head -2 | cut -c1-100 | sed 's/^/    log: /' || true
  TIMEOUT_SEEN=$(body_of "$n" | grep -c "$TIMEOUT_LINE" || true)
  fn_stop "slow-r$1"
}

# One batch of instrumented functions (the async handler, OpenTelemetry loaded with OPTS), one per runtime. Saves rows
# "otel run runtime mode http code warns trace_id invoked_at otel_loaded handler_patched NODE_OPTIONS" to otel.tsv:
# otel_loaded counts otel.js's load line in the log (2 with --import: Node.js also runs --require in the loader hook's thread), handler_patched the instrumentation's "patch handler function" lines,
# and NODE_OPTIONS is read back from inside the container. Spans are read later (Splunk APM, or the log in check.sh).
run_otel() {   # mode (req: --require only, hook: with the ESM loader hook) run
  local mode=$1 run=$2 v n t opts b="otel-$1-r$2"
  opts=$([ "$mode" = hook ] && echo "$OTEL_HOOK" || echo "$OTEL_REQ")
  for v in $RUNTIMES; do fn_start "o-$v-$mode-r$run" "$v" index.asyncHandler otel "$opts" "$b" || fail "could not install o-$v-$mode-r$run"; done
  batch_ready "$b" "$(cap 360 400)" || { why; for v in $RUNTIMES; do fn_install_log "o-$v-$mode-r$run" | tail -3; done; fail "the $b functions did not start"; }
  if [ "$run" = 1 ]; then echo "  installed: $(fn_install_log "o-24-$mode-r$run" | tr '\n' ' ' | cut -c1-120)"; fi
  for v in $RUNTIMES; do
    n="o-$v-$mode-r$run"; t=$(new_hex 16)
    fn_invoke "$n" "$t"
    sleep 2
    printf 'otel\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$run" "$v" "$mode" "$(http_of "$n")" "$(code_of "$n" async)" "$(warns_of "$n")" "$t" \
      "$(date +%s)" "$(fn_logs "$n" | grep -c '^otel.js loaded' || true)" "$(fn_logs "$n" | grep -c 'otel diag: patch handler function' || true)" \
      "$(fn_exec "$n" 'echo "$NODE_OPTIONS"' 2>/dev/null | tr '\t' ' ')" >> otel.tsv
    if [ "${VERBOSE:-0}" = 1 ]; then echo "  $n: HTTP $(http_of "$n") $(short "$n") trace ${t:0:12}"; fi
    if [ "$BACKEND" = docker ]; then fn_logs "$n" > "out/$n.log"; fi
  done
  if [ "$run" = 1 ] && [ "$mode" = req ]; then   # how each runtime's own code loads the handler file
    for v in $RUNTIMES; do
      echo "  nodejs$v.x /var/runtime/index.mjs: $(fn_exec "o-$v-req-r1" "grep -nE 'await import\\(path|_tryRequireFile\\(lambdaStylePath, \".js\"\\)|return cjsRequire\\(resolvedPath' /var/runtime/index.mjs" 2>/dev/null | sed 's/^ *//' | tr '\n' '|' | tr -s ' ' | cut -c1-200)"
    done
  fi
  [ "$BACKEND" = docker ] || fn_stop "$b"
}
otel_row() { awk -F'\t' -v r="$1" -v v="$2" -v m="$3" '$2 == r && $3 == v && $4 == m { print; exit }' otel.tsv; }

# check.sh only: the function's own span for a trace, from the console exporter's output in its log, in the same shape as
# fn_span in splunk.sh: "spans fn_spans process.runtime.version faas.coldstart".
log_span() {   # trace_id function_name
  local f="out/$2.log" s r c
  s=$(grep -c "^  traceId: '$1'" "$f" || true)
  r=$(sed -n "s/.*'process.runtime.version': '\([0-9.]*\)'.*/\1/p" "$f" | head -1)
  c=$(sed -n "s/.*'faas.coldstart': \([a-z]*\).*/\1/p" "$f" | head -1)
  printf '%s\t%s\t%s\t%s\n' "$s" "$s" "${r:--}" "${c:--}"
}
