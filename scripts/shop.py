#!/usr/bin/env python3
"""Run the demo shop, inject known bugs, and grade fixes. Standard library only.

The shop source in demo/shop is copied to .work/shop as its own git repo with a
realistic history: the feature commits in demo/history, every other catalog bug
as a past regression plus its fix, then BUG as an ordinary-looking commit with
one to three unrelated commits on top. The culprit sits in history the way it
would in a real codebase, and the final tree is always demo/shop (+ BUG).

  shop.py init [BUG] [--bare] fresh .work/shop; with BUG, the bug is in its history
                              (--bare: just one base commit, plus the bug)
  shop.py up | down           start/stop the 3 services (logs: .work/logs/*.ndjson)
  shop.py traffic [-n N]      drive orders traffic
  shop.py run [BUG] [-n N]    init + up + traffic + down, then summarize errors
  shop.py grade BUG           visible tests + BUG's hidden tests on .work/shop
  shop.py check [BUG...]      for each bug: symptoms appear, hidden tests fail,
                              and pass again once the bug commit is reverted
  shop.py list                list bugs

Set INGEST_URL (e.g. http://localhost:8000) to also ship logs into the pipeline.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC, BUGS, HIST = ROOT / "demo" / "shop", ROOT / "demo" / "bugs", ROOT / "demo" / "history"
WORK = ROOT / ".work"
SHOP, LOGS, BIN, PIDS = WORK / "shop", WORK / "logs", WORK / "bin", WORK / "pids.json"
VENV_PY = WORK / "venv" / "bin" / "python"
PORTS = {"inventory": 8101, "orders": 8102, "payments": 8103}
STATE = WORK / "shop.json"  # which commits are the bug / past bugs and fixes; never inside the repo
OWNERS = {"inventory": "marco", "orders": "anika", "payments": "priya"}
HISTORY_START = datetime(2026, 9, 7, 9, 30, tzinfo=timezone.utc)
# Same rule as the logparser: the last "XxxError: ..." / "panic: ..." line.
EXC_LINE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)|panic):\s?(.*)$", re.M)


def sh(cmd: list[str], cwd: Path = ROOT, check: bool = True, quiet: bool = False, env: dict | None = None):
    r = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, env={**os.environ, **(env or {})})
    if check and r.returncode != 0:
        sys.exit(f"$ {' '.join(cmd)}  (in {cwd})\n{r.stdout}{r.stderr}")
    if not quiet and r.stdout.strip():
        print(r.stdout.rstrip())
    return r


def bug_meta(bug_id: str) -> dict:
    p = BUGS / bug_id / "bug.json"
    if not p.exists():
        sys.exit(f"unknown bug {bug_id!r}; try: shop.py list")
    return json.loads(p.read_text())


def all_bugs() -> list[str]:
    return sorted(p.parent.name for p in BUGS.glob("*/bug.json"))


def git(*args: str, check: bool = True, author: str = "shop-dev", when: datetime | None = None):
    env = {"GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": f"{author}@shop.example",
           "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": f"{author}@shop.example"}
    if when:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when.strftime("%Y-%m-%dT%H:%M:%S+00:00")
    return sh(["git", *args], cwd=SHOP, check=check, quiet=True, env=env)


def state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


# ---------------------------------------------------------------- init/inject

def init(bug_id: str | None, bare: bool = False) -> None:
    down(quiet=True)
    shutil.rmtree(SHOP, ignore_errors=True)
    shutil.copytree(SRC, SHOP, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.ndjson"))
    git("init", "-q", "-b", "main")
    history = [] if bare else json.loads((HIST / "history.json").read_text())
    for h in reversed(history):  # un-apply the features, newest first, to get the base tree
        git("apply", "-R", str(HIST / h["patch"]))

    clock = [HISTORY_START, 0]

    def commit(message: str, author: str, patch: Path | None = None, reverse: bool = False, days: int | None = None) -> str:
        if patch:
            git("apply", *(["-R"] if reverse else []), str(patch))
        i = clock[1]
        clock[0] += timedelta(days=(2, 1, 3, 1, 2)[i % 5] if days is None else days, hours=(i * 5) % 7 - 3)
        clock[1] += 1
        git("add", "-A")
        git("commit", "-q", "-m", message, author=author, when=clock[0])
        return git("rev-parse", "HEAD").stdout.strip()

    commit("shop: inventory, orders and payments services", "marco", days=0)
    st: dict = {"bug": bug_id, "bug_sha": None, "past": []}
    before = [h for h in history if h["when"] == "before-bug"]
    late = [h for h in history if h["when"] == "after-bug"]
    for h in before:
        commit(h["message"], h["author"], HIST / h["patch"])
    if not bare:
        for past in all_bugs():  # the other bugs: shipped, hit production, fixed
            if past == bug_id:
                continue
            meta = bug_meta(past)
            owner = OWNERS[meta["root_cause"]["service"]]
            b = commit(meta["commit_message"], owner, BUGS / past / "bug.patch")
            f = commit(meta["fix_message"], owner, BUGS / past / "bug.patch", reverse=True, days=1)
            st["past"].append({"bug": past, "bug_sha": b, "fix_sha": f})
    # Unrelated commits land on top of the bug before anyone notices it: 1 to 3 of them.
    after = 1 + all_bugs().index(bug_id) % len(late) if bug_id and late else 0
    for h in late[:len(late) - after]:
        commit(h["message"], h["author"], HIST / h["patch"])
    if bug_id:
        meta = bug_meta(bug_id)
        st["bug_sha"] = commit(meta["commit_message"], OWNERS[meta["root_cause"]["service"]], BUGS / bug_id / "bug.patch")
    for h in late[len(late) - after:]:
        commit(h["message"], h["author"], HIST / h["patch"])
    STATE.write_text(json.dumps(st, indent=2) + "\n")
    n = git("rev-list", "--count", "HEAD").stdout.strip()
    where = f", bug at {st['bug_sha'][:7]} ({after} commits back)" if bug_id else ""
    print(f"{SHOP.relative_to(ROOT)}: {n} commits{where}")


# ---------------------------------------------------------------- up/down

def healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/healthz", timeout=0.5) as r:
            return r.status == 200
    except Exception:
        return False


def up() -> None:
    if not SHOP.exists():
        sys.exit("no .work/shop; run: shop.py init")
    if not VENV_PY.exists():
        sys.exit("no .work/venv; run: make demo-setup")
    busy = [s for s, p in PORTS.items() if healthy(p)]
    if busy:
        sys.exit(f"ports already serving: {busy}; run: shop.py down")
    BIN.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(LOGS, ignore_errors=True)
    LOGS.mkdir(parents=True)
    sh(["go", "build", "-trimpath", "-o", str(BIN / "inventory"), "."], cwd=SHOP / "inventory")

    base = {"INGEST_URL": os.getenv("INGEST_URL", ""), "PYTHONDONTWRITEBYTECODE": "1",
            "INVENTORY_URL": f"http://localhost:{PORTS['inventory']}",
            "PAYMENTS_URL": f"http://localhost:{PORTS['payments']}"}
    cmds = {
        "inventory": [str(BIN / "inventory")],
        "payments": [str(VENV_PY), "-m", "uvicorn", "payments.main:app", "--port", str(PORTS["payments"]),
                     "--no-access-log", "--log-level", "warning"],
        "orders": [str(VENV_PY), "-m", "uvicorn", "orders.main:app", "--port", str(PORTS["orders"]),
                   "--no-access-log", "--log-level", "warning"],
    }
    pids = {}
    for svc, cmd in cmds.items():
        env = {**os.environ, **base, "PORT": str(PORTS[svc]), "LOG_FILE": str(LOGS / f"{svc}.ndjson")}
        out = open(LOGS / f"{svc}.stderr", "w")
        p = subprocess.Popen(cmd, cwd=SHOP, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        pids[svc] = p.pid
    PIDS.write_text(json.dumps(pids))
    deadline = time.time() + 20
    while time.time() < deadline and not all(healthy(p) for p in PORTS.values()):
        time.sleep(0.2)
    if not all(healthy(p) for p in PORTS.values()):
        down()
        sys.exit(f"services did not become healthy; see {LOGS}/*.stderr")
    print("up: " + ", ".join(f"{s}:{p}" for s, p in PORTS.items()))


def down(quiet: bool = False) -> None:
    if not PIDS.exists():
        return
    pids = json.loads(PIDS.read_text())
    for pid in pids.values():
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.time() + 10
    for pid in pids.values():
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except ProcessLookupError:
                break
        else:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    PIDS.unlink()
    if not quiet:
        print("down")


def traffic(n: int, seed: int) -> None:
    sh([sys.executable, str(ROOT / "demo" / "traffic.py"), "--n", str(n), "--seed", str(seed)])


# ---------------------------------------------------------------- logs

def error_events() -> list[dict]:
    out = []
    for f in sorted(LOGS.glob("*.ndjson")):
        for line in f.read_text().splitlines():
            ev = json.loads(line)
            if ev["level"] in ("ERROR", "CRITICAL", "FATAL"):
                m = EXC_LINE.findall(ev["message"])
                ev["exc_type"] = m[-1][0] if m else ""
                ev["headline"] = (f"{m[-1][0]}: {m[-1][1]}" if m else ev["message"].splitlines()[0])[:110]
                out.append(ev)
    return out


def summarize() -> Counter:
    errs = error_events()
    c = Counter((e["service"], e["headline"]) for e in errs)
    traces = len({e["trace_id"] for e in errs if e["trace_id"]})
    print(f"errors: {len(errs)} events, {len(c)} distinct, across {traces} traces")
    for (svc, head), n in c.most_common():
        print(f"  {n:5d}  {svc:9s}  {head}")
    return Counter((e["service"], e["exc_type"]) for e in errs)


def run(bug_id: str | None, n: int, seed: int) -> Counter:
    init(bug_id)
    up()
    try:
        traffic(n, seed)
    finally:
        down()
    return summarize()


# ---------------------------------------------------------------- grading

def visible_tests() -> tuple[bool, str]:
    go = sh(["go", "test", "./..."], cwd=SHOP / "inventory", check=False, quiet=True)
    py = sh([str(VENV_PY), "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=SHOP, check=False, quiet=True)
    return go.returncode == 0 and py.returncode == 0, (go.stdout + go.stderr + py.stdout)[-2000:]


def hidden_tests(bug_id: str) -> tuple[bool, str]:
    """Copy the bug's hidden tests into the work tree, run them, remove them."""
    meta = bug_meta(bug_id)
    ok, logs = True, ""
    for t in meta["hidden_tests"]:
        dest = SHOP / t["dest"]
        shutil.copy(BUGS / bug_id / t["src"], dest)
        try:
            if dest.suffix == ".go":
                r = sh(["go", "test", "-count=1", "-run", "Hidden", "./..."], cwd=SHOP / "inventory", check=False, quiet=True)
            else:
                r = sh([str(VENV_PY), "-m", "pytest", "-q", "-p", "no:cacheprovider", t["dest"]], cwd=SHOP, check=False, quiet=True)
        finally:
            dest.unlink()
        ok &= r.returncode == 0
        logs += r.stdout + r.stderr
    return ok, logs[-2000:]


def grade(bug_id: str) -> dict:
    vis, _ = visible_tests()
    hid, _ = hidden_tests(bug_id)
    print(f"{bug_id}: visible tests {'PASS' if vis else 'FAIL'}, hidden tests {'PASS' if hid else 'FAIL'}")
    return {"visible": vis, "hidden": hid}


def check(bug_ids: list[str], n: int, seed: int) -> bool:
    rows, ok_all = [], True
    print("== clean baseline")
    base = run(None, n, seed)
    clean_ok = sum(base.values()) == 0
    ok_all &= clean_ok
    rows.append(("(clean)", "-", "no ERROR logs", "PASS" if clean_ok else "FAIL", "-", "-"))

    for bug_id in bug_ids:
        meta = bug_meta(bug_id)
        print(f"\n== {bug_id}")
        seen = run(bug_id, n, seed)
        want = [(s["service"], s["exc_type"]) for s in meta["symptoms"]]
        missing = [w for w in want if seen[w] == 0]
        unexpected = [k for k in seen if k not in want]
        symptoms_ok = not missing and not unexpected
        buggy = grade(bug_id)
        git("revert", "--no-edit", state()["bug_sha"])  # the reference fix
        fixed = grade(bug_id)
        ok = symptoms_ok and buggy["visible"] and not buggy["hidden"] and fixed["visible"] and fixed["hidden"]
        ok_all &= ok
        sym = ", ".join(f"{s}:{e} x{seen[(s, e)]}" for s, e in want)
        if missing:
            sym += f"  MISSING {missing}"
        if unexpected:
            sym += f"  UNEXPECTED {unexpected}"
        rows.append((bug_id, meta["category"], sym,
                     "PASS" if symptoms_ok else "FAIL",
                     "fails" if not buggy["hidden"] else "PASSES (bad)",
                     "passes" if fixed["hidden"] and fixed["visible"] else "FAILS (bad)"))

    print("\n| bug | category | symptoms seen in logs | symptoms | hidden test (bug) | hidden test (reverted) |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    print("\nALL PASS" if ok_all else "\nFAILURES")
    return ok_all


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("bug", nargs="?"); p.add_argument("--bare", action="store_true")
    sub.add_parser("up"); sub.add_parser("down"); sub.add_parser("list")
    for name in ("traffic", "run", "check"):
        p = sub.add_parser(name)
        p.add_argument("-n", type=int, default=400)
        p.add_argument("--seed", type=int, default=7)
        if name == "run":
            p.add_argument("bug", nargs="?")
        if name == "check":
            p.add_argument("bugs", nargs="*")
    p = sub.add_parser("grade"); p.add_argument("bug")
    a = ap.parse_args()

    if a.cmd == "init":
        init(a.bug, a.bare)
    elif a.cmd == "up":
        up()
    elif a.cmd == "down":
        down()
    elif a.cmd == "traffic":
        traffic(a.n, a.seed)
    elif a.cmd == "run":
        run(a.bug, a.n, a.seed)
    elif a.cmd == "grade":
        g = grade(a.bug)
        sys.exit(0 if g["visible"] and g["hidden"] else 1)
    elif a.cmd == "check":
        sys.exit(0 if check(a.bugs or all_bugs(), a.n, a.seed) else 1)
    elif a.cmd == "list":
        for b in all_bugs():
            m = bug_meta(b)
            print(f"{b:34s} {m['category']:16s} {m['commit_message'].splitlines()[0]}")


if __name__ == "__main__":
    main()
