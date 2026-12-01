"""Fixed, bounded Oída invalidations. Evidence is re-read through monitoring/state."""

import asyncio
import base64
import json
import re
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener
from urllib.request import Request as URLRequest

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from .owner_binding import admission_headers
from .owners import NoRedirect
from .source_inputs import owner_request

CONTRACT = "khipu/monitoring-change-stream/v1"
OWNER_CONTRACT = "oida/owner-change-stream/v1"
FRAME_BYTES = 1024
STREAM_BYTES = 65536
STREAM_FRAMES = 100
PRODUCER = re.compile(r"oida:[0-9a-f-]{36}\Z")


def cursor_for(producer, sequence):
    return (
        base64.urlsafe_b64encode(json.dumps([producer, sequence], separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def decode_cursor(value):
    if value is None:
        return None, 0
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value):
            raise ValueError
        producer, sequence = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if not isinstance(producer, str) or not PRODUCER.fullmatch(producer):
            raise ValueError
        if type(sequence) is not int or not 0 <= sequence <= 2**53 - 1:
            raise ValueError
        if cursor_for(producer, sequence) != value:
            raise ValueError
        return producer, sequence
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Invalid monitoring cursor") from exc


def read_frame(response, budget=None):
    """Accept only one bounded, single-data-line SSE frame from the declared owner."""
    line = response.readline(FRAME_BYTES + 1)
    if not line:
        return None
    if len(line) > FRAME_BYTES or not line.startswith(b"data: ") or not line.endswith(b"\n"):
        raise ValueError("Invalid owner change frame")
    boundary = response.readline(3)
    if boundary != b"\n" or len(line) + len(boundary) > FRAME_BYTES:
        raise ValueError("Invalid owner change frame boundary")
    if budget is not None:
        budget[0] += len(line) + len(boundary)
        if budget[0] > STREAM_BYTES:
            raise ValueError("Owner stream exceeded its byte limit")
    value = json.loads(line[6:])
    if not isinstance(value, dict) or set(value) != {
        "contract",
        "kind",
        "producer_id",
        "sequence",
        "replay",
    }:
        raise ValueError("Invalid owner change fields")
    if (
        value["contract"] != OWNER_CONTRACT
        or value["kind"] not in {"snapshot", "change", "gap", "heartbeat"}
        or not isinstance(value["producer_id"], str)
        or not PRODUCER.fullmatch(value["producer_id"])
        or type(value["sequence"]) is not int
        or not 0 <= value["sequence"] <= 2**53 - 1
        or type(value["replay"]) is not bool
    ):
        raise ValueError("Invalid owner change contract")
    return value


def open_stream(origin, producer, sequence):
    catalog = owner_request(origin, "/owner/changes/capabilities", timeout=2, response_limit=4096)
    expected = dict(
        contract=OWNER_CONTRACT,
        owner="oida",
        route="/owner/changes",
        payload="invalidation_only",
        coverage="owner_journal",
        replay="coalesced_watermark",
        duration_seconds=60,
        frame_bytes=1024,
        stream_bytes=65536,
        frame_count=100,
        heartbeat_seconds=5,
    )
    if catalog != expected:
        raise HTTPException(503, "Owner change contract unavailable; polling remains active")
    path = "/owner/changes"
    if producer is not None:
        path += "?" + urlencode(dict(producer_id=producer, after_sequence=sequence))
    headers = admission_headers(origin, path)
    response = build_opener(ProxyHandler({}), NoRedirect()).open(
        URLRequest(origin + path, headers={"Accept": "text/event-stream", **headers}), timeout=8
    )
    if response.headers.get_content_type() != "text/event-stream":
        response.close()
        raise ValueError("Owner did not return the declared stream")
    return response


def frame(kind, cursor=None, replay=False):
    value = dict(contract=CONTRACT, kind=kind, cursor=cursor, replay=replay)
    return ("data: " + json.dumps(value, separators=(",", ":")) + "\n\n").encode()


def build_router(origins, generation_ready=lambda: True, *, router=None):
    # Register on the caller's router so inventories and policy coverage see the
    # same complete path as FastAPI dispatch (included routers can be lazy).
    if router is None:
        router = APIRouter(prefix="/api/owner/monitoring")
    connected = 0

    @router.get("/events")
    async def events(request: Request, cursor: str | None = Query(None, max_length=256)):
        nonlocal connected
        from .operation_policy import require_local

        require_local(request)
        if not generation_ready():
            raise HTTPException(409, "Workspace generation changed")
        producer, sequence = decode_cursor(cursor)
        if "oida" not in origins:
            raise HTTPException(503, "No declared owner stream; polling remains active")
        if connected >= 4:
            raise HTTPException(429, "Monitoring stream capacity reached")
        connected += 1
        released = False
        deferred_close = False

        def release():
            nonlocal connected, released
            if not released and not deferred_close:
                released = True
                connected -= 1

        class BoundStream(StreamingResponse):
            async def __call__(self, scope, receive, send):
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    release()

        async def stream():
            nonlocal deferred_close
            response = None
            sent = 0
            started = time.monotonic()
            previous = sequence
            identity = producer
            budget = [0]
            try:
                opening = asyncio.create_task(
                    asyncio.to_thread(open_stream, origins["oida"], producer, sequence)
                )
                try:
                    response = await asyncio.shield(opening)
                except asyncio.CancelledError:
                    # to_thread cannot cancel a socket open. Retain its capacity
                    # slot and close the late result, rather than orphaning it.
                    deferred_close = True

                    def close_late(task):
                        nonlocal deferred_close
                        try:
                            task.result().close()
                        except Exception:
                            pass
                        finally:
                            deferred_close = False
                            release()

                    opening.add_done_callback(close_late)
                    raise
                for _ in range(STREAM_FRAMES):
                    if (
                        time.monotonic() - started >= 55
                        or await request.is_disconnected()
                        or not generation_ready()
                    ):
                        break
                    value = await asyncio.to_thread(read_frame, response, budget)
                    if value is None:
                        break
                    if not generation_ready() or await request.is_disconnected():
                        break
                    if identity is not None and value["producer_id"] != identity:
                        raise ValueError("Owner producer changed")
                    if value["sequence"] < previous or (
                        value["kind"] == "heartbeat" and value["sequence"] != previous
                    ):
                        raise ValueError("Owner cursor moved inconsistently")
                    if value["kind"] == "change" and value["sequence"] <= previous:
                        raise ValueError("Owner change did not advance")
                    identity, previous = value["producer_id"], value["sequence"]
                    raw = frame(value["kind"], cursor_for(identity, previous), value["replay"])
                    sent += len(raw)
                    if sent > STREAM_BYTES:
                        break
                    yield raw
            except Exception:
                # Error detail from a remote owner is never passed into the browser.
                # Reset only hints, then perform a fresh, independently disclosed read.
                if generation_ready() and not await request.is_disconnected():
                    yield frame("fallback")
            finally:
                if response is not None:
                    response.close()
                release()

        return BoundStream(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return router
