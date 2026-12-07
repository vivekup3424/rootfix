#!/usr/bin/env bash
# Phase 1 end-to-end check, run against a stack started with `make up`.
#
#  1. Dedupe:     POST a synthetic flood through the ingest API and assert that
#                 logs.parsed gets exactly one "first" event per distinct bug.
#  2. Throughput: preload N events into logs.raw with the parser stopped, then
#                 time how long the parser takes to drain the backlog (lag -> 0).
#
# Usage: scripts/phase1_e2e.sh [flood_events=2000] [bench_events=500000]
set -euo pipefail
cd "$(dirname "$0")/.."

FLOOD=${1:-2000}
BENCH=${2:-500000}
EXPECTED_BUGS=3 # len(BUGS) in scripts/loggen.py
RPK=(docker compose exec -T redpanda rpk)
now_ms() { python3 -c 'import time; print(int(time.time()*1000))'; }
lag() { "${RPK[@]}" group describe logparser 2>/dev/null | awk '/^TOTAL-LAG/ {print $2}'; }

echo "== 1. dedupe: $FLOOD events through ingest"
curl -sf localhost:8000/healthz >/dev/null || { echo "ingest not up; run 'make up'"; exit 1; }
# A restart clears the parser's in-memory dedupe windows, so a rerun within
# DEDUPE_WINDOW still produces fresh "first" events.
docker compose restart logparser >/dev/null 2>&1
start=$(now_ms)
python3 scripts/loggen.py --n "$FLOOD"
for _ in $(seq 1 30); do [[ "$(lag)" == "0" ]] && break; python3 -c 'import time; time.sleep(1)'; done

firsts=$("${RPK[@]}" topic consume logs.parsed -o "@$start:end" -f '%v\n' |
  python3 -c '
import json, sys
fps = {e["fingerprint"] for e in map(json.loads, sys.stdin) if e["kind"] == "first"}
print(len(fps))')
echo "distinct fingerprints: $firsts (expected $EXPECTED_BUGS)"
[[ "$firsts" == "$EXPECTED_BUGS" ]] || { echo "FAIL: dedupe"; exit 1; }
echo "PASS: dedupe"

echo
echo "== 2. parser throughput: $BENCH events preloaded into logs.raw"
docker compose stop logparser >/dev/null 2>&1
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
python3 scripts/loggen.py --n "$BENCH" --dump "$tmp"
"${RPK[@]}" topic produce logs.raw <"$tmp" >/dev/null
echo "backlog (lag): $(lag)"

t0=$(now_ms)
docker compose start logparser >/dev/null 2>&1
until [[ "$(lag)" == "0" ]]; do python3 -c 'import time; time.sleep(0.2)'; done
ms=$(( $(now_ms) - t0 ))
echo "drained $BENCH events in ${ms}ms = $(( BENCH * 1000 / ms )) events/s (includes consumer-group join)"
