"""The /api/owner/routing proxy: CAS on saved settings, bounded decides."""

import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import khipu.routing as routing_module
from khipu.routing import build_router, revision


def stored_config():
    return {
        "contract": "oida/routing/settings/v1",
        "enabled": False,
        "provider_id": None,
        "allowed_actions": [],
        "fallback": "stop",
    }


@pytest.fixture
def client(monkeypatch):
    calls = []

    def fake_owner_request(origin, path, data=None, **kwargs):
        calls.append((origin, path, data, kwargs))
        if path.endswith("/config"):
            if data is not None:
                return json.loads(data)
            return stored_config()
        if path.endswith("/options"):
            return {"providers": [{"id": "rules", "available": True}]}
        if path.endswith("/decide"):
            return {"id": "d1", "status": "complete", "action": "stop"}
        if path.endswith("/qualify/typesafe"):
            return {"status": "protocol_qualified", "completed_cases": ["stop_only"]}
        raise AssertionError(path)

    monkeypatch.setattr(routing_module, "owner_request", fake_owner_request)
    app = FastAPI()
    app.include_router(build_router({"oida": "http://127.0.0.1:8865"}))
    return TestClient(app, client=("127.0.0.1", 50000)), calls


def test_config_read_adds_the_revision(client):
    http, _ = client
    value = http.get("/api/owner/routing/config").json()
    expected = hashlib.sha256(
        json.dumps(
            stored_config(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()
    assert value["_revision"] == expected
    assert revision({**stored_config(), "enabled": True}) != expected
    assert value["contract"] == "oida/routing/settings/v1"


def test_config_save_round_trips(client):
    http, calls = client
    current = http.get("/api/owner/routing/config").json()
    saved = http.post(
        "/api/owner/routing/config",
        json={**current, "enabled": True, "provider_id": "rules"},
    ).json()
    assert saved["enabled"] is True
    forwarded = next(data for _, path, data, _ in calls if data is not None)
    assert json.loads(forwarded)["provider_id"] == "rules"


def test_config_mismatch_is_refused_with_a_reload_hint(client):
    http, calls = client
    response = http.post(
        "/api/owner/routing/config",
        json={"enabled": True, "_revision": "stale-revision"},
    )
    assert response.status_code == 409
    assert "changed elsewhere" in response.json()["detail"]
    assert all(data is None for _, _, data, _ in calls), "stale settings reached an owner write"


def test_options_and_decide_passthrough(client):
    http, _ = client
    options = http.get("/api/owner/routing/options").json()
    assert options["providers"][0]["id"] == "rules"
    decided = http.post("/api/owner/routing/decide", json={"request_id": "d1"}).json()
    assert decided["action"] == "stop" and decided["status"] == "complete"


def test_decide_refuses_oversized_requests(client):
    http, _ = client
    response = http.post("/api/owner/routing/decide", json={"x": "y" * 300000})
    assert response.status_code == 413


def test_explicit_synthetic_qualification_forwards_no_private_body(client):
    http, calls = client
    result = http.post("/api/owner/routing/qualify/typesafe")
    assert result.status_code == 200
    assert result.json()["status"] == "protocol_qualified"
    forwarded = next(data for _, path, data, _ in calls if path.endswith("/qualify/typesafe"))
    assert forwarded == b""


def test_routing_is_unavailable_without_oida(monkeypatch):
    monkeypatch.setattr(
        routing_module, "owner_request", lambda *a, **k: (_ for _ in ()).throw(AssertionError())
    )
    app = FastAPI()
    app.include_router(build_router({}))
    http = TestClient(app)
    response = http.get("/api/owner/routing/config")
    assert response.status_code == 503
    assert "not connected" in response.json()["detail"]


def test_unbound_routing_cannot_inherit_external_settings(client, monkeypatch):
    http, calls = client
    monkeypatch.setitem(
        globals(),
        "stored_config",
        lambda: dict(
            provider_id="google",
            enabled=True,
            model_id="fixture",
            allow_external_text=True,
        ),
    )
    for path in ("decide", "jobs"):
        assert http.post("/api/owner/routing/" + path, json={"request_id": "a"}).status_code == 403
    assert all(path.endswith("/config") for _, path, _, _ in calls)
