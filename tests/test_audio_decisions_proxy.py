"""Khipu reads Oída's audio decision switches and only its owner, on this computer, changes them."""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu import reasoning


def test_the_switches_pass_through_and_agents_cannot_change_them(monkeypatch):
    calls = []

    def owner_request(origin, path, data=None, method=None, **kwargs):
        calls.append((path, method, json.loads(data) if data else None))
        return {"configured": True, "available": False, "settings": {"every": 1}}

    monkeypatch.setattr(reasoning, "owner_request", owner_request)
    app = FastAPI()
    app.include_router(reasoning.build_router({"oida": "http://127.0.0.1:5191"}))
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
    assert client.get("/api/owner/reasoning/audio-decisions").json()["configured"] is True
    changed = client.put("/api/owner/reasoning/audio-decisions", json={"every": 3})
    assert changed.status_code == 200, changed.text
    assert calls[-1] == ("/listening/audio-decisions", "PUT", {"every": 3})
    refused = client.put(
        "/api/owner/reasoning/audio-decisions", json={"enabled": False},
        headers={"X-Khipu-Agent": "arpa"},
    )  # fmt: skip
    assert refused.status_code == 403 and len(calls) == 2
