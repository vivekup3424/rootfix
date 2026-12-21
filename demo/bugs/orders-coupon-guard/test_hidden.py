from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from orders import clients, coupons
from orders.main import app


def test_hidden_unknown_coupon_raises():
    with pytest.raises(coupons.UnknownCoupon):
        coupons.apply_coupon("SAVE99", Decimal("10.00"))


def test_hidden_unknown_coupon_is_400(monkeypatch):
    monkeypatch.setattr(clients, "lookup_items", lambda skus: ({"KB-101": {"sku": "KB-101", "unit_price": "89.00"}}, []))
    r = TestClient(app).post("/orders", json={"customer_id": "c1", "coupon": "SAVE99",
                                              "items": [{"sku": "KB-101", "qty": 1}]})
    assert r.status_code == 400, r.text
