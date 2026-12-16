"""Delayed owner I/O must not monopolize the Khipu ASGI loop or escape admission."""

import asyncio
import json
import threading

import httpx
import pytest
from fastapi import HTTPException

from khipu import generation
from khipu.server import create_app

pytestmark = pytest.mark.usefixtures("station_transport_store")
CATALOG = {
    "generators": [{"id": "fixture", "available": True, "provider": "mock", "model": "fixture"}]
}


@pytest.mark.parametrize("action", ["load", "reboot"])
@pytest.mark.parametrize("delayed", ["/workspace/capabilities", "dispatch"])
def test_delayed_model_control_keeps_same_event_loop_responsive(monkeypatch, action, delayed):
    entered, release = threading.Event(), threading.Event()
    calls = []
    app = create_app(owner_urls={"germ": "http://127.0.0.1:19992"})
    manager = app.state.transport()
    route = "/models/" + action
    waiting = route if delayed == "dispatch" else delayed

    def owner(origin, path, **kwargs):
        calls.append((path, kwargs, threading.get_ident()))
        if path == waiting:
            entered.set()
            assert release.wait(5), "test did not release delayed owner"
        if path == "/models":
            return {"providers": [dict(id="mock", available=True)]}
        return CATALOG if path == "/workspace/capabilities" else {"status": "ready"}

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)

    async def exercise():
        loop_thread = threading.get_ident()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            task = asyncio.create_task(
                client.post("/api/owner/generation/models/" + action, json={"model": "fixture"})
            )
            try:
                # Polling an event from the same loop makes an accidental blocking call
                # fail: its owner wait expires before the status/stop checks can execute.
                async with asyncio.timeout(2):
                    while not entered.is_set():
                        if task.done():
                            result = await task
                            pytest.fail(
                                f"Model request ended before owner lookup: {result.status_code}: {result.text}"
                            )
                        await asyncio.sleep(0.005)
                assert not release.is_set()
                state = await asyncio.wait_for(client.get("/api/owner/transport/state"), 1)
                assert state.status_code == 200
                stopped = await asyncio.wait_for(client.post("/api/owner/transport/stop"), 1)
                assert stopped.status_code == 200
                assert manager.mode == "stopped"
                assert all(thread != loop_thread for _, _, thread in calls)
            finally:
                release.set()
            result = await asyncio.wait_for(task, 2)
        assert manager.requests == 0
        assert calls[0][1]["timeout"] == generation.CAPABILITIES_TIMEOUT
        if delayed != "dispatch":
            assert result.status_code == 409
            assert [path for path, _, _ in calls] == ["/workspace/capabilities"]
            assert manager.actions() == []  # Nothing was dispatched, no invented cancellation.
        else:
            assert result.status_code == 200
            dispatched = next(kwargs for path, kwargs, _ in calls if path == route)
            assert dispatched["timeout"] == generation.MODEL_CONTROL_TIMEOUT
            assert json.loads(dispatched["data"]) == {
                "provider": "mock",
                "model": "fixture",
                "device": "auto",
            }

    asyncio.run(exercise())


@pytest.mark.parametrize("at", ["lookup", "dispatch"])
def test_model_timeout_distinguishes_no_dispatch_from_unknown_owner_outcome(monkeypatch, at):
    from fastapi.testclient import TestClient

    app = create_app(owner_urls={"germ": "http://127.0.0.1:19992"})
    calls = []

    def owner(origin, path, **kwargs):
        calls.append(path)
        if path == "/models":
            return {"providers": [dict(id="mock", available=True)]}
        if path == "/workspace/capabilities" and at != "lookup":
            return CATALOG
        raise HTTPException(503, "fixture socket deadline")

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    response = TestClient(app).post("/api/owner/generation/models/load", json={"model": "fixture"})
    assert response.status_code == 503
    actions = app.state.transport().actions()
    if at == "lookup":
        assert calls == ["/workspace/capabilities"]
        assert actions == []
    else:
        assert len(actions) == 1 and actions[0]["status"] == "needs_review"
        assert actions[0]["path"] == "/models/load"
    assert app.state.transport().requests == 0
