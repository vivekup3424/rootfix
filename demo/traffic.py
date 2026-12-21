#!/usr/bin/env python3
"""Drive realistic traffic at the shop's orders service. Standard library only.

Mix (per request): normal orders with optional valid coupons, invalid coupons,
unknown skus, limited-stock items (409s once stock runs out), over-limit orders
(402 -> reservations released), and order lookups.

Usage: python3 demo/traffic.py [--n 400] [--seed 7] [--url http://localhost:8102]
"""
import argparse
import json
import random
import threading
import urllib.error
import urllib.request
import uuid
from collections import Counter

SKUS = ["KB-101", "MS-202", "HD-303", "MN-404", "CB-505", "LT-707"]
CURRENCIES = ["USD"] * 5 + ["EUR", "EUR", "GBP", "INR", "INR"]
COUPONS = ["WELCOME10", "FESTIVE25", "festive25", "STAFF40"]


def request_for(rng: random.Random) -> tuple[str, str, dict | None]:
    r = rng.random()
    cust = f"cust_{rng.randint(1, 500)}"
    cur = rng.choice(CURRENCIES)
    if r < 0.05:  # look up a recent order; the id is picked at send time
        return "GET", "/orders/{recent}", None
    if r < 0.10:  # invalid coupon
        return "POST", "/orders", {"customer_id": cust, "currency": cur, "coupon": "SAVE99",
                                   "items": [{"sku": rng.choice(SKUS), "qty": 1}]}
    if r < 0.14:  # unknown sku
        return "POST", "/orders", {"customer_id": cust, "currency": cur,
                                   "items": [{"sku": "ZZ-999", "qty": 1}]}
    if r < 0.20:  # limited stock
        return "POST", "/orders", {"customer_id": cust, "currency": cur,
                                   "items": [{"sku": "LE-808", "qty": rng.randint(2, 4)}]}
    if r < 0.24:  # over the payment limit
        return "POST", "/orders", {"customer_id": cust, "currency": cur,
                                   "items": [{"sku": "DK-606", "qty": 8}, {"sku": "CB-505", "qty": 1}]}
    lines = [{"sku": s, "qty": rng.randint(1, 3)} for s in rng.sample(SKUS, rng.randint(1, 3))]
    body = {"customer_id": cust, "currency": cur, "items": lines}
    if rng.random() < 0.3:
        body["coupon"] = rng.choice(COUPONS)
    return "POST", "/orders", body


def send(url: str, method: str, path: str, body: dict | None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "X-Trace-Id": uuid.uuid4().hex})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--url", default="http://localhost:8102")
    a = ap.parse_args()

    rng = random.Random(a.seed)
    order_ids: list[str] = []
    plan = [request_for(rng) for _ in range(a.n)]
    codes: Counter = Counter()
    lock = threading.Lock()
    it = iter(plan)

    def worker() -> None:
        while True:
            with lock:
                job = next(it, None)
                if job is None:
                    return
                method, path, body = job
                path = path.format(recent=order_ids[-1] if order_ids else "ord_none")
            code, body = send(a.url, method, path, body)
            with lock:
                codes[code] += 1
                if code == 201:
                    order_ids.append(body["id"])

    threads = [threading.Thread(target=worker) for _ in range(a.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print("responses:", ", ".join(f"{c}={n}" for c, n in sorted(codes.items())))


if __name__ == "__main__":
    main()
