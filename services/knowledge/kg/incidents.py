"""Past incidents: what broke before, which commit caused it, which fixed it.

A record is {"id", "event": <logs.parsed event>, "caused_by": sha, "fixed_by": sha}.
Until the agents write these themselves (Phase 5), they come from a JSON file.
"""

from .neo import Store
from .retrieve import headline, incident_text, seeds
from .vectors import Index


def load(store: Store, index: Index, records: list[dict]) -> int:
    chunks = []
    for rec in records:
        ev = rec["event"]
        node = {"id": rec["id"], "fingerprint": ev["fingerprint"], "service": ev["service"],
                "exc_type": ev.get("exc_type", ""), "template": ev.get("template", ""), "headline": headline(ev),
                "first_seen": ev.get("first_seen", ""), "status": "resolved" if rec.get("fixed_by") else "open"}
        store.add_incident(node, seeds(store, ev), rec.get("caused_by"), rec.get("fixed_by"))
        chunks.append({"key": f"incident:{rec['id']}", "text": incident_text(ev),
                       "payload": {"kind": "incident", "incident": rec["id"], "fingerprint": ev["fingerprint"]}})
    return index.add(chunks)


def similar(store: Store, index: Index, event: dict, limit: int = 3) -> list[dict]:
    """Past incidents with the same fingerprint first, then the nearest by text."""
    out = [{**p, "match": "same fingerprint"} for p in store.past_incidents(event["fingerprint"])]
    seen = {p["id"] for p in out}
    for hit in index.search(incident_text(event), "incident", limit=limit + len(seen)):
        if hit["incident"] not in seen:
            rows = store.run("""MATCH (i:Incident {id: $id})
                                OPTIONAL MATCH (i)-[:CAUSED_BY]->(c:Commit) OPTIONAL MATCH (i)-[:FIXED_BY]->(f:Commit)
                                RETURN i.id AS id, i.headline AS headline, i.first_seen AS first_seen,
                                       c.sha AS caused_by, c.subject AS cause, f.sha AS fixed_by, f.subject AS fix""",
                             id=hit["incident"])
            out += [{**r, "match": f"cos {hit['score']:.3f}"} for r in rows]
    return out[:max(limit, len(seen))]
