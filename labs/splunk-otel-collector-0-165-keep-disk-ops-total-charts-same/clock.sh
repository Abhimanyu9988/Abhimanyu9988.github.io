# The proven Prometheus lab's generic helpers and chat lab 261's interval readers: the run's clock, the result line, and why something failed.
# Sourced by lib.sh, never run alone.
seconds_of() { awk '{v = $1; if (v ~ /ms$/) {sub(/ms$/, "", v); print v / 1000} else if (v ~ /m$/) {sub(/m$/, "", v); print v * 60}
                     else if (v ~ /h$/) {sub(/h$/, "", v); print v * 3600} else {sub(/s$/, "", v); print v + 0}}' <<<"$1"; }
interval_of() {   # rendered config file, receiver name: its collection_interval as written ("" if none)
  awk -v r="$2:" '$1 == r && !/^ *-/ {f = 1; next} f && /^  [a-z]/ && $1 != "collection_interval:" {f = 0} f && $1 == "collection_interval:" {print $2; exit}' "$1" | tr -d '"'
}

start_clock() {   # seconds allowed, the result to print on failure. Every wait is capped so a result always prints.
  START=$(date +%s); LIMIT=$1; FAILED=$2; HERO_DONE=0
  trap '[ "$HERO_DONE" = 1 ] || { HERO_DONE=1; echo "HERO_RESULT: $FAILED"; }' EXIT
}
remaining() { echo $(( START + LIMIT - $(date +%s) )); }
cap() { local want=$1 reserve=$2 r; r=$(( $(remaining) - reserve )); [ "$r" -lt 5 ] && r=5; [ "$want" -lt "$r" ] && echo "$want" || echo "$r"; }
emit() { HERO_DONE=1; echo "HERO_RESULT: $1"; }
fail() { echo "FAIL: $*"; [ "$HERO_DONE" = 1 ] || emit "$FAILED"; exit 0; }

why() { kubectl -n demo get pods -o wide | tail -4; kubectl -n demo get events --sort-by=.lastTimestamp | tail -6 | cut -c1-180; }
why_agent() { kubectl -n splunk get pods -o wide | tail -6; kubectl -n splunk logs daemonset/splunk-otel-collector-agent --tail=15 2>&1 | cut -c1-220; }
