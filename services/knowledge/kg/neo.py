"""Neo4j: schema, loading, and the graph queries.

  (:Service)<-[:IN_SERVICE]-(:File)<-[:DEFINED_IN]-(:Symbol)
  (:Symbol)-[:CALLS|USES|CONTAINS]->(:Symbol)
  (:Symbol)-[:CALLS_ENDPOINT]->(:Endpoint)<-[:HANDLES]-(:Symbol)     across services
  (:Commit)-[:MODIFIES {lines}]->(:Symbol)   (:Commit)-[:TOUCHES]->(:File)   (:Commit)-[:PARENT]->(:Commit)
  (:Incident)-[:RAISED_IN {depth}]->(:Symbol)   (:Incident)-[:CAUSED_BY|FIXED_BY]->(:Commit)
"""

import os

from neo4j import GraphDatabase

from .build import Graph

UNIQUE = {"Service": "name", "File": "path", "Symbol": "id", "Endpoint": "id", "Commit": "sha", "Incident": "id"}
# Relationship type -> (source label, target label)
RELS = {
    "CONTAINS": ("Symbol", "Symbol"), "CALLS": ("Symbol", "Symbol"), "USES": ("Symbol", "Symbol"),
    "HANDLES": ("Symbol", "Endpoint"), "CALLS_ENDPOINT": ("Symbol", "Endpoint"),
    "MODIFIES": ("Commit", "Symbol"), "TOUCHES": ("Commit", "File"), "PARENT": ("Commit", "Commit"),
}
# What an error can travel along, in either direction: a caller hands a callee
# bad input, a callee hands back a bad result, a handler serves a client.
CODE_EDGES = "CALLS|USES|CONTAINS|CALLS_ENDPOINT|HANDLES"


def connect():
    return GraphDatabase.driver(os.getenv("NEO4J_URI", "bolt://localhost:7687"),
                                auth=(os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "rootfix-dev")),
                                notifications_min_severity="OFF")


class Store:
    def __init__(self, driver=None):
        self.driver = driver or connect()

    def close(self) -> None:
        self.driver.close()

    def run(self, query: str, **params) -> list[dict]:
        records, _, _ = self.driver.execute_query(query, **params)
        return [r.data() for r in records]

    # ------------------------------------------------------------ loading

    def reset(self) -> None:
        """Drop everything and (re)create the uniqueness constraints."""
        self.run("MATCH (n) DETACH DELETE n")
        for label, key in UNIQUE.items():
            self.run(f"CREATE CONSTRAINT {label.lower()}_{key} IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE")

    def load(self, g: Graph) -> None:
        self.reset()
        for label, rows in (("Service", g.services), ("File", g.files), ("Symbol", g.symbols),
                            ("Endpoint", g.endpoints), ("Commit", g.commits)):
            self.run(f"UNWIND $rows AS row CREATE (n:{label}) SET n = row", rows=rows)
        self.run("MATCH (f:File) WHERE f.service <> '' MATCH (s:Service {name: f.service}) CREATE (f)-[:IN_SERVICE]->(s)")
        self.run("MATCH (e:Endpoint) MATCH (s:Service {name: e.service}) CREATE (e)-[:OF_SERVICE]->(s)")
        self.run("MATCH (s:Symbol) MATCH (f:File {path: s.file}) CREATE (s)-[:DEFINED_IN]->(f)")
        for kind, rows in g.rels.items():
            src, dst = RELS[kind]
            self.run(f"""UNWIND $rows AS row
                         MATCH (a:{src} {{{UNIQUE[src]}: row.src}}) MATCH (b:{dst} {{{UNIQUE[dst]}: row.dst}})
                         CREATE (a)-[r:{kind}]->(b) SET r = row.props""",
                     rows=[{"src": r["src"], "dst": r["dst"],
                            "props": {k: v for k, v in r.items() if k not in ("src", "dst")}} for r in rows])

    def add_incident(self, inc: dict, seeds: dict[str, int], caused_by: str | None, fixed_by: str | None) -> None:
        self.run("MERGE (i:Incident {id: $id}) SET i += $props", id=inc["id"], props=inc)
        self.run("""MATCH (i:Incident {id: $id}) UNWIND $seeds AS seed
                    MATCH (s:Symbol {id: seed.id}) MERGE (i)-[r:RAISED_IN]->(s) SET r.depth = seed.depth""",
                 id=inc["id"], seeds=[{"id": k, "depth": v} for k, v in seeds.items()])
        for rel, sha in (("CAUSED_BY", caused_by), ("FIXED_BY", fixed_by)):
            if sha:
                self.run(f"MATCH (i:Incident {{id: $id}}) MATCH (c:Commit {{sha: $sha}}) MERGE (i)-[:{rel}]->(c)",
                         id=inc["id"], sha=sha)

    # ------------------------------------------------------------ queries

    def stats(self) -> dict[str, int]:
        nodes = self.run("MATCH (n) RETURN labels(n)[0] AS k, count(*) AS n ORDER BY k")
        rels = self.run("MATCH ()-[r]->() RETURN type(r) AS k, count(*) AS n ORDER BY k")
        return {r["k"]: r["n"] for r in nodes + rels}

    def symbols_in(self, file_suffix: str) -> list[dict]:
        """Live symbols of the file whose repo path is the longest suffix of a frame's path."""
        return self.run("""MATCH (f:File) WHERE $path = f.path OR $path ENDS WITH '/' + f.path
                           WITH f ORDER BY size(f.path) DESC LIMIT 1
                           MATCH (s:Symbol {removed: false})-[:DEFINED_IN]->(f)
                           RETURN s.id AS id, s.name AS name, s.kind AS kind, s.start AS start, s.end AS end""",
                        path=file_suffix)

    def commits(self) -> list[dict]:
        return self.run("MATCH (c:Commit) RETURN c.sha AS sha, c.subject AS subject, c.ts AS ts, c.order AS order "
                        "ORDER BY c.order DESC")

    def suspects(self, seeds: list[str], max_hops: int) -> list[dict]:
        """The multi-hop query: every commit that modified a symbol within
        max_hops of a seed, with the hop count from each seed."""
        return self.run(f"""
            MATCH (seed:Symbol) WHERE seed.id IN $seeds
            MATCH p = (seed)-[:{CODE_EDGES}*0..{int(max_hops)}]-(t:Symbol)
            WITH seed, t, min(length(p)) AS hops
            MATCH (c:Commit)-[:MODIFIES]->(t)
            RETURN c.sha AS sha, c.order AS order, seed.id AS seed, t.id AS symbol, hops""", seeds=seeds)

    def path(self, seed: str, sha: str, max_hops: int) -> list[str] | None:
        """The shortest chain from a failing symbol to a symbol the commit modified."""
        rows = self.run(f"""
            MATCH (seed:Symbol {{id: $seed}}), (c:Commit {{sha: $sha}})-[:MODIFIES]->(t:Symbol)
            MATCH p = shortestPath((seed)-[:{CODE_EDGES}*0..{int(max_hops)}]-(t))
            WITH p, c ORDER BY length(p) LIMIT 1
            RETURN [n IN nodes(p) | n.id] AS nodes, [r IN relationships(p) | [type(r), startNode(r).id]] AS rels,
                   c.subject AS subject""", seed=seed, sha=sha)
        if not rows:
            return None
        nodes, rels = rows[0]["nodes"], rows[0]["rels"]
        out = [nodes[0]]
        for (kind, start), a, b in zip(rels, nodes, nodes[1:]):
            out.append(f"-[{kind}]->" if start == a else f"<-[{kind}]-")
            out.append(b)
        return out + ["<-[MODIFIES]-", f"{sha[:7]} {rows[0]['subject']}"]

    def past_incidents(self, fingerprint: str) -> list[dict]:
        return self.run("""MATCH (i:Incident {fingerprint: $fp})
                           OPTIONAL MATCH (i)-[:CAUSED_BY]->(c:Commit) OPTIONAL MATCH (i)-[:FIXED_BY]->(f:Commit)
                           RETURN i.id AS id, i.headline AS headline, i.first_seen AS first_seen,
                                  c.sha AS caused_by, c.subject AS cause, f.sha AS fixed_by, f.subject AS fix
                           ORDER BY i.first_seen DESC""", fp=fingerprint)
