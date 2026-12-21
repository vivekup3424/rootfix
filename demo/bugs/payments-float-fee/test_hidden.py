from decimal import Decimal

from fastapi.testclient import TestClient

from payments import fees
from payments.main import app


def test_hidden_fee_is_exact():
    assert fees.processing_fee(Decimal("100.00")) == Decimal("3.20")
    assert fees.processing_fee(Decimal("19.99")) == Decimal("0.88")


def test_hidden_charge_succeeds():
    r = TestClient(app).post("/charge", json={"order_id": "o1", "amount_usd": "100.00", "currency": "EUR"})
    assert r.status_code == 200, r.text
    assert r.json()["fee_usd"] == "3.20"
