#!/usr/bin/env python3
"""Phase 2 end-to-end check, against a stack started with `make up`.

For each injected bug: run the shop with INGEST_URL pointed at the ingest API,
drive traffic, and assert that logs.parsed receives exactly one "first"
fingerprint per expected symptom (bug.json), with the key frame in app code.

Usage: scripts/phase2_e2e.py [-n 200] [BUG...]
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import shop  # noqa: E402

RPK = ["docker", "compose", "exec", "-T", "redpanda", "rpk"]


def lag() -> str:
    out = subprocess.run(RPK + ["group", "describe", "logparser"], cwd=ROOT, capture_output=True, text=True).stdout
    return next((l.split()[1] for l in out.splitlines() if l.startswith("TOTAL-LAG")), "?")


def parsed_since(start_ms: int) -> list[dict]:
    out = subprocess.run(RPK + ["topic", "consume", "logs.parsed", "-o", f"@{start_ms}:end", "-f", "%v\\n"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [json.loads(l) for l in out.splitlines() if l.strip()]


def key_frame(frames: list[dict]) -> str:
    for f in reversed(frames or []):
        if f.get("in_app"):
            return f"{f['func']} ({'/'.join(f['file'].split('/')[-2:])})"
    return "-"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("bugs", nargs="*")
    a = ap.parse_args()
    import os
    os.environ["INGEST_URL"] = "http://localhost:8000"
    try:
        subprocess.run(["curl", "-sf", "localhost:8000/healthz"], check=True, capture_output=True)
    except subprocess.CalledProcessError:
        sys.exit("ingest not up; run 'make up'")

    rows, ok_all = [], True
    for bug_id in a.bugs or shop.all_bugs():
        meta = shop.bug_meta(bug_id)
        # Fresh dedupe windows so this bug's first occurrences are emitted.
        subprocess.run(["docker", "compose", "restart", "logparser"], cwd=ROOT, capture_output=True, check=True)
        start = int(time.time() * 1000)
        print(f"== {bug_id}")
        shop.run(bug_id, a.n, 7)
        time.sleep(1)  # last shipper batch
        for _ in range(30):
            if lag() == "0":
                break
            time.sleep(1)
        firsts = [e for e in parsed_since(start) if e["kind"] == "first" and e["level"] in ("ERROR", "CRITICAL", "FATAL")]
        want = len(meta["symptoms"])
        ok = len({e["fingerprint"] for e in firsts}) == want and all(key_frame(e["frames"]) != "-" for e in firsts)
        ok_all &= ok
        for e in firsts:
            rows.append((bug_id, e["service"], e["exc_type"], key_frame(e["frames"]), e["fingerprint"][:10]))
        if not ok:
            rows.append((bug_id, "FAIL", f"{len(firsts)} fingerprints, want {want}", "", ""))

    print("\n| bug | service | exc_type | key frame (innermost in-app) | fingerprint |")
    print("|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    print("\nALL PASS" if ok_all else "\nFAILURES")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
