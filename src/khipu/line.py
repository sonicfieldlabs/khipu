"""The line: everything that is to be heard waits here (``khipu/listening-line/v1``).

Khipu hears one thing at a time. The line is the listening queue with sessions among its items:
a listening (a preset, a sound) or a session order. The transport takes it in this order: the
agenda when an entry is due, items marked "next", a directed session that gave way to one of
them, the waiting items, and the background when nothing waits. A running session gives way at
its next boundary (the end of a window of a station or an input, the end of a file heard whole,
a pause between pulses), never in the middle of a listening. "Next" and "skip" are the owner's.

An order naming another workspace is held in that workspace's own line and waits for it: it is
never heard in the workspace that is open.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

LOGGER = logging.getLogger(__name__)
CONTRACT = "khipu/listening-line/v1"
SESSION_ORDER_BYTES = 32 * 1024


class SkipTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run: str = Field(min_length=1, max_length=256)
    session: str | None = Field(default=None, min_length=1, max_length=256)


def state_of(item: dict) -> str:
    """The line's word for a queue item's status."""
    return {
        "queued": "waiting",
        "dispatching": "dispatching",
        "dispatched": "heard",
    }.get(item["status"], item["status"])


def line_item(item: dict, place: int | None = None, ahead: list[str] | None = None) -> dict:
    from .listening_queue import public

    value = public(item)
    value.update(
        contract=CONTRACT,
        kind="session" if item["kind"] == "session" else "listening",
        listening=None if item["kind"] == "session" else item["kind"],
        state=state_of(item),
        next=bool(item.get("next")),
    )
    if item["kind"] == "session":
        value.pop("body", None)
        value["summary"] = dict(value.get("summary") or {})
    if place is not None:
        value["position"] = dict(place=place, behind=ahead or [])
    return value


def build_router(
    queue_router,
    get_sessions,
    get_transport,
    get_control,
    get_programs,
    workspace=None,
    workspace_registry=None,
):
    from .listening_queue import EXPIRES_SECONDS, REQUEST_ID, QueueError, release_arrivals
    from .operation_policy import agent_of, ingress
    from .sessions import SessionError, SessionOrder, digest
    from .sqlite_util import readonly

    router = APIRouter(prefix="/api/owner/line")

    def _registry():
        if workspace_registry is not None:
            return workspace_registry
        from .workspace import WorkspaceRegistry

        return WorkspaceRegistry()

    def current():
        """What is being heard now: a session's window, a run, or a program."""
        sessions = get_sessions()
        running = sessions.running()
        if running:
            value = sessions.get(running["id"])
            return dict(kind="session", id=value["id"], title=value["title"],
                        background=running["background"], yielding=running["yielding"], run=running.get("run"),
                        current=value.get("current"), state=value["state"])  # fmt: skip
        control = get_control()
        for identifier, thread in list(control.threads.items()):
            if thread.is_alive():
                run = control.get(identifier)
                return dict(kind="run", id=identifier,
                            label=((run.get("options") or {}).get("source") or {}).get("label"),
                            stage=run.get("stage"))  # fmt: skip
        programs = get_programs()
        for identifier, live in list(programs.live.items()):
            if live["thread"].is_alive():
                return dict(kind="program", id=identifier, step=live["program"].get("step"))
        return None

    def agenda(transport):
        upcoming = []
        horizon = transport.store.clock() + 24 * 3600
        for entry in transport.store.entries():
            due = entry.get("next_occurrence")
            if entry.get("enabled") and due is not None and due <= horizon:
                upcoming.append(dict(entry=entry.get("id"), target=entry.get("target"), due=due))
        upcoming.sort(key=lambda e: e["due"])
        return upcoming[:10]

    elsewhere_cache: dict[str, tuple[tuple[int, int, int, int], int]] = {}
    elsewhere_lock = threading.Lock()

    def _queue_fingerprint(path: Path) -> tuple[int, int, int, int] | None:
        try:
            st = path.stat()
        except OSError:
            return None
        wal = path.with_name(path.name + "-wal")
        try:
            wst = wal.stat()
            wal_sig = (wst.st_mtime_ns, wst.st_size)
        except OSError:
            wal_sig = (0, 0)
        return (st.st_mtime_ns, st.st_size, wal_sig[0], wal_sig[1])

    def elsewhere():
        """Orders waiting in the lines of workspaces that are not open."""
        try:
            registry = _registry()
            workspaces = list(registry.list())
        except Exception:
            LOGGER.warning("Failed to list workspaces for elsewhere line summary", exc_info=True)
            return []
        here = getattr(workspace, "id", None)
        found = []
        active_keys: set[str] = set()
        for value in workspaces:
            if value.get("id") == here or value.get("archived"):
                continue
            slug = value.get("slug")
            if not slug:
                continue
            path = registry.workspaces / slug / "station" / "control" / "listening-queue.sqlite3"
            fingerprint = _queue_fingerprint(path)
            if fingerprint is None:
                continue
            key = str(path)
            active_keys.add(key)
            with elsewhere_lock:
                cached = elsewhere_cache.get(key)
            if cached is not None and cached[0] == fingerprint:
                count = cached[1]
            else:
                try:
                    with readonly(path, timeout=2) as db:
                        count = db.execute(
                            "SELECT count(*) FROM items WHERE status='queued'"
                        ).fetchone()[0]
                except (sqlite3.Error, OSError):
                    LOGGER.warning("Skipping unreadable sibling queue %s", path, exc_info=True)
                    with elsewhere_lock:
                        elsewhere_cache[key] = (fingerprint, 0)
                    continue
                post_fp = _queue_fingerprint(path) or fingerprint
                with elsewhere_lock:
                    elsewhere_cache[key] = (post_fp, count)
            if count:
                found.append(dict(workspace=slug, waiting=count))
        with elsewhere_lock:
            for stale in [k for k in elsewhere_cache if k not in active_keys]:
                elsewhere_cache.pop(stale, None)
        return found

    @router.get("")
    def listing(request_id: str | None = None):
        transport = get_transport()
        waiting, done, expired = transport.queue.items()
        release_arrivals(expired)
        sessions = get_sessions()
        yielded = sessions.yielded()
        ahead, items = [], []
        for index, item in enumerate(waiting):
            items.append(line_item(item, index + 1, list(ahead)))
            ahead.append(item["id"])
        result = dict(
            contract=CONTRACT,
            transport=transport.mode,
            current=current(),
            waiting=items,
            yielded=[y for y in yielded if not y["background"]],
            background=next((y for y in yielded if y["background"]), None),
            agenda=agenda(transport),
            settled=[line_item(item) for item in done[:10]],
            elsewhere=elsewhere(),
        )
        if request_id is not None:
            if not REQUEST_ID.fullmatch(request_id):
                raise HTTPException(422, "Invalid request id")
            found_item = transport.queue.by_request(request_id)
            result["requested"] = line_item(found_item) if found_item else None
        return result

    def place_session(body: dict, entered: str, agent: str | None):
        raw = body.get("order")
        try:
            order = SessionOrder.model_validate(raw)
        except ValidationError as exc:
            error = exc.errors()[0]
            where = ".".join(str(p) for p in error["loc"])
            raise HTTPException(422, f"order.{where}: {error['msg']}"[:300]) from exc
        here = {w for w in (getattr(workspace, "id", None), getattr(workspace, "slug", None)) if w}
        target = order.workspace
        from .sessions import proposed_of

        origin = dict(
            ingress=entered,
            **({"device_label": body["device_label"]} if isinstance(body.get("device_label"), str) and 0 < len(body["device_label"]) <= 80 else {}),
            **({"agent": agent} if agent else {}),
            **(proposed_of(body) if not agent else {}),
        )  # fmt: skip
        summary = dict(label=order.title, kind="session", timing=order.timing.form,
                       background=order.background)  # fmt: skip
        if target and here and target not in here:
            # Held in that workspace's own line; it waits there and is never heard here.
            from .listening_queue import ListeningQueue

            registry = _registry()
            match = next(
                (
                    v
                    for v in registry.list()
                    if target in {v.get("id"), v.get("slug")} and not v.get("archived")
                ),
                None,
            )
            if match is None:
                raise HTTPException(404, f"No workspace that is not archived is called {target}")
            line = ListeningQueue(registry.workspaces / match["slug"] / "station" / "control")
            expected = digest(order)
            if body.get("digest") not in (None, expected):
                raise HTTPException(
                    409, "The order changed since it was prepared; prepare it again"
                )
            # The same approval and class as an order placed here; it is prepared again, with
            # that workspace's switches, when its own line takes it.
            approved = bool(agent and body.get("approved_by_owner") is True)
            item, created, _expired = line.enqueue(
                request_id=body.get("request_id"), kind="session",
                body=dict(order=order.model_dump(mode="json"), digest=expected,
                          **({"approved_by_owner": True} if approved else {})),
                preset=None, origin=origin, summary=summary,
                initiator_class="model_proposed_admitted" if agent or origin.get("proposed_by") else None,
            )  # fmt: skip
            value = line_item(item)
            value["state"] = "waiting_workspace"
            value["workspace"] = match["slug"]
            return value, created
        sessions = get_sessions()
        try:
            # Only an agent's order carries the owner's approval, set by its host after asking.
            approved = bool(agent and body.get("approved_by_owner") is True)
            preview = sessions.prepare(raw, agent=agent, approved=approved)[0]
        except SessionError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        if body.get("digest") != preview["digest"]:
            raise HTTPException(
                409, "Send the digest of the order's preview; the order changed or was not prepared"
            )
        try:
            item, created, expired = queue_router.queue().enqueue(
                request_id=body.get("request_id"), kind="session",
                body=dict(order=preview["order"], digest=preview["digest"],
                          **({"approved_by_owner": True} if approved else {})),  # fmt: skip
                preset=None, origin=origin, summary=summary,
                expires=queue_router.queue().clock() + EXPIRES_SECONDS,
                initiator_class="model_proposed_admitted" if agent or origin.get("proposed_by") else None,
            )  # fmt: skip
        except QueueError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        release_arrivals(expired)
        return line_item(item), created

    @router.post("")
    async def order(request: Request, response: Response):
        import asyncio

        from .listening_queue import Order

        agent = agent_of(request)
        raw = await request.body()
        if len(raw) > (256 * 1024 if agent else SESSION_ORDER_BYTES):
            raise HTTPException(413, "The order is too large")
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(422, "Expected a JSON object") from exc
        if not isinstance(body, dict) or body.get("kind") not in {"listening", "session"}:
            raise HTTPException(422, "kind: listening or session")
        if body.pop("kind") == "session":
            value, created = await asyncio.to_thread(place_session, body, ingress(request), agent)
        else:
            try:
                parsed = Order.model_validate(body)
            except ValidationError as exc:
                first = exc.errors()[0]
                where = ".".join(str(part) for part in first["loc"]) or "order"
                raise HTTPException(422, f"{where}: {first['msg']}"[:300]) from exc
            placed, created = await asyncio.to_thread(
                queue_router.place, parsed, ingress(request), agent
            )
            value = placed if parsed.dry_run else line_item(queue_router.queue().get(placed["id"]))
        if created:
            response.status_code = 201
        return value

    @router.post("/skip")
    def skip(request: Request, target: SkipTarget | None = None):
        if agent_of(request):
            raise HTTPException(403, "Skipping what is heard is the owner's")
        changed = HTTPException(409, "The listening changed. Refresh and choose the current audio.")
        if not target:
            raise changed
        sessions = get_sessions()
        if target.session:
            skipped = sessions.skip(expected_session=target.session, expected_run=target.run)
            if not skipped:
                raise changed
            return dict(skipped="session", **skipped)
        if sessions.running():
            raise changed
        control = get_control()
        with control.lock:
            thread = control.threads.get(target.run)
            event = control.events.get(target.run)
            if not thread or not thread.is_alive() or control.reserved_by or not event:
                raise changed
            event.set()
            return dict(skipped="run", run=target.run)

    @router.post("/{identifier}/{action}")
    def act(identifier: str, action: str, request: Request):
        agent = agent_of(request)
        queue = queue_router.queue()
        try:
            item = queue.get(identifier)
            if action == "next":
                if agent:
                    raise HTTPException(403, "Putting an item first is the owner's")
                return line_item(queue.mark_next(identifier))
            if action == "cancel":
                if agent and item["origin"].get("agent") != agent:
                    raise HTTPException(403, "An agent cancels only what it ordered")
                cancelled = queue.cancel(identifier)
                release_arrivals([cancelled])
                return line_item(cancelled)
        except QueueError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        raise HTTPException(404, "route not available")

    return router
