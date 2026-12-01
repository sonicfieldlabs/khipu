import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu.local_research import build_router


def test_selected_local_actions_use_only_owner_routes(monkeypatch):
    calls = []

    def owner(origin, path, **kwargs):
        calls.append((origin, path, kwargs))
        return {"fixture": True}

    monkeypatch.setattr("khipu.local_research.owner_request", owner)
    app = FastAPI()
    app.include_router(build_router(dict(oida="http://127.0.0.1:19991")))
    http = TestClient(app)
    for suffix, target in [
        ("status", "/research/local/status"),
        ("catalog", "/research/local/catalog"),
        ("recipes", "/reasoning/workspace/recipes"),
        ("sessions/conv_test", "/reasoning/workspace/sessions/conv_test"),
        ("jobs/job_test", "/reasoning/workspace/jobs/job_test"),
    ]:
        assert http.get("/api/owner/research/local/" + suffix).status_code == 200
        assert calls[-1][1] == target
    for action, target in [
        ("read", "/research/local/read"),
        ("ask", "/reasoning/workspace/ask"),
        ("recipes/preview", "/reasoning/workspace/recipes/preview"),
    ]:
        assert (
            http.post(
                "/api/owner/research/local/" + action, json={"passage_id": "selected"}
            ).status_code
            == 200
        )
        assert calls[-1][0] == "http://127.0.0.1:19991" and calls[-1][1] == target
        assert json.loads(calls[-1][2]["data"]) == {"passage_id": "selected"}
    before = len(calls)
    assert http.post("/api/owner/research/local/read", json=[]).status_code == 400
    assert http.post("/api/owner/research/local/read", content=b"x" * 65537).status_code == 413
    assert http.get("/api/owner/research/local/jobs/with.dot").status_code == 422
    assert http.post("/api/owner/research/local/export", json={}).status_code == 404
    assert len(calls) == before


def test_missing_owner_and_external_origin_fail_closed():
    app = FastAPI()
    app.include_router(build_router({}))
    assert TestClient(app).get("/api/owner/research/local/status").status_code == 503
    with pytest.raises(ValueError):
        build_router(dict(oida="https://example.org"))


def test_p5_record_relations_and_cancel_forward_with_current_anchor_gate(monkeypatch):
    calls = []

    def owner(origin, path, **kwargs):
        calls.append((origin, path, kwargs))
        return {"fixture": True}

    monkeypatch.setattr("khipu.local_research.owner_request", owner)
    app = FastAPI()
    app.include_router(
        build_router(dict(oida="http://127.0.0.1:19991", akousmata="http://127.0.0.1:19992"))
    )
    http = TestClient(app)
    assert http.get("/api/owner/research/local/records/akm_fixture").status_code == 200
    assert calls[-1][1] == "/reasoning/workspace/records/akm_fixture"
    assert (
        http.get(
            "/api/owner/research/local/relations/akm_fixture?cursor=opaque%2Bcursor"
        ).status_code
        == 200
    )
    assert calls[-2][0] == "http://127.0.0.1:19991"
    assert calls[-1][0] == "http://127.0.0.1:19992"
    assert calls[-1][1].endswith("/listening-relations?limit=50&cursor=opaque%2Bcursor")
    assert http.post("/api/owner/research/local/jobs/inquiry/cancel", json={}).status_code == 200
    assert (
        calls[-1][1] == "/reasoning/workspace/jobs/inquiry/cancel" and calls[-1][2]["data"] == b"{}"
    )
    assert http.post("/api/owner/research/local/jobs/inquiry/abandon", json={}).status_code == 200
    assert calls[-1][1] == "/reasoning/workspace/jobs/inquiry/abandon"


def test_p5_withheld_anchor_never_reads_canonical_relations(monkeypatch):
    from fastapi import HTTPException

    calls = []

    def owner(origin, path, **kwargs):
        calls.append(origin)
        raise HTTPException(423, "Account withheld")

    monkeypatch.setattr("khipu.local_research.owner_request", owner)
    app = FastAPI()
    app.include_router(
        build_router(dict(oida="http://127.0.0.1:19991", akousmata="http://127.0.0.1:19992"))
    )
    assert TestClient(app).get("/api/owner/research/local/relations/akm_fixture").status_code == 423
    assert calls == ["http://127.0.0.1:19991"]
