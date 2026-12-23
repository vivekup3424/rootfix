"""Build the graph for a repo: code structure at HEAD plus, for every commit,
the symbols it changed.

A changed line belongs to the innermost symbol that contains it, in the tree
of the commit that owns the line: added lines in the commit's own tree, removed
lines in its parent's. So a commit that deletes a function still points at it,
and symbols that no longer exist at HEAD stay in the graph, marked `removed`.
"""

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import extract_go, extract_py, gitlog
from .model import Code, Symbol, endpoint_id, innermost, service_of


def extract(root: Path) -> Code:
    code = extract_py.extract(root)
    code.extend(extract_go.extract(root))
    return code


@dataclass
class Graph:
    """Node and relationship rows, ready to load. Keys match the Neo4j schema."""
    services: list[dict] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    symbols: list[dict] = field(default_factory=list)
    endpoints: list[dict] = field(default_factory=list)
    commits: list[dict] = field(default_factory=list)
    rels: dict[str, list[dict]] = field(default_factory=dict)   # type -> [{src, dst, ...props}]
    sources: dict[str, str] = field(default_factory=dict)       # symbol id -> source text at HEAD
    history: list[gitlog.Commit] = field(default_factory=list)

    def rel(self, kind: str, src: str, dst: str, **props) -> None:
        self.rels.setdefault(kind, []).append({"src": src, "dst": dst, **props})


def lang_of(path: str) -> str:
    return {"py": "python", "go": "go"}.get(path.rsplit(".", 1)[-1], "")


def build(repo: Path) -> Graph:
    repo = Path(repo)
    history = gitlog.commits(repo)
    g = Graph(history=history)
    snapshots: dict[str, dict[str, list[Symbol]]] = {}  # sha -> file -> symbols
    head = Code()

    with tempfile.TemporaryDirectory() as tmp:
        for c in history:
            tree = gitlog.checkout(repo, c.sha, Path(tmp) / c.sha)
            code = extract(tree)
            snapshots[c.sha] = code.by_file()
            if c is history[-1]:
                head = code
                for s in code.symbols:
                    lines = (tree / s.file).read_text().splitlines()
                    g.sources[s.id] = "\n".join(lines[s.start - 1:s.end])

    # Code at HEAD.
    known: dict[str, Symbol] = {s.id: s for s in head.symbols}
    files = sorted({s.file for s in head.symbols} | {f.path for c in history for f in c.files})
    head_files = set(gitlog.git(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    for f in files:
        g.files.append({"path": f, "lang": lang_of(f), "service": service_of(f), "removed": f not in head_files})
    for s in head.symbols:
        g.symbols.append({**s.__dict__, "lang": lang_of(s.file), "service": service_of(s.file), "removed": False})
        if s.parent:
            g.rel("CONTAINS", s.parent, s.id)
    for r in head.refs:
        g.rel(r.kind.upper(), r.src, r.dst)
    endpoints: dict[str, dict] = {}
    for r in head.routes:
        eid = endpoint_id(r.service, r.method, r.path)
        endpoints[eid] = {"id": eid, "service": r.service, "method": r.method, "path": r.path}
        g.rel("HANDLES", r.handler, eid)
    for cc in head.client_calls:
        eid = endpoint_id(cc.service, cc.method, cc.path)
        endpoints.setdefault(eid, {"id": eid, "service": cc.service, "method": cc.method, "path": cc.path})
        g.rel("CALLS_ENDPOINT", cc.src, eid)
    g.endpoints = list(endpoints.values())

    # History.
    for order, c in enumerate(history):
        parent = snapshots.get(c.parents[0], {}) if c.parents else {}
        own = snapshots[c.sha]
        touched: dict[str, int] = {}
        for fc in c.files:
            g.rel("TOUCHES", c.sha, fc.path)
            for ranges, symbols in ((fc.new_ranges, own.get(fc.path, [])), (fc.old_ranges, parent.get(fc.path, []))):
                for a, b in ranges:
                    for line in range(a, b + 1):
                        s = innermost(symbols, line)
                        if s:
                            touched[s.id] = touched.get(s.id, 0) + 1
                            if s.id not in known:  # gone by HEAD: keep it so the commit has something to point at
                                known[s.id] = s
                                g.symbols.append({**s.__dict__, "lang": lang_of(s.file), "service": service_of(s.file),
                                                  "removed": True})
        for sid, lines in touched.items():
            g.rel("MODIFIES", c.sha, sid, lines=lines)
        g.commits.append({"sha": c.sha, "author": c.author, "ts": c.ts, "subject": c.subject, "message": c.message,
                          "order": order, "files": len(c.files), "symbols": len(touched)})
        for p in c.parents:
            g.rel("PARENT", c.sha, p)

    g.services = [{"name": n} for n in sorted({f["service"] for f in g.files if f["service"]}
                                              | {e["service"] for e in g.endpoints})]
    return g
