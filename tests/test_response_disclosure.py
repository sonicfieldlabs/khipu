"""Final current authority, bounded fallback buffering, no successful JSON reparse."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import StreamingResponse

from khipu import disclosure
from khipu.response_disclosure import OwnerJSONResponse, checked, finalize_response

DECISION = {"contract": "oida/routing-decision/v1", "id": "decision", "text": "PRIVATE_CANARY"}


def test_monitor_without_decisions_does_not_queue_behind_slow_owner_reads():
    async def snapshot():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        release = threading.Event()
        occupied = loop.run_in_executor(None, release.wait)
        try:
            async with asyncio.timeout(1):
                return await checked(
                    {"runs": []},
                    {"path": "/api/owner/monitoring/state"},
                    {"oida": "http://127.0.0.1:1"},
                )
        finally:
            release.set()
            await occupied

    assert asyncio.run(snapshot())["disclosure"]["state"] == "complete"


def test_monitor_rechecks_dependencies_even_when_payload_contains_no_ids(monkeypatch):
    seen = []

    def owner(*args, **kwargs):
        seen.append(json.loads(kwargs["data"])["ids"])
        return {"states": {"decision": False}}

    monkeypatch.setattr(disclosure, "owner_request", owner)
    scope = {
        "path": "/api/owner/monitoring/state",
        "state": {"routing_dependencies": ["decision"]},
    }
    value = {"runs": [{"id": "one", "status": "done", "source": "PRIVATE_CANARY"}]}
    result = asyncio.run(checked(value, scope, {"oida": "http://127.0.0.1:1"}))
    assert seen == [["decision"]]
    assert result["disclosure"]["state"] == "partial"
    assert result["runs"] == [{"id": "one", "status": "done"}]


def test_typed_response_checks_latest_authority_without_json_reparse(monkeypatch):
    allowed = True
    calls = []

    def owner(*args, **kwargs):
        calls.append(allowed)
        return {"states": {"decision": allowed}}

    monkeypatch.setattr(disclosure, "owner_request", owner)
    app = FastAPI(default_response_class=OwnerJSONResponse)
    app.state.disclosure_origins = {"oida": "http://127.0.0.1:1"}

    @app.get("/api/owner/test")
    def route():
        nonlocal allowed
        disclosure.ensure_routing_disclosure(DECISION, app.state.disclosure_origins)
        allowed = False
        return {"nested": [DECISION, DECISION]}

    response = TestClient(app).get("/api/owner/test")
    assert response.status_code == 423 and "CANARY" not in response.text
    assert calls == [True, False]


def test_typed_response_reuses_value_and_deduplicates_ids(monkeypatch):
    app = FastAPI(default_response_class=OwnerJSONResponse)
    app.state.disclosure_origins = {"oida": "http://127.0.0.1:1"}
    seen = []

    def owner(*args, **kwargs):
        seen.append(json.loads(kwargs["data"])["ids"])
        return {"states": {"decision": True}}

    monkeypatch.setattr(disclosure, "owner_request", owner)

    @app.get("/api/owner/test")
    def route():
        return [DECISION] * 100

    # Instrument JSON parsing; only the mock owner's request payload is decoded.
    loads = json.loads
    parsed_sizes = []

    def parse(raw, *args, **kwargs):
        parsed_sizes.append(len(raw))
        return loads(raw, *args, **kwargs)

    monkeypatch.setattr(json, "loads", parse)
    response = TestClient(app).get("/api/owner/test")
    assert response.status_code == 200 and "PRIVATE_CANARY" in response.text
    assert seen == [["decision"]]
    assert max(parsed_sizes, default=0) < 100


@pytest.mark.parametrize("unavailable", [False, True])
def test_fallback_denies_revoked_or_unavailable_authority(monkeypatch, unavailable):
    def owner(*a, **k):
        if unavailable:
            raise OSError("offline")
        return {"states": {"decision": False}}

    monkeypatch.setattr(disclosure, "owner_request", owner)
    app = FastAPI()

    @app.middleware("http")
    async def boundary(request, call_next):
        return await finalize_response(
            await call_next(request), request, {"oida": "http://127.0.0.1:1"}
        )

    @app.get("/api/owner/test")
    def route():
        return DECISION

    response = TestClient(app).get("/api/owner/test")
    assert response.status_code == 423 and "CANARY" not in response.text


def test_stream_bound_closes_producer_without_partial_disclosure(monkeypatch):
    monkeypatch.setattr("khipu.response_disclosure.response_limit", lambda _: 64)
    closed = []
    app = FastAPI()

    @app.middleware("http")
    async def boundary(request, call_next):
        return await finalize_response(await call_next(request), request, {})

    @app.get("/api/owner/test")
    def route():
        async def parts():
            try:
                for _ in range(100):
                    yield b"PRIVATE_CANARY" * 10
            finally:
                closed.append(True)

        return StreamingResponse(parts(), media_type="application/json")

    response = TestClient(app).get("/api/owner/test")
    assert response.status_code == 413 and "CANARY" not in response.text and closed


def test_traversal_and_dependency_bounds():
    value = {}
    for _ in range(66):
        value = {"next": value}
    with pytest.raises(Exception) as error:
        disclosure.routing_decision_ids(value)
    assert error.value.status_code == 413
    with pytest.raises(Exception) as error:
        disclosure.routing_decision_ids([{**DECISION, "id": str(i)} for i in range(2001)])
    assert error.value.status_code == 413
