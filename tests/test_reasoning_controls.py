from fastapi.testclient import TestClient

from khipu import reasoning
from khipu.server import create_app


def test_reasoning_chain_index_is_bounded_and_detail_is_separate():
    class Situated:
        def __init__(self):
            self.calls = []

        def summaries(self, **kwargs):
            self.calls.append(kwargs)
            return {"chains": [{"id": "summary"}], "has_more": True, "offset": kwargs["offset"]}

        def get(self, identifier):
            return {"id": identifier, "decisions": [{"evidence": "retained"}]}

    situated = Situated()
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(reasoning.build_router({}, situated))
    client = TestClient(app)
    response = client.get("/api/owner/reasoning/chains?limit=100&offset=25&record=akm_1")
    assert response.json()["chains"] == [{"id": "summary"}]
    assert situated.calls == [{"limit": 100, "offset": 25, "record": "akm_1"}]
    assert client.get("/api/owner/reasoning/chains/summary").json()["decisions"]
    assert client.get("/api/owner/reasoning/chains?limit=101").status_code == 422


def test_reasoning_is_private_fixed_owner_route(monkeypatch):
    assert (
        TestClient(create_app(public_only=True)).get("/api/owner/reasoning/config").status_code
        == 404
    )
    calls = []

    def request(origin, path, **kwargs):
        calls.append((origin, path, kwargs))
        return {"ok": True}

    monkeypatch.setattr(reasoning, "owner_request", request)
    client = TestClient(create_app(owner_urls={"oida": "http://127.0.0.1:5191"}))
    assert client.get("/api/owner/reasoning/models?provider_id=codex").json() == {"ok": True}
    assert calls[-1][1] == "/reasoning/workspace/models?provider_id=codex"
    assert (
        client.post(
            "/api/owner/reasoning/config",
            json={
                "enabled": True,
                "context": {"sound": True, "memories": False, "web": False},
            },
        ).status_code
        == 200
    )
    assert calls[-1][1] == "/reasoning/workspace/situated/config"
    n = len(calls)
    assert (
        client.post(
            "/api/owner/reasoning/config",
            headers={"Origin": "https://elsewhere.test"},
            json={},
        ).status_code
        == 403
    )
    assert client.post("/api/owner/reasoning/unknown", json={}).status_code == 404
    assert client.post("/api/owner/reasoning/config", content="x" * 65537).status_code == 413
    assert len(calls) == n

    assert client.post("/api/owner/reasoning/ask", json={}).status_code == 404
    assert client.get("/api/owner/reasoning/sessions/legacy").status_code == 404


def test_config_revision_rejects_stale_writer(monkeypatch):
    import json

    stored = {
        "enabled": False,
        "relistening": {"enabled": False, "modalities": ["deep"]},
    }

    def request(origin, path, **kwargs):
        if kwargs.get("data"):
            stored.clear()
            stored.update(json.loads(kwargs["data"]))
        return dict(stored)

    monkeypatch.setattr(reasoning, "owner_request", request)
    client = TestClient(create_app(owner_urls={"oida": "http://127.0.0.1:5191"}))
    first = client.get("/api/owner/reasoning/config").json()
    a = client.post("/api/owner/reasoning/config", json={**first, "enabled": True})
    assert a.status_code == 200
    b = client.post(
        "/api/owner/reasoning/config",
        json={**first, "relistening": {"enabled": True, "modalities": ["deep"]}},
    )
    assert b.status_code == 409
    assert stored["enabled"] is True and stored["relistening"]["enabled"] is False
    fresh = a.json()
    c = client.post(
        "/api/owner/reasoning/config",
        json={**fresh, "relistening": {"enabled": True, "modalities": ["deep"]}},
    )
    assert c.status_code == 200 and stored["enabled"] and stored["relistening"]["enabled"]
    assert "_revision" not in stored
