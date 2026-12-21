from decimal import Decimal

from fastapi.testclient import TestClient

from orders import clients, coupons
from orders.main import app

client = TestClient(app)
CATALOG = {"KB-101": {"sku": "KB-101", "unit_price": "89.00"}, "CB-505": {"sku": "CB-505", "unit_price": "9.99"}}


def test_coupon_discount_is_capped():
    assert coupons.apply_coupon("welcome10", Decimal("100.00")) == Decimal("10.00")
    assert coupons.apply_coupon("WELCOME10", Decimal("1000.00")) == Decimal("50.00")


def test_create_order(monkeypatch):
    charged = {}
    monkeypatch.setattr(clients, "lookup_items", lambda skus: ({s: CATALOG[s] for s in skus}, []))
    monkeypatch.setattr(clients, "reserve", lambda sku, qty: qty)
    monkeypatch.setattr(clients, "charge",
                        lambda oid, amt, cur: charged.update(amt=amt) or {"charge_id": "ch_1", "amount_local": str(amt)})
    r = client.post("/orders", json={"customer_id": "c1", "coupon": "FESTIVE25",
                                     "items": [{"sku": "KB-101", "qty": 1}, {"sku": "CB-505", "qty": 2}]})
    assert r.status_code == 201, r.text
    assert r.json()["total_usd"] == "81.73"  # 108.98 - 25%
    assert charged["amt"] == Decimal("81.73")


def test_out_of_stock_releases_reservations(monkeypatch):
    released = []

    def reserve(sku, qty):
        if sku == "CB-505":
            raise clients.OutOfStock(sku)
        return qty

    monkeypatch.setattr(clients, "lookup_items", lambda skus: ({s: CATALOG[s] for s in skus}, []))
    monkeypatch.setattr(clients, "reserve", reserve)
    monkeypatch.setattr(clients, "release", lambda sku, qty: released.append((sku, qty)))
    r = client.post("/orders", json={"customer_id": "c1",
                                     "items": [{"sku": "KB-101", "qty": 1}, {"sku": "CB-505", "qty": 2}]})
    assert r.status_code == 409
    assert released == [("KB-101", 1)]
