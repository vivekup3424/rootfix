"""A two-service repo with a short history, built in a temp dir."""

import shutil
import subprocess
from pathlib import Path

import pytest

API_PY = '''\
import os

import httpx

from api import pricing
from api.pricing import Basket

STOCK_URL = os.getenv("STOCK_URL", "http://localhost:9000")
http = httpx.Client()


def reserve(sku, qty):
    resp = http.post(f"{STOCK_URL}/reserve", json={"sku": sku, "qty": qty})
    resp.close()
    return resp.json()["reserved"]


def item(sku):
    return http.get(f"{STOCK_URL}/items/{sku}").json()


@app.post("/checkout")
def checkout(req):
    basket = Basket(req)
    total = pricing.total(basket)
    reserve = None  # shadows the module-level function
    return {"total": total, "tax": basket.tax()}


@app.get("/orders/{order_id}")
def get_order(order_id):
    def load():
        return item(order_id)
    return load()
'''

PRICING_PY = '''\
RATE = 0.2


class Basket:
    def __init__(self, req):
        self.lines = req["lines"]

    def subtotal(self):
        return sum(l["price"] for l in self.lines)

    def tax(self):
        return self.subtotal() * RATE


def legacy_total(basket):
    return basket.subtotal()


def total(basket):
    return basket.subtotal() + basket.tax()
'''

STOCK_GO = '''\
package main

import "net/http"

// reserveResp is the body of POST /reserve.
type reserveResp struct {
	Reserved int `json:"reserved"`
}

var defaultStore = &Store{}

type Store struct{ left int }

func (s *Store) Take(n int) int { s.left -= n; return n }

func write(w http.ResponseWriter, v any) { w.WriteHeader(200) }

type recorder struct{ code int }

func (r *recorder) WriteHeader(code int) { r.code = code }

func routes(s *Store) *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /items/{sku}", func(w http.ResponseWriter, r *http.Request) {
		write(w, nil)
	})
	mux.HandleFunc("POST /reserve", func(w http.ResponseWriter, r *http.Request) {
		defer func() {
			_ = recover()
		}()
		write(w, reserveResp{Reserved: s.Take(1)})
	})
	return mux
}
'''


def git(repo: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(repo)}
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=env).stdout


@pytest.fixture(scope="session")
def repo(tmp_path_factory) -> Path:
    """c0 base; c1 renames the Go response field; c2 deletes legacy_total; c3 edits a comment-free line in total."""
    r = tmp_path_factory.mktemp("repo")
    (r / "api").mkdir()
    (r / "stock").mkdir()
    (r / "api" / "__init__.py").write_text("")
    (r / "api" / "main.py").write_text(API_PY)
    (r / "api" / "pricing.py").write_text(PRICING_PY)
    (r / "stock" / "main.go").write_text(STOCK_GO)
    git(r, "init", "-q", "-b", "main")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "base")
    (r / "stock" / "main.go").write_text(STOCK_GO.replace('json:"reserved"', 'json:"reserved_qty"'))
    git(r, "commit", "-qam", "stock: rename reserved to reserved_qty")
    (r / "api" / "pricing.py").write_text(PRICING_PY.replace(
        "def legacy_total(basket):\n    return basket.subtotal()\n\n\n", ""))
    git(r, "commit", "-qam", "api: drop legacy_total")
    (r / "api" / "pricing.py").write_text((r / "api" / "pricing.py").read_text().replace("RATE = 0.2", "RATE = 0.25"))
    git(r, "commit", "-qam", "api: raise the tax rate")
    return r


needs_go = pytest.mark.skipif(shutil.which("go") is None, reason="go toolchain not installed")
