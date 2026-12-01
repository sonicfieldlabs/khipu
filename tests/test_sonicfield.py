import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu.sonicfield import build_router


def client(origins):
    app = FastAPI()
    app.include_router(build_router(origins))
    return TestClient(app)


def test_public_actions_forward_to_bound_owner_only(monkeypatch):
    calls = []

    def call(origin, path, **kwargs):
        calls.append((origin, path, kwargs))
        return dict(contract="oida/sonicfield-result/v1", outcome="retrieved", references=[])

    monkeypatch.setattr("khipu.sonicfield.owner_request", call)
    http = client(dict(oida="http://127.0.0.1:19991"))
    for action, payload in [
        ("search", dict(query="oída ch’ixi", families=["lexicon"])),
        ("record", dict(family="library", slug="fixture", expectedId="fixture")),
        ("page", dict(url="https://sonicfield.org/wiki/fixture")),
        ("relations", dict(slug="fixture")),
    ]:
        r = http.post("/api/owner/sonicfield/" + action, json=payload)
        assert r.status_code == 200
        origin, path, options = calls[-1]
        assert origin == "http://127.0.0.1:19991" and path == "/sonicfield/" + action
        assert (
            json.loads(options["data"]) == payload and options["response_limit"] == 2 * 1024 * 1024
        )
    http.get("/api/owner/sonicfield/status")
    assert calls[-1][1] == "/sonicfield/public/status"
    before = len(calls)
    assert http.post("/api/owner/sonicfield/install", json={}).status_code == 404
    assert http.post("/api/owner/sonicfield/search", json=[]).status_code == 400
    assert http.post("/api/owner/sonicfield/search", content=b"x" * 65537).status_code == 413
    assert len(calls) == before


def test_missing_owner_is_explicit_and_external_origin_refused():
    assert client({}).get("/api/owner/sonicfield/status").status_code == 503
    with pytest.raises(ValueError):
        build_router(dict(oida="https://example.org"))
