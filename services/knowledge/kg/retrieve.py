"""Rank the commits most likely to have caused an incident.

An incident is one logs.parsed event (see docs/ARCHITECTURE.md): a fingerprint,
an exception line and stack frames. Four rankers, all returning commit shas,
most suspect first:

  recency  newest first: "blame the last deploy"
  vector   embed the incident, nearest commit chunks (message + diff) in Qdrant
  graph    commits that modified code within a few hops of the failing frames
           in Neo4j, nearer and newer first
  hybrid   reciprocal rank fusion of graph and vector
"""

import re
from dataclasses import dataclass

from .neo import Store
from .vectors import Index

EXC_LINE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)|panic):\s?(.*)$", re.M)

# Graph ranker: score = HOP_DECAY^distance * AGE_DECAY^(commits newer than this one).
# distance = hops from the frame to the modified symbol + the frame's depth
# below the failing frame. A cross-service call is two hops (via its Endpoint).
MAX_HOPS = 5
HOP_DECAY = 0.5
AGE_DECAY = 0.8
RRF_K = 60


def headline(event: dict) -> str:
    """The raw exception line: unlike the template it keeps the values ('reserved_qty')."""
    msg = event.get("sample", {}).get("message", "")
    m = EXC_LINE.findall(msg)
    return (f"{m[-1][0]}: {m[-1][1]}" if m else (msg.splitlines() or [event.get("template", "")])[0])[:300]


def in_app_frames(event: dict) -> list[dict]:
    """In-app frames, failing frame first."""
    return [f for f in reversed(event.get("frames") or []) if f.get("in_app")]


def incident_text(event: dict) -> str:
    """What gets embedded for an incident."""
    lines = [f"{event['service']} service error", headline(event)]
    for f in in_app_frames(event)[:6]:
        lines.append(f"in {f['func']} ({'/'.join(f['file'].split('/')[-2:])})")
    return "\n".join(lines)


def go_name(func: str) -> str:
    """main.(*Store).Lookup -> Store.Lookup; main.routes.func3 -> routes.func3"""
    name = func.split("/")[-1]
    name = name.split(".", 1)[1] if "." in name else name
    return name.replace("(*", "").replace(")", "")


def resolve_frame(store: Store, frame: dict) -> str | None:
    """The symbol a stack frame is in. By name when exactly one symbol of the
    file has it (stable across unrelated edits); otherwise by line, which is
    right only when the graph was built from the commit that produced the trace
    (Go names closures after their inlined caller, so names alone can't do it)."""
    symbols = store.symbols_in(frame["file"])
    name = go_name(frame["func"]) if frame["file"].endswith(".go") else frame["func"]
    named = [s for s in symbols if s["name"] == name or s["name"].endswith("." + name)]
    if len(named) == 1:
        return named[0]["id"]
    pool = named or symbols
    hits = [s for s in pool if s["start"] <= frame["line"] <= s["end"]]
    return min(hits, key=lambda s: s["end"] - s["start"])["id"] if hits else None


def seeds(store: Store, event: dict) -> dict[str, int]:
    """Symbol id -> depth below the failing frame (0 = where it broke)."""
    out: dict[str, int] = {}
    for depth, frame in enumerate(in_app_frames(event)):
        sid = resolve_frame(store, frame)
        if sid and sid not in out:
            out[sid] = depth
    return out


@dataclass
class Ranking:
    shas: list[str]                 # most suspect first
    why: dict[str, str]             # sha -> one-line evidence

    def rank(self, sha: str) -> int | None:
        return self.shas.index(sha) + 1 if sha in self.shas else None


def rank_recency(store: Store) -> Ranking:
    cs = store.commits()
    return Ranking([c["sha"] for c in cs], {c["sha"]: f"{i} commits back" for i, c in enumerate(cs)})


def rank_vector(index: Index, event: dict) -> Ranking:
    best: dict[str, dict] = {}
    for hit in index.search(incident_text(event), "commit", limit=1000):
        if hit["sha"] not in best:
            best[hit["sha"]] = hit
    ordered = sorted(best.values(), key=lambda h: -h["score"])
    return Ranking([h["sha"] for h in ordered], {h["sha"]: f"cos {h['score']:.3f} on {h['file']}" for h in ordered})


def rank_graph(store: Store, event: dict, hop_decay: float = HOP_DECAY, age_decay: float = AGE_DECAY,
               max_hops: int = MAX_HOPS) -> Ranking:
    depth = seeds(store, event)
    if not depth:
        return Ranking([], {})
    newest = max(c["order"] for c in store.commits())
    best: dict[str, tuple[float, int, str]] = {}
    for row in store.suspects(list(depth), max_hops):
        dist = row["hops"] + depth[row["seed"]]
        score = hop_decay ** dist * age_decay ** (newest - row["order"])
        if row["sha"] not in best or score > best[row["sha"]][0]:
            best[row["sha"]] = (score, dist, row["symbol"])
    ordered = sorted(best.items(), key=lambda kv: -kv[1][0])
    return Ranking([sha for sha, _ in ordered],
                   {sha: f"{dist} hops to {sym}" for sha, (_, dist, sym) in ordered})


def fuse(*rankings: Ranking, k: int = RRF_K) -> Ranking:
    """Reciprocal rank fusion; a commit missing from a ranking scores 0 there."""
    score: dict[str, float] = {}
    for r in rankings:
        for i, sha in enumerate(r.shas):
            score[sha] = score.get(sha, 0.0) + 1.0 / (k + i + 1)
    ordered = sorted(score, key=lambda s: -score[s])
    return Ranking(ordered, {s: " | ".join(r.why[s] for r in rankings if s in r.why) for s in ordered})


def rank_all(store: Store, index: Index, event: dict) -> dict[str, Ranking]:
    graph, vector = rank_graph(store, event), rank_vector(index, event)
    return {"recency": rank_recency(store), "vector": vector, "graph": graph, "hybrid": fuse(graph, vector)}
