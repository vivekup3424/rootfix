#!/usr/bin/env python3
"""Send synthetic logs to the ingest API: noisy INFO lines plus a few repeating bugs.

Usage: python3 scripts/loggen.py [--n 2000] [--url http://localhost:8000]
Standard library only.
"""
import argparse, json, random, urllib.request, uuid

BUGS = [
    ("orders", 'Traceback (most recent call last):\n  File "/srv/orders/api.py", line 88, in create_order\n    reserve(item_id, qty)\n  File "/srv/orders/inventory_client.py", line {ln}, in reserve\n    return resp.json()["reserved_qty"]\nKeyError: \'reserved_qty\''),
    ("payments", 'Traceback (most recent call last):\n  File "/srv/payments/charge.py", line {ln}, in charge\n    amount = Decimal(order["total"]) * rate\nTypeError: unsupported operand type(s) for *: \'decimal.Decimal\' and \'float\''),
    ("inventory", "panic: runtime error: index out of range [{ln}] with length {ln}\n\ngoroutine 1 [running]:\nmain.lookup(...)\n\t/srv/inv/main.go:21 +0x1d\nmain.main()\n\t/srv/inv/main.go:9 +0x18"),
]

def event():
    if random.random() < 0.8:
        svc = random.choice(["orders", "payments", "inventory", "gateway"])
        return {"service": svc, "level": "INFO",
                "message": f"request {uuid.uuid4()} handled in {random.randint(3, 900)}ms"}
    svc, tmpl = random.choice(BUGS)
    return {"service": svc, "level": "ERROR", "message": tmpl.format(ln=random.randint(10, 99)),
            "trace_id": uuid.uuid4().hex}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--batch", type=int, default=200)
    ap.add_argument("--url", default="http://localhost:8000")
    a = ap.parse_args()
    sent = 0
    while sent < a.n:
        k = min(a.batch, a.n - sent)
        body = json.dumps({"events": [event() for _ in range(k)]}).encode()
        req = urllib.request.Request(f"{a.url}/v1/logs", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            sent += json.load(r)["accepted"]
    print(f"sent {sent} events ({len(BUGS)} distinct bugs, ~20% errors)")

if __name__ == "__main__":
    main()
