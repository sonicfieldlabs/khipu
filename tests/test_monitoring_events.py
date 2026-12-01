"""Opaque hints must not bypass workspace or current evidence disclosure."""

import asyncio
import io
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu import monitoring_events as changes
from khipu.server import create_app
from khipu.workspace import WorkspaceRegistry

PRODUCER = "oida:00000000-0000-4000-8000-000000000000"
ORIGINS = {"oida": "http://127.0.0.1:19991"}


def wire(kind="snapshot", sequence=1, **extra):
    value = dict(
        contract=changes.OWNER_CONTRACT,
        kind=kind,
        producer_id=PRODUCER,
        sequence=sequence,
        replay=False,
    )
    value.update(extra)
    return ("data: " + json.dumps(value) + "\n\n").encode()


def request():
    async def disconnected():
        return False

    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        state=SimpleNamespace(),
        is_disconnected=disconnected,
    )


def api(ready=lambda: True):
    return changes.build_router(ORIGINS, ready).routes[0].endpoint


def test_cursor_is_canonical_bounded_and_generation_ephemeral():
    value = changes.cursor_for(PRODUCER, 42)
    assert changes.decode_cursor(value) == (PRODUCER, 42)
    for raw in [
        "",
        value + "=",
        "private/../path",
        changes.cursor_for(PRODUCER, True),
        changes.cursor_for("wrong", 0),
        changes.cursor_for(PRODUCER, 2**53),
    ]:
        with pytest.raises(HTTPException) as exc:
            changes.decode_cursor(raw)
        assert exc.value.status_code == 422


@pytest.mark.parametrize(
    "raw",
    [
        b"data: " + b"x" * 1024 + b"\n\n",
        wire(payload={"text": "PRIVATE_CANARY"}),
        wire(contract="wrong"),
        wire(sequence=True),
        wire(producer_id="PRIVATE_CANARY"),
        b"data: {}\nnot-a-boundary\n",
    ],
)
def test_malformed_private_or_oversized_frame_refused(raw):
    with pytest.raises(ValueError):
        changes.read_frame(io.BytesIO(raw))


def test_upstream_total_bytes_bounded():
    with pytest.raises(ValueError, match="byte limit"):
        changes.read_frame(io.BytesIO(wire()), [changes.STREAM_BYTES])


def test_stream_projects_replay_and_gap_without_evidence(tmp_path, monkeypatch):
    upstream = io.BytesIO(wire("change", 7, replay=True) + wire("gap", 10))
    calls = []
    monkeypatch.setattr(
        changes,
        "open_stream",
        lambda origin, producer, seq: calls.append((origin, producer, seq)) or upstream,
    )

    async def run():
        response = await api()(request(), changes.cursor_for(PRODUCER, 2))
        values = [json.loads(raw[6:]) async for raw in response.body_iterator]
        assert [v["kind"] for v in values] == ["change", "gap"]
        assert values[0]["replay"] is True
        assert changes.decode_cursor(values[-1]["cursor"]) == (PRODUCER, 10)
        assert upstream.closed

    asyncio.run(run())
    assert calls == [(ORIGINS["oida"], PRODUCER, 2)]


@pytest.mark.parametrize(
    "second",
    [
        wire("change", 0),
        wire("heartbeat", 2),
        wire("change", 2, producer_id="oida:11111111-1111-4111-8111-111111111111"),
        wire(payload={"text": "PRIVATE_CANARY"}),
    ],
)
def test_cursor_or_contract_failure_falls_back_without_forwarding_error(second, monkeypatch):
    upstream = io.BytesIO(wire() + second)
    monkeypatch.setattr(changes, "open_stream", lambda *args: upstream)

    async def run():
        response = await api()(request(), None)
        values = b"".join([raw async for raw in response.body_iterator])
        assert b"fallback" in values and b"PRIVATE_CANARY" not in values
        assert upstream.closed

    asyncio.run(run())


def test_stream_stops_when_workspace_changes(monkeypatch):
    current = [True]
    upstream = io.BytesIO(wire() + wire("change", 2))
    monkeypatch.setattr(changes, "open_stream", lambda *args: upstream)

    async def run():
        response = await api(lambda: current[0])(request(), None)
        assert b"snapshot" in await anext(response.body_iterator)
        current[0] = False
        assert [raw async for raw in response.body_iterator] == []
        assert upstream.closed

    asyncio.run(run())


def test_cancellation_during_open_closes_late_socket_and_retains_capacity(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    handles = []

    def open_late(*args):
        entered.set()
        assert release.wait(2)
        result = io.BytesIO(wire())
        handles.append(result)
        return result

    monkeypatch.setattr(changes, "open_stream", open_late)

    async def run():
        endpoint = api()
        response = await endpoint(request(), None)
        task = asyncio.create_task(anext(response.body_iterator))
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        pending = [await endpoint(request(), None) for _ in range(3)]
        with pytest.raises(HTTPException) as exc:
            await endpoint(request(), None)
        assert exc.value.status_code == 429
        release.set()
        for _ in range(50):
            await asyncio.sleep(0.002)
            if handles and handles[0].closed:
                break
        assert handles[0].closed
        # Consume and close each remaining response, freeing every slot.
        for item in pending:
            await anext(item.body_iterator)
            await item.body_iterator.aclose()

    asyncio.run(run())


def test_real_boundary_refuses_stale_cross_site_and_remote_before_stream(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    calls = []
    monkeypatch.setattr(
        changes, "open_stream", lambda *args: calls.append(args) or io.BytesIO(wire())
    )
    registry = WorkspaceRegistry(tmp_path / "workspaces")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="g1")
    app = create_app(owner_urls=ORIGINS, workspace_registry=registry, workspace_context=context)
    local = TestClient(app, client=("127.0.0.1", 50000))
    path = "/api/owner/monitoring/events"
    assert local.get(path).status_code == 409
    assert (
        local.get(
            path, headers={"X-Khipu-Workspace": context.id, "X-Khipu-Generation": "g0"}
        ).status_code
        == 409
    )
    assert local.get(path, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert (
        TestClient(app, client=("192.0.2.2", 50000))
        .get(path, headers={"X-Khipu-Workspace": context.id, "X-Khipu-Generation": "g1"})
        .status_code
        == 403
    )
    assert calls == []
    result = local.get(path, headers={"X-Khipu-Workspace": context.id, "X-Khipu-Generation": "g1"})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.headers["x-khipu-generation"] == "g1"
    assert b"PRIVATE" not in result.content


def test_undeclared_owner_stream_never_opened(monkeypatch):
    monkeypatch.setattr(changes, "owner_request", lambda *args, **kwargs: {"contract": "wrong"})
    monkeypatch.setattr(
        changes, "build_opener", lambda *args: pytest.fail("unqualified stream opened")
    )
    with pytest.raises(HTTPException):
        changes.open_stream(ORIGINS["oida"], None, 0)
