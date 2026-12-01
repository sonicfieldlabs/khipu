"""Private operational receipts and explicit admission budgets for owner work."""

import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def now():
    return datetime.now(UTC).isoformat()


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    time_seconds: int = Field(default=600, ge=10, le=14400)
    max_operations: int = Field(default=12, ge=1, le=200)
    scope: Literal["source", "library", "discovery"] = "library"
    stop_when_stagnant: bool = True
    patience: int = Field(default=2, ge=1, le=8)
    max_output_tokens: int = Field(default=2200, ge=256, le=4096)
    #: What the time window means. "admission": no new work starts after it, and work
    #: already admitted finishes (the historical behaviour). "cancel": it is also a
    #: deadline sent to the owners; Oída stops an admitted listening that cannot finish
    #: before it and discards the partial result.
    deadline: Literal["admission", "cancel"] = "admission"


class BudgetEnded(InterruptedError):
    pass


POLICIES = {
    "admission": "An admitted owner action settles before pause or expiry takes effect.",
    "cancel": (
        "The time window is also a deadline: an admitted listening that cannot finish "
        "before it is stopped by Oída and its partial result discarded."
    ),
}

#: The deadline, in epoch seconds, of the owner work being admitted in this thread, or None.
owner_deadline: ContextVar[float | None] = ContextVar("khipu_owner_deadline", default=None)


@contextmanager
def deadline_scope(value: float | None):
    token = owner_deadline.set(value)
    try:
        yield
    finally:
        owner_deadline.reset(token)


class Budget:
    """Counts admitted pipelines/decisions/jobs; never pretends to meter GPU FLOPs."""

    def __init__(self, limits=None, report=None):
        self.limits = Limits.model_validate(limits or {})
        self.started = time.monotonic()
        self.used = 0
        self.entries = []
        self.lock = threading.RLock()
        self.report = report

    def check(self):
        if time.monotonic() - self.started >= self.limits.time_seconds:
            raise BudgetEnded("Time window reached; no further work admitted")

    def deadline_at(self) -> float | None:
        """The window's end in epoch seconds, when the window is also a deadline."""
        if self.limits.deadline != "cancel":
            return None
        remaining = self.limits.time_seconds - (time.monotonic() - self.started)
        return time.time() + max(0.0, remaining)

    def admit(self, operation):
        with self.lock:
            self.check()
            if self.used >= self.limits.max_operations:
                raise BudgetEnded("Compute operation budget reached; no further work admitted")
            self.used += 1
            self.entries.append(dict(operation=operation, at=now()))
            if self.report:
                self.report(self.snapshot())

    def snapshot(self):
        return dict(
            limits=self.limits.model_dump(),
            operations_used=self.used,
            elapsed_seconds=round(time.monotonic() - self.started, 2),
            operations=self.entries[:],
            unit="admitted owner operations",
            deadline=self.limits.deadline,
            policy=POLICIES[self.limits.deadline],
        )


def db(*, readonly=False):
    from .state_paths import station_path

    root = station_path("monitoring")
    if root is None:
        return None
    path = root / "operations.sqlite3"
    if readonly:
        if not path.is_file():
            return None
        return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, created TEXT, payload TEXT)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_operations_created ON operations(created DESC)")
    return conn


def save(value):
    conn = db()
    if conn is None:
        return
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO operations VALUES (?,?,?)",
                (value["id"], value["created_at"], json.dumps(value)),
            )
    finally:
        conn.close()


def safe_error(exc):
    message = str(getattr(exc, "detail", str(exc)))[:800]
    return re.sub(
        r"(?i)(bearer\s+|(?:api[_-]?key|token|password|secret)[=:]\s*)[^\s,;]+",
        r"\1[redacted]",
        message,
    )


@contextmanager
def observe(kind, *, owner=None, model=None, reference=None):
    started = time.monotonic()
    value = dict(
        id=uuid4().hex,
        created_at=now(),
        kind=kind,
        owner=owner,
        model=model,
        reference=reference,
        status="running",
        latency_ms=None,
        cost_usd=None,
        cost_status="not reported",
        error=None,
    )
    # Telemetry availability must not determine whether a listening is retained.
    try:
        save(value)
    except (OSError, sqlite3.Error):
        pass
    try:
        yield value
        value["status"] = "failed" if value.get("error") else "complete"
    except Exception as exc:
        value.update(status="failed", error=safe_error(exc))
        raise
    finally:
        value.update(latency_ms=round((time.monotonic() - started) * 1000), completed_at=now())
        try:
            save(value)
        except (OSError, sqlite3.Error):
            pass


def recent(limit=120):
    conn = db(readonly=True)
    if conn is None:
        return []
    try:
        return [
            json.loads(r[0])
            for r in conn.execute(
                "SELECT payload FROM operations ORDER BY created DESC LIMIT ?", (limit,)
            )
        ]
    finally:
        conn.close()
