from fastapi.testclient import TestClient

from app import main


class FakePublisher:
    def __init__(self):
        self.sent = []

    async def start(self):
        pass

    async def stop(self):
        pass

    async def publish(self, events):
        self.sent.extend(events)


def make_client(monkeypatch):
    fake = FakePublisher()
    monkeypatch.setattr(main, "publisher", fake)
    return TestClient(main.app), fake


def test_accepts_batch(monkeypatch):
    client, fake = make_client(monkeypatch)
    with client:
        r = client.post(
            "/v1/logs",
            json={"events": [{"service": "orders", "level": "ERROR", "message": "boom"}]},
        )
    assert r.status_code == 202
    assert r.json() == {"accepted": 1}
    assert fake.sent[0].service == "orders"


def test_rejects_bad_level(monkeypatch):
    client, _ = make_client(monkeypatch)
    with client:
        r = client.post(
            "/v1/logs",
            json={"events": [{"service": "orders", "level": "LOUD", "message": "x"}]},
        )
    assert r.status_code == 422


def test_rejects_empty_batch(monkeypatch):
    client, _ = make_client(monkeypatch)
    with client:
        r = client.post("/v1/logs", json={"events": []})
    assert r.status_code == 422
