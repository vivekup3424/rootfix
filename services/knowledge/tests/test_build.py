from kg import build, gitlog

from .conftest import needs_go


def test_commits_oldest_first_with_ranges(repo):
    cs = gitlog.commits(repo)
    assert [c.subject for c in cs] == ["base", "stock: rename reserved to reserved_qty", "api: drop legacy_total",
                                       "api: raise the tax rate"]
    rename = cs[1].files[0]
    assert (rename.path, rename.old_ranges, rename.new_ranges) == ("stock/main.go", [(7, 7)], [(7, 7)])
    drop = cs[2].files[0]
    assert drop.old_ranges == [(15, 18)] and drop.new_ranges == []
    assert "legacy_total" in drop.patch


@needs_go
def test_graph(repo):
    g = build.build(repo)
    sha = {c["subject"]: c["sha"] for c in g.commits}
    modifies = {(r["src"], r["dst"]) for r in g.rels["MODIFIES"]}
    # a changed line maps to the innermost symbol around it
    assert (sha["stock: rename reserved to reserved_qty"], "stock/main.go::reserveResp") in modifies
    assert (sha["api: raise the tax rate"], "api/pricing.py::RATE") in modifies
    # a deleted function stays in the graph so the commit that removed it points at something
    assert (sha["api: drop legacy_total"], "api/pricing.py::legacy_total") in modifies
    removed = {s["id"] for s in g.symbols if s["removed"]}
    assert removed == {"api/pricing.py::legacy_total"}
    assert "api/pricing.py::legacy_total" not in g.sources
    # the two sides of an HTTP call meet at one endpoint
    assert {"src": "api/main.py::reserve", "dst": "stock POST /reserve"} in g.rels["CALLS_ENDPOINT"]
    assert {"src": "stock/main.go::routes.func2", "dst": "stock POST /reserve"} in g.rels["HANDLES"]
    assert {"src": "api/main.py::item", "dst": "stock GET /items/{}"} in g.rels["CALLS_ENDPOINT"]
    assert {s["name"] for s in g.services} == {"api", "stock"}
    assert g.sources["api/pricing.py::RATE"] == "RATE = 0.25"
