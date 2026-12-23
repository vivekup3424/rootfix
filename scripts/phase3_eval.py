#!/usr/bin/env python3
"""Phase 3 eval: which commit caused the incident? Needs Neo4j and Qdrant
(`make up`) and the knowledge venv (`make kg-setup`); run with `make kg-eval`.

For each bug in demo/bugs:
  1. capture: run the shop with the bug and fingerprint its error logs offline
     (the logparser's code, no Kafka). Each distinct fingerprint is one query.
  2. build the shop's history with that bug in it (scripts/shop.py init): 11
     feature commits, the other five bugs as past regressions with their fixes,
     the bug, then 1-3 unrelated commits. Index it into Neo4j and Qdrant.
  3. load the other bugs' incidents as resolved past incidents.
  4. rank all commits with each ranker; record the rank of the bug commit.

Nothing an indexer or ranker sees names the bug: its commit message reads like
any other, and the answer key lives in .work/shop.json, outside the repo.

Usage: phase3_eval.py [-n 400] [--recapture] [--json evals/results/phase3_retrieval.json]
"""
import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "services" / "knowledge"))
import shop  # noqa: E402
from kg import incidents, retrieve  # noqa: E402
from kg.cli import index_repo  # noqa: E402
from kg.neo import Store  # noqa: E402
from kg.vectors import Index, embedder  # noqa: E402

CAPTURED = shop.WORK / "incidents"
METHODS = ["recency", "vector", "graph", "hybrid"]


def capture(bug_id: str, n: int, force: bool) -> list[dict]:
    """The bug's logs.parsed events, one per fingerprint (cached in .work/incidents)."""
    out = CAPTURED / f"{bug_id}.json"
    if out.exists() and not force:
        return json.loads(out.read_text())
    shop.run(bug_id, n, 7)
    raw = "".join(f.read_text() for f in sorted(shop.LOGS.glob("*.ndjson")))
    parsed = subprocess.run(["go", "run", "./cmd/fpreport", "-json"], cwd=ROOT / "services" / "logparser",
                            input=raw, capture_output=True, text=True, check=True).stdout
    events = [json.loads(l) for l in parsed.splitlines()]
    want = sorted((s["service"], s["exc_type"]) for s in shop.bug_meta(bug_id)["symptoms"])
    got = sorted((e["service"], e["exc_type"]) for e in events)
    if got != want:
        sys.exit(f"{bug_id}: captured {got}, bug.json says {want}")
    CAPTURED.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(events))
    return events


def summarize(ranks: list[int | None]) -> dict:
    rr = [1 / r if r else 0.0 for r in ranks]
    return {"n": len(ranks), "hit@1": sum(r == 1 for r in ranks), "hit@3": sum(bool(r) and r <= 3 for r in ranks),
            "mrr": round(statistics.mean(rr), 3) if rr else 0.0}


def table(header: list[str], rows: list[list]) -> None:
    print("| " + " | ".join(header) + " |")
    print("|" + "---|" * len(header))
    for r in rows:
        print("| " + " | ".join(str(x) for x in r) + " |")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=400, help="requests per capture run")
    ap.add_argument("--recapture", action="store_true")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()

    bugs = shop.all_bugs()
    print("== capture")
    events = {b: capture(b, a.n, a.recapture) for b in bugs}
    for b in bugs:
        print(f"  {b}: " + ", ".join(f"{e['service']} {e['exc_type']} x{e['count']}" for e in events[b]))

    store, index = Store(), Index(embedder())
    grid = [(h, g) for h in (0.3, 0.5, 0.7) for g in (0.7, 0.8, 0.9)]
    queries, sens, timings, example = [], {p: [] for p in grid}, {"index": [], "query_ms": {m: [] for m in METHODS}}, None
    for bug_id in bugs:
        print(f"\n== {bug_id}")
        meta = shop.bug_meta(bug_id)
        shop.init(bug_id)
        st = shop.state()
        stats = index_repo(store, index, shop.SHOP)
        timings["index"].append(stats)
        past = [{"id": f"INC-{i + 1}-{j + 1}", "event": ev, "caused_by": p["bug_sha"], "fixed_by": p["fix_sha"]}
                for i, p in enumerate(st["past"]) for j, ev in enumerate(events[p["bug"]])]
        incidents.load(store, index, past)
        n_commits = len(store.commits())

        for ev in events[bug_id]:
            ranks = {}
            for m in METHODS:
                t0 = time.perf_counter()
                if m == "recency":
                    r = retrieve.rank_recency(store)
                elif m == "vector":
                    r = vector = retrieve.rank_vector(index, ev)
                elif m == "graph":
                    r = graph = retrieve.rank_graph(store, ev)
                else:
                    r = retrieve.fuse(retrieve.rank_graph(store, ev), retrieve.rank_vector(index, ev))
                timings["query_ms"][m].append((time.perf_counter() - t0) * 1000)
                ranks[m] = r.rank(st["bug_sha"])
            for h, g in grid:
                gr = retrieve.rank_graph(store, ev, hop_decay=h, age_decay=g)
                sens[(h, g)].append((gr.rank(st["bug_sha"]), retrieve.fuse(gr, vector).rank(st["bug_sha"])))
            seed = retrieve.seeds(store, ev)
            failing = min(seed, key=seed.get) if seed else None
            path = store.path(failing, st["bug_sha"], retrieve.MAX_HOPS) if failing else None
            same_fp = store.past_incidents(ev["fingerprint"])
            cross = ev["service"] != meta["root_cause"]["service"]
            q = {"bug": bug_id, "category": meta["category"], "service": ev["service"], "exc_type": ev["exc_type"],
                 "headline": retrieve.headline(ev), "cross_service": cross, "commits": n_commits,
                 "bug_sha": st["bug_sha"], "ranks": ranks, "graph_evidence": graph.why.get(st["bug_sha"]),
                 "hops": (len(path) - 3) // 2 if path else None, "path": path,
                 "same_fingerprint_past_incidents": [p["id"] for p in same_fp]}
            queries.append(q)
            print(f"  {ev['service']:9s} {ev['exc_type']:22s} " + "  ".join(f"{m} {ranks[m]}" for m in METHODS))
            if bug_id == "inventory-reserve-field-rename":
                example = (ev, path, incidents.similar(store, index, ev, limit=2))
    store.close()

    print(f"\n### Rank of the bug commit among {queries[0]['commits']} commits, per incident fingerprint\n")
    table(["Bug", "Incident (service: exception)", "Root cause is", "Hops"] + METHODS,
          [[q["bug"], f"{q['service']}: {q['exc_type']}", "another service" if q["cross_service"] else "same service",
            q["hops"]] + [q["ranks"][m] or "-" for m in METHODS] for q in queries])

    summary = {}
    print("\n### Summary\n")
    rows = []
    for label, subset in (("all", queries), ("root cause in another service", [q for q in queries if q["cross_service"]]),
                          ("root cause in the same service", [q for q in queries if not q["cross_service"]])):
        for m in METHODS:
            s = summarize([q["ranks"][m] for q in subset])
            summary[f"{label}/{m}"] = s
            rows.append([label, m, f"{s['hit@1']}/{s['n']}", f"{s['hit@3']}/{s['n']}", f"{s['mrr']:.2f}"])
    table(["Incidents", "Ranker", "hit@1", "hit@3", "MRR"], rows)

    print("\n### Sensitivity of the graph ranker (hop decay x age decay), all incidents\n")
    rows, sensitivity = [], []
    for (h, g), pairs in sens.items():
        gs, hs = summarize([p[0] for p in pairs]), summarize([p[1] for p in pairs])
        sensitivity.append({"hop_decay": h, "age_decay": g, "graph": gs, "hybrid": hs})
        mark = " (default)" if (h, g) == (retrieve.HOP_DECAY, retrieve.AGE_DECAY) else ""
        rows.append([f"{h} x {g}{mark}", f"{gs['hit@1']}/{gs['n']}", f"{gs['hit@3']}/{gs['n']}", f"{gs['mrr']:.2f}",
                     f"{hs['hit@1']}/{hs['n']}", f"{hs['hit@3']}/{hs['n']}", f"{hs['mrr']:.2f}"])
    table(["hop x age", "graph hit@1", "graph hit@3", "graph MRR", "hybrid hit@1", "hybrid hit@3", "hybrid MRR"], rows)

    idx = timings["index"]
    med = {m: round(statistics.median(v), 1) for m, v in timings["query_ms"].items()}
    print(f"\n### Cost\n\nindex one history ({idx[0]['commits']} commits, {idx[0]['symbols']} symbols, {idx[0]['chunks']} chunks): "
          f"extract {statistics.median(i['extract_s'] for i in idx):.2f}s, Neo4j load "
          f"{statistics.median(i['neo4j_s'] for i in idx):.2f}s, embed + Qdrant {statistics.median(i['embed_s'] for i in idx):.2f}s (medians)")
    print("query, median ms: " + ", ".join(f"{m} {med[m]}" for m in METHODS))

    if example:
        ev, path, similar = example
        print(f"\n### Multi-hop example\n\n{ev['service']}: {retrieve.headline(ev)}\n")
        print("  " + "\n  ".join(path or ["(no path)"]))
        for p in similar:
            print(f"\n  past incident {p['id']} ({p['match']}): {p['headline'][:80]}\n    cause: {p['cause']}\n    fix:   {p['fix']}")

    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps({
            "embedding_model": index.emb.name, "requests_per_capture": a.n,
            "graph_params": {"max_hops": retrieve.MAX_HOPS, "hop_decay": retrieve.HOP_DECAY,
                             "age_decay": retrieve.AGE_DECAY, "rrf_k": retrieve.RRF_K},
            "summary": summary, "sensitivity": sensitivity, "queries": queries,
            "median_query_ms": med, "index": idx[0]}, indent=2) + "\n")
        print(f"\nwrote {a.json.relative_to(ROOT) if a.json.is_absolute() else a.json}")


if __name__ == "__main__":
    main()
