from kg import extract_go, extract_py
from kg.model import ClientCall, Ref, Route, Symbol, innermost

from .conftest import needs_go


def test_python_symbols(repo):
    code = extract_py.extract(repo)
    kinds = {s.id: s.kind for s in code.symbols}
    assert kinds["api/main.py::reserve"] == "function"
    assert kinds["api/main.py::STOCK_URL"] == "var"
    assert kinds["api/pricing.py::Basket"] == "class"
    assert kinds["api/pricing.py::Basket.tax"] == "method"
    nested = next(s for s in code.symbols if s.id == "api/main.py::get_order.load")
    assert nested.parent == "api/main.py::get_order"
    checkout = next(s for s in code.symbols if s.id == "api/main.py::checkout")
    assert (checkout.start, checkout.end) == (22, 27)  # from the decorator line to the return


def test_python_refs(repo):
    refs = set(extract_py.extract(repo).refs)
    main, pricing = "api/main.py::", "api/pricing.py::"
    assert Ref(main + "checkout", pricing + "total", "calls") in refs          # module attribute: pricing.total()
    assert Ref(main + "checkout", pricing + "Basket", "uses") in refs          # from api.pricing import Basket
    assert Ref(main + "checkout", pricing + "Basket.tax", "calls") in refs     # only one class has .tax()
    assert Ref(pricing + "Basket.tax", pricing + "Basket.subtotal", "calls") in refs  # self.subtotal()
    assert Ref(pricing + "Basket.tax", pricing + "RATE", "uses") in refs
    assert Ref(main + "reserve", main + "STOCK_URL", "uses") in refs
    assert Ref(main + "get_order", main + "get_order.load", "calls") in refs
    assert Ref(main + "get_order.load", main + "item", "calls") in refs
    # `reserve = None` inside checkout is a local, not a reference to reserve()
    assert not any(r.src == main + "checkout" and r.dst == main + "reserve" for r in refs)
    # one edge per pair: a call is not also a use
    assert Ref(main + "checkout", pricing + "total", "uses") not in refs


def test_python_http_edges(repo):
    code = extract_py.extract(repo)
    assert Route("api/main.py::checkout", "api", "POST", "/checkout") in code.routes
    assert Route("api/main.py::get_order", "api", "GET", "/orders/{}") in code.routes
    assert ClientCall("api/main.py::reserve", "stock", "POST", "/reserve") in code.client_calls
    assert ClientCall("api/main.py::item", "stock", "GET", "/items/{}") in code.client_calls


@needs_go
def test_go_symbols_refs_routes(repo):
    code = extract_go.extract(repo)
    by_id = {s.id: s for s in code.symbols}
    f = "stock/main.go::"
    assert by_id[f + "reserveResp"].kind == "type"
    assert by_id[f + "reserveResp"].start == 5          # its doc comment is part of it
    assert by_id[f + "Store.Take"].kind == "method"
    # closures are named as the Go runtime names them in stack traces
    assert by_id[f + "routes.func2"].parent == f + "routes"
    assert by_id[f + "routes.func2.1"].parent == f + "routes.func2"
    refs = set(code.refs)
    assert Ref(f + "routes.func2", f + "write", "calls") in refs
    assert Ref(f + "routes.func2", f + "reserveResp", "uses") in refs
    assert Ref(f + "routes.func2", f + "Store.Take", "calls") in refs
    assert Ref(f + "defaultStore", f + "Store", "uses") in refs
    # w is an http.ResponseWriter: w.WriteHeader() is not recorder.WriteHeader
    assert Ref(f + "write", f + "recorder.WriteHeader", "calls") not in refs
    assert Route(f + "routes.func2", "stock", "POST", "/reserve") in code.routes
    assert Route(f + "routes.func1", "stock", "GET", "/items/{sku}") in code.routes


def test_innermost():
    outer, inner = Symbol("f::a", "f", "a", "function", 1, 20), Symbol("f::a.b", "f", "a.b", "closure", 5, 8)
    assert innermost([outer, inner], 6) is inner
    assert innermost([outer, inner], 12) is outer
    assert innermost([outer, inner], 30) is None
