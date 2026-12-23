from qdrant_client import QdrantClient

from kg import retrieve
from kg.retrieve import Ranking
from kg.vectors import HashEmbedder, Index

EVENT = {
    "service": "api", "fingerprint": "abc", "exc_type": "KeyError", "template": "KeyError: <str>",
    "sample": {"message": "unhandled error\nTraceback (most recent call last):\n  ...\nKeyError: 'reserved'"},
    "frames": [
        {"file": "/venv/lib/python3.14/site-packages/starlette/routing.py", "line": 9, "func": "app", "in_app": False},
        {"file": "/srv/app/api/main.py", "line": 24, "func": "checkout", "in_app": True},
        {"file": "/srv/app/api/main.py", "line": 14, "func": "reserve", "in_app": True},
    ],
}


class FakeStore:
    """Three commits, oldest first: c0 touched the failing symbol long ago, c1 a
    symbol three hops away, c2 (newest) something unrelated and far."""
    SYMBOLS = [{"id": "api/main.py::reserve", "name": "reserve", "kind": "function", "start": 12, "end": 15},
               {"id": "api/main.py::checkout", "name": "checkout", "kind": "function", "start": 22, "end": 28}]

    def symbols_in(self, path):
        return self.SYMBOLS if path.endswith("api/main.py") else []

    def commits(self):
        return [{"sha": f"c{i}", "subject": "", "ts": "", "order": i} for i in (9, 8, 0)]

    def suspects(self, seeds, max_hops):
        assert seeds == ["api/main.py::reserve", "api/main.py::checkout"]
        return [{"sha": "c0", "order": 0, "seed": "api/main.py::reserve", "symbol": "api/main.py::reserve", "hops": 0},
                {"sha": "c8", "order": 8, "seed": "api/main.py::reserve", "symbol": "stock/main.go::reserveResp", "hops": 3},
                {"sha": "c8", "order": 8, "seed": "api/main.py::checkout", "symbol": "stock/main.go::reserveResp", "hops": 4},
                {"sha": "c9", "order": 9, "seed": "api/main.py::checkout", "symbol": "x::far", "hops": 5}]


def test_go_name():
    assert retrieve.go_name("main.(*Store).Lookup") == "Store.Lookup"
    assert retrieve.go_name("main.routes.func3") == "routes.func3"
    assert retrieve.go_name("github.com/acme/shop/inventory.NewStore") == "NewStore"


def test_incident_text_keeps_the_values_and_app_frames():
    text = retrieve.incident_text(EVENT)
    assert "KeyError: 'reserved'" in text
    assert text.index("in reserve (api/main.py)") < text.index("in checkout (api/main.py)")
    assert "starlette" not in text


def test_seeds_failing_frame_first():
    assert retrieve.seeds(FakeStore(), EVENT) == {"api/main.py::reserve": 0, "api/main.py::checkout": 1}


def test_frame_resolves_by_line_when_the_name_is_not_a_symbol():
    # Go names a closure after its inlined caller; only the line identifies it.
    frame = {"file": "/srv/app/api/main.py", "line": 23, "func": "main.main.wrap.func2", "in_app": True}
    assert retrieve.resolve_frame(FakeStore(), frame) == "api/main.py::checkout"


def test_graph_rank_trades_distance_against_age():
    r = retrieve.rank_graph(FakeStore(), EVENT, hop_decay=0.5, age_decay=0.8)
    # c8: 0.5^3 * 0.8^1 = 0.1     c0: 0.5^0 * 0.8^9 = 0.134     c9: 0.5^(5+1) = 0.016
    assert r.shas == ["c0", "c8", "c9"]
    assert r.why["c8"] == "3 hops to stock/main.go::reserveResp"
    assert retrieve.rank_graph(FakeStore(), EVENT, hop_decay=0.5, age_decay=0.7).shas[0] == "c8"


def test_fuse_is_reciprocal_rank():
    a, b = Ranking(["x", "y", "z"], {"x": "a1"}), Ranking(["y", "x"], {"x": "b2", "y": "b1"})
    f = retrieve.fuse(a, b, k=1)
    # x: 1/2 + 1/3, y: 1/3 + 1/2, z: 1/4 -> x and y tie, z last
    assert set(f.shas[:2]) == {"x", "y"} and f.shas[2] == "z"
    assert f.why["x"] == "a1 | b2"
    assert f.rank("z") == 3 and f.rank("nope") is None


def test_vector_rank_best_chunk_per_commit():
    index = Index(HashEmbedder(), QdrantClient(":memory:"))
    index.reset()
    index.add([
        {"key": "commit:c1:a", "text": "stock: rename reserved field in reserve response", "payload": {"kind": "commit", "sha": "c1", "file": "a"}},
        {"key": "commit:c1:b", "text": "unrelated docs", "payload": {"kind": "commit", "sha": "c1", "file": "b"}},
        {"key": "commit:c2:a", "text": "payments: tune fee rounding", "payload": {"kind": "commit", "sha": "c2", "file": "a"}},
        {"key": "code:x", "text": "KeyError reserved reserve api main", "payload": {"kind": "code", "symbol": "x"}},
    ])
    r = retrieve.rank_vector(index, EVENT)
    assert r.shas == ["c1", "c2"]          # one entry per commit, code chunks excluded
    assert r.why["c1"].endswith("on a")
