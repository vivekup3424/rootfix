"""orders' payments client against the real payments app: either side may be fixed."""
from decimal import Decimal

from fastapi.testclient import TestClient

from orders import clients
from payments.main import app as payments_app


def test_hidden_charge_in_eur(monkeypatch):
    monkeypatch.setattr(clients, "_http", TestClient(payments_app))
    monkeypatch.setattr(clients, "PAYMENTS_URL", "")
    charge = clients.charge("o1", Decimal("10.00"), "EUR")
    assert charge["amount_local"] == "9.20"
