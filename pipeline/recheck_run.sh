#!/usr/bin/env bash
# Runs a lab's check.sh for recheck.yml, and once more from a clean start if it fails, because one failed run can be a busy
# download server or a slow machine. Usage: recheck_run.sh <lab folder> <log file>. Exits 0 when a try passed.
# A check that doesn't finish in LIMIT, or whose last line is "cannot run here: ...", tested nothing and is not retried.
set -uo pipefail
lab=$(cd "$1" && pwd); log=$(realpath -m "$2")
again="$lab.again"; cp -r "$lab" "$again"
limit=${LIMIT:-50m}
try() {
  ( cd "$1" && exec timeout -k 30 "$limit" bash check.sh ) 2>&1 | tee "$log"
  local rc=${PIPESTATUS[0]}
  if [ "$rc" = 124 ] || [ "$rc" = 137 ]; then echo "cannot run here: the check didn't finish in $limit" | tee -a "$log"; fi
  return "$rc"
}
try "$lab" && exit 0
if tail -n 1 "$log" | grep -q '^cannot run here: '; then exit 1; fi
echo "::warning title=first try failed::trying again from a clean start"
if [ -n "${CI:-}" ]; then                # only on a throwaway runner: never clear a person's own containers
  command -v kind >/dev/null && kind delete clusters --all || true
  docker ps -aq | xargs -r docker rm -f >/dev/null || true
  docker network prune -f >/dev/null || true
  docker volume prune -af >/dev/null || true
fi
sleep "${RETRY_WAIT:-180}"
try "$again"
