"""The listening queue: prepared listenings that wait until Khipu is free.

An item is an exact preparation: the options of a run or the plan of a program, its digest, the
preset it came from, where the order entered and when it expires
(`khipu/listening-queue/v1`). Nothing is interpreted when it is dispatched. The transport
dispatches it from its own tick, the oldest first, once at most: the execution is born with the
item's request id, which Control and the programs admit a single time.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .preparation import (
    PreparationError,
    build,
    envelope_problems,
    find_preset,
    payload_digest,
    window_chain,
    window_count,
)

CONTRACT = "khipu/listening-queue/v1"
ITEM = "khipu/listening-queue-item/v1"
LIMIT = 32
EXPIRES_SECONDS = 24 * 3600.0
# An order from the desk or the page names a preset and is small. An agent's order carries the
# whole preparation: a program of 24 steps is about 40 KiB.
ORDER_BYTES = 8192
PREPARED_ORDER_BYTES = 256 * 1024
DEFERRALS = 3
REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
ITEM_ID = re.compile(r"^lq_[a-f0-9]{24}$")
#: An item that will still be dispatched, or whose dispatch is not settled.
OPEN = ("queued", "dispatching")
SETTLED = ("dispatched", "refused", "needs_review", "cancelled", "expired")


class QueueError(Exception):
    """A refusal with the HTTP status it answers with."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_identifier() -> str:
    return "lq_" + uuid4().hex[:24]


def digest_of(kind: str, body: dict) -> str:
    return payload_digest(contract=ITEM, kind=kind, body=body)


class ListeningQueue:
    def __init__(self, root, clock=time.time):
        self.path = Path(root) / "listening-queue.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, request_id TEXT UNIQUE, "
                "status TEXT, position REAL, created REAL, payload TEXT)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS items_status ON items (status, position)")
            # The same counts can describe a different order. Include changes made by
            # another queue connection and roll back the revision with the mutation.
            db.execute(
                "CREATE TABLE IF NOT EXISTS queue_revision (id INTEGER PRIMARY KEY, value INTEGER)"
            )
            db.execute("INSERT OR IGNORE INTO queue_revision VALUES (1, 0)")
            for event in ("INSERT", "UPDATE", "DELETE"):
                db.execute(
                    f"CREATE TRIGGER IF NOT EXISTS queue_after_{event} AFTER {event} ON items "
                    "BEGIN UPDATE queue_revision SET value=value+1 WHERE id=1; END"
                )

    @contextmanager
    def db(self):
        from .sqlite_util import transaction

        with transaction(self.path, timeout=15) as db:
            yield db

    def _write(self, db, item: dict) -> dict:
        db.execute(
            "UPDATE items SET status=?, position=?, payload=? WHERE id=?",
            (item["status"], item["position"], json.dumps(item), item["id"]),
        )
        return item

    def _load(self, db, identifier: str) -> dict:
        row = db.execute("SELECT payload FROM items WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise QueueError(404, "Queue item not found")
        return json.loads(row[0])

    def _expire(self, db) -> list[dict]:
        """Queued items past their date are never dispatched; they say so."""
        now, expired = self.clock(), []
        for (raw,) in db.execute("SELECT payload FROM items WHERE status='queued'").fetchall():
            item = json.loads(raw)
            if now >= item["expires"]:
                item.update(status="expired", settled_at=iso(now))
                expired.append(self._write(db, item))
        return expired

    # -- orders --------------------------------------------------------------------------

    def enqueue(
        self,
        *,
        request_id: str | None,
        kind: str,
        body: dict,
        preset: str | None,
        origin: dict,
        arrival_id: str | None = None,
        summary: dict | None = None,
        expires_seconds: float = EXPIRES_SECONDS,
        expires: float | None = None,
        identifier: str | None = None,
        initiator_class: str | None = None,
    ) -> tuple[dict, bool, list[dict]]:
        """Hold one prepared listening. Returns the item, whether it is new, and what expired.

        The same request id with the same preparation answers with the item it made; with
        another preparation it is refused.
        """
        if kind not in {"run", "program", "session"}:
            raise QueueError(422, "A queue item is a run, a program or a session")
        identifier = identifier or new_identifier()
        if not ITEM_ID.fullmatch(identifier):
            raise QueueError(422, "Invalid queue item id")
        request_id = request_id or identifier
        if not REQUEST_ID.fullmatch(request_id):
            raise QueueError(422, "request_id: 8 to 80 letters, digits, hyphens or underscores")
        digest = digest_of(kind, body)
        now = self.clock()
        expires = now + expires_seconds if expires is None else expires
        with self.db() as db:
            expired = self._expire(db)
            known = db.execute(
                "SELECT payload FROM items WHERE request_id=?", (request_id,)
            ).fetchone()
            if known:
                item = json.loads(known[0])
                if item["sha256"] != digest:
                    raise QueueError(409, "This request id already names another listening")
                return item, False, expired
            waiting = db.execute("SELECT count(*) FROM items WHERE status='queued'").fetchone()[0]
            if waiting >= LIMIT:
                raise QueueError(409, f"The listening queue holds {LIMIT} items at most")
            last = db.execute("SELECT max(position) FROM items").fetchone()[0]
            item = dict(
                contract=ITEM,
                id=identifier,
                request_id=request_id,
                status="queued",
                kind=kind,
                body=body,
                sha256=digest,
                preset=preset,
                origin=dict(origin, queued_at=iso(now), queue_item=identifier),
                arrival_id=arrival_id,
                summary=summary or {},
                position=(last or 0.0) + 1.0,
                created=now,
                queued_at=iso(now),
                expires=expires,
                expires_at=iso(expires),
                deferrals=0,
                **({"initiator_class": initiator_class} if initiator_class else {}),
            )
            db.execute(
                "INSERT INTO items VALUES (?,?,?,?,?,?)",
                (identifier, request_id, "queued", item["position"], now, json.dumps(item)),
            )
            return item, True, expired

    def get(self, identifier: str) -> dict:
        with self.db() as db:
            return self._load(db, identifier)

    def by_request(self, request_id: str) -> dict | None:
        """The item an order's request id made, whatever became of it."""
        with self.db() as db:
            row = db.execute(
                "SELECT payload FROM items WHERE request_id=?", (request_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def items(self, *, settled: int = 20) -> tuple[list[dict], list[dict], list[dict]]:
        """The open items in dispatch order, the last settled ones, and what just expired."""
        with self.db() as db:
            expired = self._expire(db)
            waiting = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT payload FROM items WHERE status IN ('queued','dispatching') "
                    "ORDER BY position, created"
                )
            ]
            done = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT payload FROM items WHERE status NOT IN ('queued','dispatching') "
                    "ORDER BY created DESC LIMIT ?",
                    (settled,),
                )
            ]
        return waiting, done, expired

    def cancel(self, identifier: str) -> dict:
        with self.db() as db:
            item = self._load(db, identifier)
            if item["status"] != "queued":
                raise QueueError(
                    409, f"This item is {item['status']}; only a queued one is cancelled"
                )
            item.update(status="cancelled", settled_at=iso(self.clock()))
            return self._write(db, item)

    def mark_next(self, identifier: str) -> dict:
        """Put an item in front of everything waiting, and let it interrupt a directed session
        at that session's next boundary (the line's "next"). The owner's act."""
        with self.db() as db:
            item = self._load(db, identifier)
            if item["status"] != "queued":
                raise QueueError(409, f"This item is {item['status']}; only a queued one is moved")
            lowest = db.execute("SELECT min(position) FROM items WHERE status='queued'").fetchone()[
                0
            ]
            item["position"] = (lowest if lowest is not None else 1.0) - 1.0
            item["next"] = True
            return self._write(db, item)

    def peek(self) -> dict | None:
        """The item the line would take now, without expiring or changing anything."""
        with self.db() as db:
            row = db.execute(
                "SELECT payload FROM items WHERE status='queued' ORDER BY position, created LIMIT 1"
            ).fetchone()
        return json.loads(row[0]) if row else None

    def first(self, identifier: str) -> dict:
        with self.db() as db:
            item = self._load(db, identifier)
            if item["status"] != "queued":
                raise QueueError(409, f"This item is {item['status']}; only a queued one is moved")
            lowest = db.execute("SELECT min(position) FROM items WHERE status='queued'").fetchone()[
                0
            ]
            item["position"] = (lowest if lowest is not None else 1.0) - 1.0
            return self._write(db, item)

    # -- dispatch, for the transport alone -----------------------------------------------

    def next(self) -> tuple[dict | None, list[dict]]:
        """The oldest queued item, unchanged, and what expired on the way."""
        with self.db() as db:
            expired = self._expire(db)
            row = db.execute(
                "SELECT payload FROM items WHERE status='queued' ORDER BY position, created LIMIT 1"
            ).fetchone()
            return (json.loads(row[0]) if row else None), expired

    def after_preflight(self, selected: dict, status: str, **detail) -> tuple[bool, list[dict]]:
        """Commit an owner read only if the same preparation is still first in line."""
        with self.db() as db:
            expired = self._expire(db)
            row = db.execute(
                "SELECT payload FROM items WHERE status='queued' ORDER BY position, created LIMIT 1"
            ).fetchone()
            if not row or json.loads(row[0]) != selected:
                return False, expired
            item = dict(selected, status=status, **detail)
            if status in SETTLED:
                item["settled_at"] = iso(self.clock())
            self._write(db, item)
            return True, expired

    def settle(self, identifier: str, status: str, **detail) -> dict:
        """Record what became of an item. `dispatching` is written before the dispatch."""
        with self.db() as db:
            item = self._load(db, identifier)
            item.update(status=status, **detail)
            if status in SETTLED:
                item["settled_at"] = iso(self.clock())
            return self._write(db, item)

    def recover(self) -> list[dict]:
        """After a restart, a dispatch that was in progress is not known to have happened or
        not. It is held for review and never dispatched again."""
        held = []
        with self.db() as db:
            for (raw,) in db.execute(
                "SELECT payload FROM items WHERE status='dispatching'"
            ).fetchall():
                item = json.loads(raw)
                item.update(
                    status="needs_review",
                    settled_at=iso(self.clock()),
                    error="Khipu restarted while this listening was being dispatched; inspect "
                    "the execution before queuing it again",
                )
                held.append(self._write(db, item))
        return held

    def unresolved(self) -> bool:
        with self.db() as db:
            return bool(
                db.execute("SELECT 1 FROM items WHERE status='dispatching' LIMIT 1").fetchone()
            )

    def counts(self) -> dict:
        from contextlib import closing

        from .sqlite_util import connect

        with closing(connect(self.path, readonly=True)) as db:
            db.execute("BEGIN")
            revision = db.execute("SELECT value FROM queue_revision WHERE id=1").fetchone()[0]
            rows = dict(
                db.execute(
                    "SELECT status, count(*) FROM items "
                    "WHERE status IN ('queued','dispatching','needs_review') GROUP BY status"
                )
            )
        return dict(
            revision=revision,
            **{name: rows.get(name, 0) for name in ("queued", "dispatching", "needs_review")},
        )


_INTERNAL = {"body", "position", "created", "expires"}


def public(item: dict) -> dict:
    """An item as the owner routes answer it: what it will do, without the whole payload."""
    return {key: value for key, value in item.items() if key not in _INTERNAL}


def release_arrivals(items) -> None:
    """An item that is no longer waiting stops holding its arrival as queued."""
    from .arrivals import ArrivalError, store

    for item in items or ():
        if item.get("arrival_id"):
            try:
                store().unqueue(item["arrival_id"], item["id"])
            except (ArrivalError, OSError, sqlite3.Error):
                pass  # The arrival is gone or its store is not configured: nothing to release.


class Window(BaseModel):
    """Which part of the sound is heard: its first seconds, a chosen window, or all of it as a
    chain of consecutive windows."""

    model_config = ConfigDict(extra="forbid", strict=True)
    mode: str = Field(default="first", pattern="^(first|at|whole)$")
    start_seconds: int = Field(default=0, ge=0, le=86400)
    seconds: int | None = Field(default=None, ge=1, le=60)


class Order(BaseModel):
    """An order to listen with an existing preset, as the desk or the remote page gives it."""

    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,80}$")
    preset: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")
    # An agent's exact preparation (`khipu-mcp`), already digested and checked against its
    # envelope: `{"kind": "run", "options": …}` or `{"kind": "program", "plan": …}`. Only an order
    # that names its agent may carry one; the desk and the page launch presets.
    prepared: dict | None = None
    arrival_id: str | None = Field(default=None, pattern=r"^arr_[a-f0-9]{24}$")
    window: Window = Field(default_factory=Window)
    question: str | None = Field(default=None, max_length=2000)
    device_label: str | None = Field(default=None, min_length=1, max_length=80)
    # Said with this one order: what it does beyond the local envelope was read and is meant.
    confirm_outside: bool = False
    # Prepare and answer with what would be queued; hold nothing.
    dry_run: bool = False


def preset_name(preset: dict) -> str:
    """A run preset carries its name; a program preset's name is its plan's."""
    plan = preset.get("plan") if isinstance(preset.get("plan"), dict) else {}
    return str(preset.get("name") or plan.get("name") or preset.get("id"))[:80]


def arrivals_named(kind: str, body: dict) -> set[str]:
    """The arrivals a prepared listening names as its sources."""
    steps = [body["options"]] if kind == "run" else list(body["plan"].get("steps") or [])
    refs = {str(((step or {}).get("source") or {}).get("ref") or "") for step in steps}
    return {ref.removeprefix("arrival:") for ref in refs if ref.startswith("arrival:")}


def prepared_order(order: Order):
    """An agent's exact preparation, held as it was prepared: `(kind, body, summary, problems)`."""
    if order.preset is not None or order.window != Window():
        raise PreparationError("A prepared listening names no preset or window of its own")
    prepared = order.prepared or {}
    kind = prepared.get("kind")
    if (
        kind == "run"
        and isinstance(prepared.get("options"), dict)
        and set(prepared)
        == {
            "kind",
            "options",
        }
    ):
        body = dict(options=prepared["options"])
        steps = [prepared["options"]]
    elif (
        kind == "program"
        and isinstance(prepared.get("plan"), dict)
        and set(prepared)
        == {
            "kind",
            "plan",
        }
    ):
        body = dict(plan=prepared["plan"])
        steps = list(prepared["plan"].get("steps") or [])
    else:
        raise PreparationError("prepared: a run's options or a program's plan, as prepared")
    named = arrivals_named(kind, body)
    if len(named) > 1 or (order.arrival_id and named and order.arrival_id not in named):
        raise PreparationError("A prepared listening holds one arrival, the one it names")
    first = (steps[0].get("source") or {}) if steps else {}
    problems = envelope_problems(dict(kind=kind, **body), None, None, 0, bounds=False)
    summary = dict(
        preset=None,
        preset_name="Prepared by the agent",
        label=str(first.get("label") or "")[:256],
        source_kind=first.get("kind"),
        window="prepared",
        start_seconds=first.get("start_seconds", 0),
        seconds=first.get("seconds"),
        passes=len(steps) if kind == "program" else None,
        outside=problems,
    )
    return kind, body, summary, problems


def prepare_order(order: Order, run_presets, program_presets, arrival: dict | None):
    """The exact listening an order asks for: `(kind, body, summary, problems)`.

    A preset is launched as it is, with the arrival as its source when one is named. Loose
    options are not accepted: what an order may change is the source, the window and the question.
    """
    if order.prepared is not None:
        return prepared_order(order)
    if order.preset is None:
        raise PreparationError("Name a preset to listen with")
    run_preset, program_preset = find_preset(order.preset, run_presets, program_presets)
    preset = run_preset or program_preset
    source = None
    if arrival is not None:
        source = dict(
            kind="file", ref="arrival:" + arrival["id"], label=arrival["name"], mode="live"
        )
    window = order.window
    if window.mode == "whole" and (arrival is None or run_preset is None):
        raise PreparationError("Hearing a sound whole applies to an arrival and a run preset")
    payload, steps, _minutes = build(
        order.preset,
        run_preset,
        program_preset,
        source=source,
        seconds=window.seconds,
        start_seconds=window.start_seconds if window.mode == "at" else (0 if source else None),
        question=order.question,
    )
    passes = len(steps) if payload["kind"] == "run" else None
    if window.mode == "whole":
        options = payload["options"]
        seconds = int(min(60, max(1, round(options["source"].get("seconds", 10)))))
        duration = arrival["measured"]["duration_seconds"]
        if window_count(duration, seconds) > 1:
            payload, passes = window_chain(
                order.preset, options, duration=duration, seconds=seconds, name=arrival["name"]
            )
            steps = payload["plan"]["steps"]
    first = (steps[0].get("source") or {}) if steps else {}
    problems = envelope_problems(payload, None, None, 0, bounds=False)
    summary = dict(
        preset=order.preset,
        preset_name=preset_name(preset),
        label=str(first.get("label") or "")[:256],
        source_kind=first.get("kind"),
        window=window.mode,
        start_seconds=first.get("start_seconds", 0),
        seconds=first.get("seconds"),
        passes=passes,
        outside=problems,
    )
    body = (
        dict(options=payload["options"]) if payload["kind"] == "run" else dict(plan=payload["plan"])
    )
    return payload["kind"], body, summary, problems


def build_router(get_control, get_programs, get_transport, workspace=None):
    """The queue's owner routes. Ordering is never work: an order is held, and the transport
    starts it from its own tick when Khipu is free. `workspace` is the one this Khipu has
    open, when it runs with workspaces: a held arrival says whose queue holds it."""
    import asyncio

    from .arrivals import ArrivalError, store
    from .compatibility import environment_value
    from .control import RunOptions
    from .operation_policy import agent_of, ingress
    from .programs import Plan

    router = APIRouter(prefix="/api/owner/queue")

    def queue():
        return get_transport().queue

    def listing():
        transport = get_transport()
        waiting, done, expired = transport.queue.items()
        release_arrivals(expired)
        runs, plans = presets()
        return dict(
            contract=CONTRACT,
            limit=LIMIT,
            transport=transport.mode,
            items=[public(item) for item in waiting],
            settled=[public(item) for item in done],
            # What an order may name: the existing presets, by id and name only.
            presets=[
                dict(id=p.get("id"), name=preset_name(p), kind=kind)
                for kind, group in (("run", runs), ("program", plans))
                for p in group
                if isinstance(p.get("id"), str)
            ],
        )

    def presets():
        control, programs = get_control(), get_programs()
        with control.db() as db:
            runs = [json.loads(r[0]) for r in db.execute("SELECT payload FROM presets")]
        with programs.db() as db:
            plans = [json.loads(r[0]) for r in db.execute("SELECT payload FROM chain_presets")]
        return runs, plans

    def exists(service, identifier):
        try:
            service.get(identifier)
        except HTTPException as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    def place(order: Order, entered: str, agent: str | None = None):
        arrival = None
        if order.prepared is not None and agent is None:
            raise HTTPException(422, "Only an agent's order carries a prepared listening")
        try:
            if order.prepared is not None and not order.arrival_id:
                # The arrival a prepared listening names is held like a page's.
                prepared = order.prepared
                named = (
                    arrivals_named(prepared.get("kind"), prepared)
                    if prepared.get("kind") in {"run", "program"}
                    and isinstance(
                        prepared.get("options" if prepared.get("kind") == "run" else "plan"), dict
                    )
                    else set()
                )
                if len(named) == 1:
                    order = order.model_copy(update={"arrival_id": next(iter(named))})
            if order.arrival_id:
                arrival = store().listenable("arrival:" + order.arrival_id)
            kind, body, summary, problems = prepare_order(order, *presets(), arrival)
            # The exact contract the dispatch will validate again; nothing loose is held.
            if kind == "run":
                validated = RunOptions.model_validate(body["options"])
                if agent is not None:
                    from .agent_access import check_run_options

                    if refusal := check_run_options(validated):
                        raise HTTPException(403, refusal)
            else:
                validated_plan = Plan.model_validate(body["plan"])
                if agent is not None:
                    from .agent_access import check_run_options

                    for step in validated_plan.steps:
                        if refusal := check_run_options(step):
                            raise HTTPException(403, refusal)
        except ArrivalError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except PreparationError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first["loc"])
            raise HTTPException(
                422, f"This preset cannot be queued: {where}: {first['msg']}"[:300]
            ) from exc
        if order.dry_run:
            return dict(status="prepared_not_queued", kind=kind, **summary), False
        if problems and not order.confirm_outside:
            raise HTTPException(
                409,
                "Outside the local envelope: "
                + "; ".join(problems)
                + ". Confirm this order to queue it.",
            )
        try:
            # A request id is the execution's own id: one that already names a run or a
            # program cannot be queued, unless it is this same order sent again.
            known = None
            if order.request_id:
                with queue().db() as db:
                    known = db.execute(
                        "SELECT 1 FROM items WHERE request_id=?", (order.request_id,)
                    ).fetchone()
                if not known and exists(
                    get_control() if kind == "run" else get_programs(), order.request_id
                ):
                    raise QueueError(409, "This request id already names an execution")
            # The arrival is held for this item before the item exists, so the transport can
            # never dispatch and release it first and leave the arrival held by nothing. The
            # hold names this workspace and ends when the item would expire.
            identifier, created = new_identifier(), False
            expires = queue().clock() + EXPIRES_SECONDS
            if order.arrival_id:
                try:
                    store().queue(
                        order.arrival_id,
                        identifier,
                        workspace_id=getattr(workspace, "id", None)
                        or environment_value("KHIPU_WORKSPACE_ID"),
                        workspace_name=getattr(workspace, "name", None),
                        until=expires,
                    )
                except ArrivalError as exc:
                    raise HTTPException(exc.status, exc.detail) from exc
            try:
                item, created, expired = queue().enqueue(
                    identifier=identifier,
                    request_id=order.request_id,
                    kind=kind,
                    body=body,
                    preset=order.preset,
                    origin=dict(
                        ingress=entered,
                        **({"device_label": order.device_label} if order.device_label else {}),
                        **({"arrival_id": order.arrival_id} if order.arrival_id else {}),
                        **({"agent": agent} if agent else {}),
                    ),
                    arrival_id=order.arrival_id,
                    summary=summary,
                    expires=expires,
                    # An agent's order is model-proposed and admitted, never the operator's own.
                    initiator_class="model_proposed_admitted" if agent else None,
                )
            finally:
                if order.arrival_id and not created:
                    # Refused, or the same order sent again: its first item holds the arrival.
                    release_arrivals([dict(arrival_id=order.arrival_id, id=identifier)])
            release_arrivals(expired)
        except QueueError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return public(item), created

    @router.get("")
    def state(request_id: str | None = None):
        value = listing()
        if request_id is not None:
            # What became of one order, however long ago: a sender that lost the answer asks
            # here before it orders again.
            if not REQUEST_ID.fullmatch(request_id):
                raise HTTPException(422, "Invalid request id")
            item = queue().by_request(request_id)
            value["requested"] = public(item) if item else None
        return value

    @router.post("")
    async def order(request: Request, response: Response):
        # Only an agent's order carries a whole preparation, so only it gets the room for one.
        bound = PREPARED_ORDER_BYTES if agent_of(request) else ORDER_BYTES
        raw = bytearray()
        try:
            async with asyncio.timeout(15):
                async for chunk in request.stream():
                    raw.extend(chunk)
                    if len(raw) > bound:
                        raise HTTPException(413, "The order is too large")
        except TimeoutError as exc:
            raise HTTPException(408, "The order timed out") from exc
        try:
            parsed = Order.model_validate_json(bytes(raw))
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first["loc"]) or "order"
            raise HTTPException(422, f"{where}: {first['msg']}"[:300]) from exc
        value, created = await asyncio.to_thread(place, parsed, ingress(request), agent_of(request))
        if created:
            response.status_code = 201
        return value

    @router.post("/{identifier}/{action}")
    def decide(identifier: str, action: str, request: Request):
        if action not in {"cancel", "first"}:
            raise HTTPException(404, "route not available")
        agent = agent_of(request)
        if action == "first" and agent:
            raise HTTPException(403, "Putting an item first is the owner's")
        try:
            if action == "cancel" and agent:
                existing = queue().get(identifier)
                if (existing.get("origin") or {}).get("agent") != agent:
                    raise HTTPException(403, "An agent cancels only what it ordered")
            item = getattr(queue(), action)(identifier)
        except QueueError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        if action == "cancel":
            release_arrivals([item])
        return public(item)

    # The line reuses the queue's own placement and listing.
    router.place = place
    router.listing = listing
    router.queue = queue
    return router
