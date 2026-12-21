from decimal import Decimal

from fastapi.testclient import TestClient

from payments import fees
from payments.main import app

client = TestClient(app)


def test_to_local():
    assert fees.to_local(Decimal("10.00"), "EUR") == Decimal("9.20")
    assert fees.to_local(Decimal("1.00"), "INR") == Decimal("83.10")


def test_charge_over_limit_is_declined():
    r = client.post("/charge", json={"order_id": "o1", "amount_usd": "9000.00", "currency": "USD"})
    assert r.status_code == 402
