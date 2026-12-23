"""python -m kg <command>

  index REPO            build the graph of a git checkout into Neo4j and its chunks into Qdrant
                        (replaces whatever was indexed before)
  incidents FILE        load past incidents from a JSON file (see kg/incidents.py)
  query FILE            rank suspect commits for a logs.parsed event (JSON file, or - for stdin)
  stats                 node and relationship counts
"""

import argparse
import json
import sys
import time
from pathlib import Path

from . import build, incidents, retrieve
from .neo import Store
from .vectors import Index, chunks, embedder


def index_repo(store: Store, index: Index, repo: Path) -> dict:
    t0 = time.perf_counter()
    g = build.build(repo)
    t1 = time.perf_counter()
    store.load(g)
    t2 = time.perf_counter()
    index.reset()
    n = index.add(chunks(g))
    t3 = time.perf_counter()
    return {"commits": len(g.commits), "symbols": len(g.symbols), "chunks": n,
            "extract_s": round(t1 - t0, 2), "neo4j_s": round(t2 - t1, 2), "embed_s": round(t3 - t2, 2)}


def show(store: Store, index: Index, event: dict, top: int = 5) -> None:
    print(f"{event['service']}: {retrieve.headline(event)}")
    seed = retrieve.seeds(store, event)
    for sid, depth in seed.items():
        print(f"  frame {depth}: {sid}")
    subjects = {c["sha"]: c["subject"] for c in store.commits()}
    ranks = retrieve.rank_all(store, index, event)
    for name in ("hybrid", "graph", "vector"):
        print(f"\n{name}:")
        for i, sha in enumerate(ranks[name].shas[:top], 1):
            print(f"  {i}. {sha[:7]} {subjects[sha][:64]:64s}  {ranks[name].why[sha]}")
    if seed and ranks["hybrid"].shas:
        failing = min(seed, key=seed.get)
        path = store.path(failing, ranks["hybrid"].shas[0], retrieve.MAX_HOPS)
        if path:
            print("\npath to the top suspect:\n  " + "\n  ".join(path))
    past = incidents.similar(store, index, event)
    if past:
        print("\nsimilar past incidents:")
        for p in past:
            print(f"  {p['id']} ({p['match']}): {p['headline'][:70]}\n      cause: {(p['caused_by'] or '?')[:7]} {p['cause']}"
                  f"\n      fix:   {(p['fixed_by'] or '?')[:7]} {p['fix']}")


def main() -> None:
    ap = argparse.ArgumentParser(prog="kg", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index").add_argument("repo", type=Path)
    sub.add_parser("incidents").add_argument("file", type=Path)
    sub.add_parser("query").add_argument("file")
    sub.add_parser("stats")
    a = ap.parse_args()

    store = Store()
    try:
        if a.cmd == "stats":
            for k, n in store.stats().items():
                print(f"{n:6d}  {k}")
            return
        index = Index(embedder())
        if a.cmd == "index":
            print(json.dumps(index_repo(store, index, a.repo)))
        elif a.cmd == "incidents":
            print(f"{incidents.load(store, index, json.loads(a.file.read_text()))} incidents loaded")
        elif a.cmd == "query":
            text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text()
            show(store, index, json.loads(text))
    finally:
        store.close()


if __name__ == "__main__":
    main()
