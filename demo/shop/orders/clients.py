"""HTTP clients for the inventory and payments services."""

import os
from decimal import Decimal

import httpx

from common.web import trace_headers

INVENTORY_URL = os.getenv("INVENTORY_URL", "http://localhost:8101")
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://localhost:8103")

_http = httpx.Client(timeout=5)


class OutOfStock(Exception):
    pass


class PaymentDeclined(Exception):
    pass


def lookup_items(skus: list[str]) -> tuple[dict[str, dict], list[str]]:
    """Items by sku, plus the skus inventory doesn't know."""
    resp = _http.get(f"{INVENTORY_URL}/items", params={"skus": ",".join(skus)}, headers=trace_headers())
    resp.raise_for_status()
    body = resp.json()
    return {it["sku"]: it for it in body["items"]}, body["missing"]


def reserve(sku: str, qty: int) -> int:
    """Reserve qty of sku; returns the quantity reserved."""
    resp = _http.post(f"{INVENTORY_URL}/reserve", json={"sku": sku, "qty": qty}, headers=trace_headers())
    if resp.status_code == 409:
        raise OutOfStock(sku)
    resp.raise_for_status()
    return resp.json()["reserved_qty"]


def release(sku: str, qty: int) -> None:
    resp = _http.post(f"{INVENTORY_URL}/release", json={"sku": sku, "qty": qty}, headers=trace_headers())
    resp.raise_for_status()


def charge(order_id: str, amount_usd: Decimal, currency: str) -> dict:
    resp = _http.post(f"{PAYMENTS_URL}/charge",
                      json={"order_id": order_id, "amount_usd": str(amount_usd), "currency": currency},
                      headers=trace_headers())
    if resp.status_code == 402:
        raise PaymentDeclined(order_id)
    resp.raise_for_status()
    return resp.json()
