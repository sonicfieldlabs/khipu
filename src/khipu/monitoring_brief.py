"""A brief of what Khipu is doing now (`khipu/monitoring-brief/v1`).

A few kilobytes for a small screen or an agent: the transport's mode, what runs and at which
stage, the program and its step, the queue, the arrivals not yet listened to and the last
results. Only states, stages, labels, ids and counts. No listening or reasoning text is here:
that is read from the run and the record, which keep their own disclosure boundary.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter

from .listening_queue import release_arrivals

CONTRACT = "khipu/monitoring-brief/v1"

_RUN_FIELDS = (
    "id",
    "status",
    "stage",
    "waiting_for",
    "created_at",
    "updated_at",
    "execution_owner",
    "initiator_class",
)


def _text(value, limit=200):
    return value[:limit] if isinstance(value, str) else None


def runs(control, limit=8):
    """The latest runs as states and labels, read without loading their results."""
    columns = ",".join(f"json_extract(payload,'$.{name}')" for name in _RUN_FIELDS)
    with control.db() as db:
        rows = db.execute(
            f"SELECT {columns},json_extract(payload,'$.options.source.label'),"
            "json_extract(payload,'$.options.source.kind'),"
            "json_extract(payload,'$.request_origin.ingress'),"
            "json_extract(payload,'$.request_origin.queue_item'),"
            "json_extract(payload,'$.error') IS NOT NULL "
            "FROM runs ORDER BY updated DESC LIMIT ?",
            (limit,),
        ).fetchall()
    out = []
    for row in rows:
        value = dict(zip(_RUN_FIELDS, row[: len(_RUN_FIELDS)], strict=True))
        label, kind, entered, item, failed = row[len(_RUN_FIELDS) :]
        out.append(
            dict(
                kind="run",
                id=value["id"],
                status=value["status"],
                stage=_text(value["stage"], 40),
                waiting_for=_text(value["waiting_for"], 80),
                started_at=value["created_at"],
                updated_at=value["updated_at"],
                label=_text(label, 256),
                source_kind=_text(kind, 20),
                program_id=_text(value["execution_owner"], 100),
                initiator_class=_text(value["initiator_class"], 60),
                ingress=_text(entered, 20),
                queue_item=_text(item, 40),
                has_error=bool(failed),
            )
        )
    return out


def programs(service, limit=4):
    with service.db() as db:
        rows = db.execute(
            "SELECT json_extract(payload,'$.id'),json_extract(payload,'$.status'),"
            "json_extract(payload,'$.plan.kind'),json_extract(payload,'$.plan.name'),"
            "json_extract(payload,'$.cycle'),json_extract(payload,'$.step'),"
            "json_array_length(payload,'$.plan.steps'),json_extract(payload,'$.plan.cycles'),"
            "json_extract(payload,'$.created_at'),json_extract(payload,'$.updated_at'),"
            "json_extract(payload,'$.waiting_for') "
            "FROM programs ORDER BY updated DESC LIMIT ?",
            (limit,),
        ).fetchall()
    names = ("id", "status", "kind", "name", "cycle", "step", "steps", "cycles")
    return [
        dict(
            zip(names, row[:8], strict=True),
            started_at=row[8],
            updated_at=row[9],
            waiting_for=_text(row[10], 80),
        )
        for row in rows
    ]


def arrivals_summary():
    """Counts by state, and nothing else of the arrivals."""
    from .arrivals import ArrivalError, store

    try:
        counts = store().counts()
    except (ArrivalError, OSError, sqlite3.Error):
        return dict(available=False)
    return dict(
        available=True,
        unheard=counts.get("received", 0) + counts.get("failed", 0) + counts.get("queued", 0),
        by_state=counts,
    )


def brief(control, program_service, transport) -> dict:
    # Reading the queue is what may notice that an order expired: it is read first, so the
    # counts below already say so, and its arrival is let go here as everywhere else.
    waiting, _done, expired = transport.queue.items(settled=0)
    release_arrivals(expired)
    state = transport.state()
    latest = runs(control)
    plans = programs(program_service)
    live = {"running", "stopping", "pausing", "paused"}
    return dict(
        contract=CONTRACT,
        at=control_now(),
        transport=dict(
            mode=state["mode"],
            admission=state["admission"],
            active=state["active"],
            needs_review=state["mode"] == "needs_review"
            or any(a.get("status") == "needs_review" for a in state["actions"])
            or any(r.get("status") == "needs_review" for r in state["unresolved_occurrences"]),
            scheduler=state["scheduler"],
            scheduler_error=bool(state["scheduler_error"]),
        ),
        running=[r for r in latest if r["status"] in live],
        program=next((p for p in plans if p["status"] in live), None),
        # The latest programs, so a reader can gather the runs each one made (a sound heard whole
        # is a chain of many) instead of reading them as unrelated runs.
        programs=plans,
        queue=dict(
            **state["queue"],
            next=[
                dict(
                    id=item["id"],
                    status=item["status"],
                    kind=item["kind"],
                    label=_text((item.get("summary") or {}).get("label"), 256),
                    preset=_text(item.get("preset"), 80),
                    passes=(item.get("summary") or {}).get("passes"),
                    queued_at=item.get("queued_at"),
                )
                for item in waiting[:5]
            ],
        ),
        arrivals=arrivals_summary(),
        recent=[r for r in latest if r["status"] not in live][:5],
    )


def control_now() -> str:
    from .control import now

    return now()


def build_router(get_control, get_programs, get_transport):
    router = APIRouter(prefix="/api/owner/monitoring")

    @router.get("/brief")
    def read():
        return brief(get_control(), get_programs(), get_transport())

    return router
