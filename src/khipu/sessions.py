"""Sessions: every long listening, over stations, pools and inputs.

``khipu/session-order/v1`` is what a person, a form or an agent asks for; ``khipu/session/v1`` is
the session it becomes; ``khipu/session-brief/v1`` is what a follower reads; and
``khipu/session-ceilings/v1`` holds the owner's ceilings. A session is made of runs: every
window it hears is one run of Control, named by the session in its ``request_origin``, so each
listening is in History, Monitor and the Station like any other. A run's own bounds apply to the
run; the session's bounds (its timing, its ceiling, the disk floor) apply to the session.

A session can run with a fixed rotation or with recursive deciders, and waits its turn on the
shared line so Khipu hears one thing at a time and gives way at window boundaries.

A stop takes effect at the next boundary. A restart leaves a session that was listening
``interrupted``: it is never resumed by itself, and its owner continues or closes it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import random
import shutil
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import session_ledger
from .harness_listening import Effort
from .model_contracts import HarnessTarget

ORDER = "khipu/session-order/v1"
SESSION = "khipu/session/v1"
BRIEF = "khipu/session-brief/v1"
PREVIEW = "khipu/session-preview/v1"
CEILINGS = "khipu/session-ceilings/v1"
PRESET = "khipu/session-preset/v1"
REPORT = "khipu/session-report/v1"
SESSION_ID = r"^ses_[a-f0-9]{24}$"
ENDS = (
    "heard_all", "sounds_heard", "time_passed", "ceiling", "stopped", "sources_failed",
    "disk", "memory", "closed", "failed",
)  # fmt: skip
FAILURES_IN_A_ROW = 3
MARK_SECONDS = 900
MAX_MOVES = 500
MAX_FILES = 10000
WINDOW_SECONDS = 60.0
INPUT_SECONDS = 20.0


def now_iso(moment: float | None = None) -> str:
    value = datetime.fromtimestamp(time.time() if moment is None else moment, UTC)
    return value.isoformat().replace("+00:00", "Z")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# ── the order ────────────────────────────────────────────────────────────────────────


class RadioSources(_Strict):
    stations: list[str] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.stations)) != len(self.stations):
            raise ValueError("A station is named twice")
        return self


class PoolSource(_Strict):
    pool: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,46}[a-z0-9]$")
    folders: list[str] | None = Field(default=None, max_length=32)


class InputSource(_Strict):
    input: str = Field(min_length=1, max_length=200)
    kind: Literal["microphone", "system_output"] = "microphone"


class Sources(_Strict):
    radio: RadioSources | None = None
    pools: list[PoolSource] = Field(default_factory=list, max_length=16)
    inputs: list[InputSource] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def some(self):
        if self.radio is None and not self.pools and not self.inputs:
            raise ValueError("Name at least one source: stations, a pool or an input")
        return self


class SelectionRule(_Strict):
    mode: Literal["all", "count", "endless"] = "all"
    count: int | None = Field(default=None, ge=1, le=1000)
    order: Literal["listed", "seeded", "decider"] = "listed"
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    when_done: Literal["end", "again"] = "end"

    @model_validator(mode="after")
    def coherent(self):
        if (self.mode == "count") != (self.count is not None):
            raise ValueError("selection.count goes with mode count, and only with it")
        if self.order == "seeded" and self.seed is None:
            raise ValueError("A seeded order needs its seed")
        return self


class FileHearing(_Strict):
    mode: Literal["whole", "first", "windows"] = "whole"
    count: int | None = Field(default=None, ge=1, le=1440)

    @model_validator(mode="after")
    def coherent(self):
        if (self.mode == "windows") != (self.count is not None):
            raise ValueError("hearing.file.count goes with mode windows, and only with it")
        return self


class StationHearing(_Strict):
    stay_seconds: int = Field(default=300, ge=10, le=86400)


class InputHearing(_Strict):
    seconds: float = Field(default=INPUT_SECONDS, gt=0, le=INPUT_SECONDS)


class Hearing(_Strict):
    file: FileHearing = Field(default_factory=FileHearing)
    station: StationHearing = Field(default_factory=StationHearing)
    input: InputHearing = Field(default_factory=InputHearing)


class Pulse(_Strict):
    listen_seconds: float = Field(gt=0, le=WINDOW_SECONDS)
    every_seconds: int = Field(ge=10, le=86400)

    @model_validator(mode="after")
    def room(self):
        if self.every_seconds < self.listen_seconds:
            raise ValueError("A pulse cannot come more often than it listens")
        return self


class Timing(_Strict):
    form: Literal["open", "bounded", "pulsed"]
    hours: float | None = Field(default=None, gt=0, le=72)
    sounds: int | None = Field(default=None, ge=1, le=100000)
    pulse: Pulse | None = None

    @model_validator(mode="after")
    def coherent(self):
        if self.form == "open" and (self.hours or self.sounds or self.pulse):
            raise ValueError("An open session runs until it is stopped or reaches its ceiling")
        if self.form == "bounded" and not (self.hours or self.sounds):
            raise ValueError("A bounded session needs hours, sounds or both")
        if self.form == "bounded" and self.pulse:
            raise ValueError("A pulse belongs to a pulsed session")
        if self.form == "pulsed" and not self.pulse:
            raise ValueError("A pulsed session needs its pulse")
        return self


class Rotation(_Strict):
    order: Literal["listed", "seeded"] = "listed"
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)


class OtherSession(_Strict):
    session: str = Field(pattern=SESSION_ID)


class TurnLimits(_Strict):
    deadline_seconds: int = Field(default=120, ge=5, le=900)
    max_output_tokens: int = Field(default=1024, ge=64, le=8192)


class Recursion(_Strict):
    enabled: bool = False
    context: Literal["session", "workspace"] | OtherSession = "session"
    decider: str = Field(default="akouo", max_length=120)
    model_id: str | None = Field(
        default=None, min_length=1, max_length=255, exclude_if=lambda v: v is None
    )
    decision_harness: HarnessTarget | None = Field(default=None, exclude_if=lambda v: v is None)
    decision_limits: TurnLimits | None = Field(default=None, exclude_if=lambda v: v is None)
    decision_effort: Effort | None = Field(default=None, exclude_if=lambda v: v is None)
    allow_external_text: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    allow_external_memory: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    allow_external_speech: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    rules: dict | None = None
    lease_seconds: int | None = Field(default=None, ge=30, le=900)

    @model_validator(mode="after")
    def known(self):
        from .recursion import provider_of, rules_of

        provider = provider_of(self.decider)
        if pin := self.decision_harness:
            if (
                not self.enabled
                or pin.role != "decision"
                or pin.harness_id == "oida"
                or not self.decision_effort
                or (provider, self.model_id) != (pin.provider_id, pin.model_id)
            ):
                raise ValueError("Recursive decision target, effort and external model must match")
        elif self.decision_effort or self.decision_limits:
            raise ValueError("Direct decision settings need their harness")
        if self.enabled and provider not in {"akouo", "rules", "local_ecology", "local_structured"}:
            if not (
                self.model_id
                and self.model_id.strip()
                and self.allow_external_text
                and self.allow_external_memory
                and self.allow_external_speech
            ):
                raise ValueError(
                    "An external decider requires a model and explicit text, memory and speech permissions"
                )
        rules_of(dict(rules=self.rules))
        return self


class Listening(_Strict):
    preset: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")


class SessionOrder(_Strict):
    contract: Literal["khipu/session-order/v1"] = ORDER
    title: str = Field(min_length=1, max_length=120)
    workspace: str | None = Field(default=None, max_length=80)
    sources: Sources
    selection: SelectionRule = Field(default_factory=SelectionRule)
    hearing: Hearing = Field(default_factory=Hearing)
    timing: Timing
    rotation: Rotation = Field(default_factory=Rotation)
    recursion: Recursion = Field(default_factory=Recursion)
    listening: Listening
    relay: Literal["settings", "private"] = "settings"
    background: bool = False

    @model_validator(mode="after")
    def coherent(self):
        if self.background and self.timing.form != "open":
            raise ValueError("Only an open session can be the line's background")
        if self.selection.order == "decider" and not self.recursion.enabled:
            raise ValueError("A decider chooses files only with recursion on")
        if self.rotation.order == "seeded" and self.rotation.seed is None:
            raise ValueError("A seeded rotation needs its seed")
        return self


def digest(order: SessionOrder) -> str:
    """The digest of the validated order with every default written out."""
    raw = json.dumps(order.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


# ── the owner's ceilings ─────────────────────────────────────────────────────────────

CEILING_DEFAULTS = {
    "contract": CEILINGS,
    "revision": 0,
    "session_hours": 24,
    "disk_floor_gib": 10,
    "memory_give_up_minutes": 30,
}
_CEILING_BOUNDS = {
    "session_hours": (1, 72),
    "disk_floor_gib": (1, 4096),
    "memory_give_up_minutes": (1, 240),
}


class SessionError(Exception):
    def __init__(self, status: int, detail):
        super().__init__(str(detail))
        self.status, self.detail = status, detail


# ── the computer ─────────────────────────────────────────────────────────────────────


def free_bytes(path: Path) -> int:
    probe = Path(path)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def memory_pressure() -> str:
    """`normal`, `warn`, `critical` or `unknown`, as macOS reports it."""
    if sys.platform != "darwin":
        return "unknown"
    try:
        level = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return {"1": "normal", "2": "warn", "4": "critical"}.get(level, "unknown")


# ── the service ──────────────────────────────────────────────────────────────────────


class SessionService:
    """Sessions of one workspace, kept beside Control's own store."""

    def __init__(
        self, control, *, clock=time.time, wait=None, pressure=memory_pressure, free=free_bytes
    ):
        self.control = control
        self.root = Path(control.root)
        self.clock, self.pressure, self.free = clock, pressure, free
        self.wait = wait  # tests replace the pause between pulses
        self.decision_sleep = time.sleep  # tests replace the pause between reads of a decision
        self.lock = threading.RLock()
        self.live: dict[str, dict] = {}
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, updated TEXT, payload TEXT)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS session_presets (id TEXT PRIMARY KEY, payload TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, session TEXT, payload TEXT)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_reports_session ON reports(session)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS decisions "
                "(id TEXT PRIMARY KEY, session TEXT, step INTEGER, payload TEXT, context TEXT)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_decisions_session ON decisions(session, step)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS session_files "
                "(session TEXT, position INTEGER, payload TEXT, PRIMARY KEY (session, position))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS session_records "
                "(session TEXT NOT NULL, seq INTEGER NOT NULL, record TEXT, source TEXT NOT NULL, "
                "status TEXT NOT NULL, PRIMARY KEY (session, seq))"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_session_records_source "
                "ON session_records(session, source)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_session_records_record "
                "ON session_records(session, record)"
            )
            session_ledger.install(db)
            for identifier, raw in db.execute(
                "SELECT id, payload FROM sessions "
                "WHERE json_extract(payload, '$.state') IN ('listening', 'yielded', 'resting', 'waiting')"
            ).fetchall():
                value = json.loads(raw)
                if value["state"] in {"listening", "yielded", "resting", "waiting"}:
                    value.update(
                        state="interrupted",
                        interrupted_at=now_iso(self.clock()),
                        note="Khipu restarted while this session was running; continue or close it",
                    )
                    self._mark(value, "interrupted")
                    db.execute(
                        "UPDATE sessions SET payload=?, updated=? WHERE id=?",
                        (json.dumps(value), value["interrupted_at"], identifier),
                    )

    @contextmanager
    def db(self, *, immediate: bool = True):
        from .sqlite_util import readonly, transaction

        opening = transaction if immediate else readonly
        with opening(self.root / "sessions.sqlite3", timeout=15) as db:
            yield db

    # -- the transport participant ------------------------------------------------------

    def workers(self):
        with self.lock:
            return [v["thread"] for v in self.live.values() if v["thread"].is_alive()]

    def transport_command(self, action):
        if action == "stop":
            with self.lock:
                for live in self.live.values():
                    live["stop"].set()
                    live["wake"].set()
                    live["reason"] = "stopped"

    # -- the line -------------------------------------------------------------------------

    def running(self):
        """The session that is listening now, as the line needs it, or None."""
        with self.lock:
            for identifier, live in self.live.items():
                if live["thread"].is_alive():
                    return dict(
                        id=identifier,
                        background=bool(live.get("background")),
                        yielding=live["yield"].is_set(),
                        resting=bool(live.get("resting")),
                        run=live.get("run"),
                    )
        return None

    def yielded(self):
        """Sessions that gave way at a boundary and wait to resume, oldest first."""
        with self.db(immediate=False) as db:
            rows = db.execute(
                "SELECT payload FROM sessions WHERE json_extract(payload, '$.state') = 'yielded'"
            ).fetchall()
        found = [json.loads(r[0]) for r in rows]
        found = [v for v in found if v["state"] == "yielded"]
        found.sort(key=lambda v: v.get("yielded_epoch") or 0)
        return [
            dict(id=v["id"], background=bool(v["order"].get("background")), title=v["title"])
            for v in found
        ]

    def request_yield(self, identifier, reason):
        """Ask the running session to give way at its next boundary."""
        with self.lock:
            live = self.live.get(identifier)
            if live is None or live["yield"].is_set():
                return False
            live["yield_reason"] = reason
            live["yield"].set()
            live["wake"].set()
            return True

    def skip(self, *, expected_session=None, expected_run=None):
        """End the current window now and go on to the next sound. The owner's."""
        with self.lock:
            running = next(((i, v) for i, v in self.live.items() if v["thread"].is_alive()), None)
            if running is None:
                return None
            identifier, live = running
            run = live.get("run")
            if expected_session is not None and (
                identifier != expected_session or not run or run != expected_run
            ):
                return None
            if not run:  # Internal untargeted wake. HTTP skips always name a window.
                live["wake"].set()
                return dict(session=identifier, run=None)
            event = self.control.events.get(run)
            if not event:
                return None
            live["skip"] = True
            event.set()
        return dict(session=identifier, run=run)

    # -- complete per-session move index (unbounded past MAX_MOVES=500) -------------------

    def _record_move(self, session_id: str, move: dict) -> None:
        with self.db() as db:
            session_ledger.append(db, session_id, move)

    def _heard_sources(self, value: dict, *, db=None) -> set[str]:
        heard = {m["source"] for m in value.get("moves") or [] if m.get("status") == "complete"}
        sid = value.get("id")
        if sid:
            if db is not None:
                rows = db.execute(
                    "SELECT DISTINCT source FROM session_records WHERE session=? AND status='complete'",
                    (sid,),
                ).fetchall()
            else:
                with self.db(immediate=False) as conn:
                    rows = conn.execute(
                        "SELECT DISTINCT source FROM session_records WHERE session=? AND status='complete'",
                        (sid,),
                    ).fetchall()
            heard.update(r[0] for r in rows if r[0])
        return heard

    def _record_to_source(self, value: dict) -> dict[str, str]:
        mapping: dict[str, str] = {}
        sid = value.get("id")
        if sid:
            with self.db(immediate=False) as db:
                rows = db.execute(
                    "SELECT record, source FROM session_records WHERE session=? AND record IS NOT NULL",
                    (sid,),
                ).fetchall()
            for rec, src in rows:
                if rec:
                    mapping[rec] = src
        for m in value.get("moves") or []:
            if m.get("record"):
                mapping[m["record"]] = m.get("source")
        return mapping

    def _all_records(self, value: dict) -> set[str]:
        records = {m.get("record") for m in value.get("moves") or [] if m.get("record")}
        sid = value.get("id")
        if sid:
            with self.db(immediate=False) as db:
                rows = db.execute(
                    "SELECT record FROM session_records WHERE session=? AND record IS NOT NULL",
                    (sid,),
                ).fetchall()
            records.update(r[0] for r in rows if r[0])
        return records

    def _recent_records(
        self, value: dict, *, exclude: str | None = None, limit: int = 8, skip_radio=False
    ) -> list[str]:
        sid = value.get("id")
        if sid:
            with self.db(immediate=False) as db:
                rows = db.execute(
                    "SELECT record, source FROM session_records "
                    "WHERE session=? AND record IS NOT NULL ORDER BY seq DESC LIMIT ?",
                    (sid, limit + (1 if exclude else 0)),
                ).fetchall()
            if rows:
                found = [
                    rid
                    for rid, source in reversed(rows)
                    if rid and rid != exclude and not (skip_radio and source.startswith("radio:"))
                ]
                return found[-limit:]
        mine = [
            m["record"]
            for m in (value.get("moves") or [])
            if m.get("record")
            and m["record"] != exclude
            and not (skip_radio and (m.get("source") or "").startswith("radio:"))
        ]
        return mine[-limit:]

    def _by_source_counts(self, value: dict, db=None) -> dict[str, int]:
        sid = value.get("id")
        if sid:
            if db is None:
                with self.db(immediate=False) as conn:
                    return self._by_source_counts(value, conn)
            rows = db.execute(
                "SELECT source,windows FROM session_counts WHERE session=? AND windows>0", (sid,)
            ).fetchall()
            if rows:
                return {src: int(cnt) for src, cnt in rows if src}
        by_source: dict[str, int] = {}
        for move in value.get("moves") or []:
            if move.get("status") == "complete":
                by_source[move["source"]] = by_source.get(move["source"], 0) + 1
        return by_source

    # -- storage --------------------------------------------------------------------------

    def save(self, value, *, move=None, files=None, decision=None):
        value["updated_at"] = now_iso(self.clock())
        sid = value["id"]
        payload = json.dumps(value, separators=(",", ":"))
        with self.lock, self.db() as db:
            if files is not None:
                db.execute("DELETE FROM session_files WHERE session=?", (sid,))
                db.executemany(
                    "INSERT INTO session_files VALUES (?,?,?)",
                    ((sid, i, json.dumps(f)) for i, f in enumerate(files)),
                )
            if move is not None:
                session_ledger.append(db, sid, move)
                if move.get("decision") and move["status"] == "complete":
                    self._outcome(
                        move["decision"],
                        dict(record=move.get("record"), source=move["source"]),
                        db=db,
                    )
            if decision:
                self._store_decision(*decision, db=db)
            db.execute(
                "INSERT OR REPLACE INTO sessions VALUES (?,?,?)",
                (sid, value["updated_at"], payload),
            )

    def get(self, identifier):
        with self.db(immediate=False) as db:
            row = db.execute("SELECT payload FROM sessions WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise SessionError(404, "No session has that id")
        value = json.loads(row[0])
        return value

    def view(self, value):
        """A session as it leaves the store: the record, without its bulky parts."""
        out = {k: v for k, v in value.items() if k not in {"moves", "marks", "plan"}}
        out["moves"] = session_ledger.count(value)
        out["run_count"] = value.get("run_count", len(value.get("runs") or []))
        out["mark"] = len(value.get("marks") or [])
        return out

    def list(self, *, limit=50):
        with self.db(immediate=False) as db:
            rows = db.execute(
                "SELECT payload FROM sessions ORDER BY updated DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self.view(json.loads(r[0])) for r in rows]

    def _files(self, identifier):
        with self.db(immediate=False) as db:
            return [
                json.loads(raw)
                for (raw,) in db.execute(
                    "SELECT payload FROM session_files WHERE session=? ORDER BY position",
                    (identifier,),
                )
            ]

    # -- ceilings -------------------------------------------------------------------------

    def ceilings(self):
        try:
            stored = json.loads((self.root / "session-ceilings.json").read_text())
        except (OSError, ValueError):
            stored = {}
        value = dict(CEILING_DEFAULTS)
        if isinstance(stored, dict) and stored.get("contract") == CEILINGS:
            for key, (low, high) in _CEILING_BOUNDS.items():
                if type(stored.get(key)) is int and low <= stored[key] <= high:
                    value[key] = stored[key]
            if type(stored.get("revision")) is int:
                value["revision"] = stored["revision"]
        return value

    def set_ceilings(self, changes, expected_revision):
        if not isinstance(changes, dict) or set(changes) - set(_CEILING_BOUNDS):
            raise SessionError(422, "Ceilings take " + ", ".join(_CEILING_BOUNDS))
        with self.lock:
            current = self.ceilings()
            if type(expected_revision) is not int or expected_revision != current["revision"]:
                raise SessionError(409, "The ceilings changed since they were read; reload them")
            for key, value in changes.items():
                low, high = _CEILING_BOUNDS[key]
                if type(value) is not int or not low <= value <= high:
                    raise SessionError(422, f"{key}: a whole number from {low} to {high}")
            value = dict(current, **changes, revision=current["revision"] + 1)
            target = self.root / "session-ceilings.json"
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(value, sort_keys=True) + "\n")
            temporary.chmod(0o600)
            temporary.replace(target)
            return value

    # -- preparing ------------------------------------------------------------------------

    def _preset(self, identifier):
        with self.control.read_db() as db:
            row = db.execute("SELECT payload FROM presets WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise SessionError(
                422,
                "listening.preset: no run preset has that id (programs are not presets for a session)",
            )
        from .harnesses import require_run_harnesses
        from .run_contracts import RunOptions

        preset = json.loads(row[0])
        options = RunOptions.model_validate(preset["options"])
        try:
            require_run_harnesses(options, getattr(self.control.situated, "direct_text", None))
        except HTTPException as exc:
            raise SessionError(exc.status_code, exc.detail) from exc
        return preset, options.model_dump(mode="json")

    def _stations(self, order):
        if order.sources.radio is None:
            return [], []
        listing = self.control.circuit_stations()
        rows = {r["id"]: r for r in listing.get("stations") or []}
        heard, cannot = [], []
        for key in order.sources.radio.stations:
            row = rows.get(key)
            if row is None:
                cannot.append(
                    dict(source="radio:" + key, reason="Not a station of the source registry")
                )
            elif not row.get("analysis"):
                cannot.append(
                    dict(
                        source="radio:" + key,
                        reason=row.get("analysis_reason") or "Its terms refuse analysis",
                    )
                )
            elif row.get("capture") is False:
                cannot.append(dict(source="radio:" + key, reason=row.get("capture_reason")))
            else:
                heard.append(dict(key=key, label=row.get("name") or key))
        return heard, cannot

    def _pool_files(self, order):
        from . import pools

        files, cannot = [], []
        for item in order.sources.pools:
            try:
                pool = pools.get_pool(item.pool)
            except pools.PoolError as exc:
                cannot.append(dict(source="pool:" + item.pool, reason=exc.detail))
                continue
            if item.pool == pools.REMOTE:
                wanted = None
            else:
                known = {f["id"]: f for f in pool["folders"]}
                missing = [f for f in item.folders or [] if f not in known]
                if missing:
                    cannot.append(
                        dict(
                            source="pool:" + item.pool,
                            reason="Not a folder of this pool: " + missing[0],
                        )
                    )
                wanted = [
                    f for f in (item.folders or list(known)) if f in known and known[f]["enabled"]
                ]
                if not wanted:
                    cannot.append(
                        dict(source="pool:" + item.pool, reason="No enabled folder to hear")
                    )
                    continue
            cursor, found = 0, []
            folders = [None] if wanted is None else wanted
            for folder in folders:
                cursor = 0
                while cursor is not None and len(files) + len(found) < MAX_FILES:
                    page = pools.files(item.pool, folder=folder, limit=200, cursor=cursor)
                    for row in page["files"]:
                        if row.get("duration") and row.get("enabled", True) is not False:
                            found.append(
                                dict(ref=row["ref"], name=row.get("name") or row["ref"],
                                     duration=float(row["duration"]), pool=item.pool)
                            )  # fmt: skip
                    cursor = page["next_cursor"]
            if not found:
                cannot.append(
                    dict(
                        source="pool:" + item.pool,
                        reason="No file to hear (read its folders first?)",
                    )
                )
            files.extend(found)
        seen, unique = set(), []
        for row in files:
            if row["ref"] not in seen:
                seen.add(row["ref"])
                unique.append(row)
        return unique, cannot

    def _inputs(self, order):
        if not order.sources.inputs:
            return [], []
        try:
            devices = self.control.call("oida", "/inputs/devices").get("devices") or []
        except Exception:
            return [], [dict(source="inputs", reason="Oída did not list the computer's inputs")]
        heard, cannot = [], []
        for item in order.sources.inputs:
            if item.input == "default":
                device = next(
                    (d for d in devices if d.get("default")), devices[0] if devices else None
                )
            else:
                device = next((d for d in devices if d.get("id") == item.input), None)
            if device is None:
                cannot.append(
                    dict(source="input:" + item.input, reason="No such input on this computer")
                )
            else:
                heard.append(
                    dict(
                        key=device["id"], label=device.get("label") or device.get("name") or "Input"
                    )
                )
        return heard, cannot

    def _timing_basis(self, route_preset):
        """Seconds a listening with this route preset took here, from the last complete runs."""
        durations = []
        with self.control.read_db() as db:
            rows = db.execute(
                """SELECT created_at,updated FROM runs_cards
                WHERE route IS ? AND status='complete' ORDER BY updated DESC LIMIT 50""",
                (route_preset,),
            ).fetchall()
        for begin, end in rows:
            try:
                began = datetime.fromisoformat(begin.replace("Z", "+00:00"))
                ended = datetime.fromisoformat(end.replace("Z", "+00:00"))
            except (AttributeError, TypeError, ValueError):
                continue
            durations.append(max(0.1, (ended - began).total_seconds()))
            if len(durations) >= 50:
                break
        if not durations:
            return None, "No complete listening with this preset in this workspace yet"
        durations.sort()
        middle = durations[len(durations) // 2]
        return (
            middle,
            f"Median of the last {len(durations)} complete listenings with this preset here",
        )

    def _bytes_per_listening(self):
        """Bytes this workspace has kept per listening so far, as a rough basis for disk.

        The workspace is the parent of its Khipu state (`KHIPU_STATION_ROOT`). The walk is
        bounded (100,000 files, three seconds); past it, or with no run yet, an assumption is
        used and said."""
        from .state_paths import station_root

        assumed = 4 * 1024 * 1024
        root = station_root()
        if root is None:
            return assumed, "The workspace is not known here: 4 MiB a listening is assumed"
        workspace = root.parent
        total, seen, deadline = 0, 0, time.monotonic() + 3.0
        for path in workspace.rglob("*"):
            seen += 1
            if seen > 100_000 or time.monotonic() > deadline:
                return (
                    assumed,
                    "The workspace is too large to measure quickly: 4 MiB a listening is assumed",
                )
            try:
                if path.is_file() and not path.is_symlink():
                    total += path.stat().st_size
            except OSError:
                continue
        with self.control.read_db() as db:
            count = db.execute("SELECT count(*) FROM runs").fetchone()[0]
        if not count:
            return assumed, "No listening here yet: 4 MiB a listening is assumed"
        return max(256 * 1024, total // count), f"This workspace's bytes over its {count} runs"

    def prepare(self, raw, *, agent=None, approved=False):
        """Validate an order and answer its preview. Starts nothing."""
        try:
            order = SessionOrder.model_validate(raw)
        except ValidationError as exc:
            error = exc.errors()[0]
            where = ".".join(str(p) for p in error["loc"])
            raise SessionError(422, f"{where}: {error['msg']}"[:300]) from exc
        from .recursion import provider_of

        if order.recursion.enabled and provider_of(order.recursion.decider) == "local_ecology":
            admitted = self.planner_admission()
            if not admitted:
                raise SessionError(
                    422,
                    "The local planner decides only after the owner admits it here, naming a "
                    "passing result of the decision exercises",
                )
        if pin := order.recursion.decision_harness:
            service = getattr(self.control.situated, "direct_text", None)
            if service is None:
                raise SessionError(409, "Direct decision harness is disabled")
            try:
                service.worker(pin, order.recursion.decision_effort, before_capture=True)
            except HTTPException as exc:
                raise SessionError(exc.status_code, exc.detail) from exc
        own_word = None
        if agent:
            own_word = self._agent_switches(order, approved)
        ceilings = self.ceilings()
        hours = order.timing.hours or ceilings["session_hours"]
        if hours > ceilings["session_hours"]:
            raise SessionError(
                422, f"Longer than the session ceiling of {ceilings['session_hours']} hours"
            )
        workspace = self._workspace()
        known = {w for w in (workspace.get("id"), workspace.get("slug")) if w}
        if order.workspace and known and order.workspace not in known:
            raise SessionError(
                409,
                f"This order is for the workspace {order.workspace}; {workspace.get('slug') or 'another'} is open",
            )
        preset, base = self._preset(order.listening.preset)
        stations, cannot = self._stations(order)
        if order.recursion.enabled and order.recursion.allow_external_text:
            from .source_registry import Refused, require

            if agent:
                raise SessionError(403, "An agent cannot grant external access")
            try:
                for station in stations:
                    require(station["key"], "external_processing")
            except Refused as exc:
                raise SessionError(403, "Radio terms do not permit external processing") from exc
        files, more = self._pool_files(order)
        inputs, other = self._inputs(order)
        cannot += more + other
        if not (stations or files or inputs):
            raise SessionError(
                422, dict(message="No source of this order can be heard", cannot=cannot)
            )
        window = min(WINDOW_SECONDS, float(base["source"]["seconds"]))
        if order.timing.pulse:
            window = order.timing.pulse.listen_seconds
        took, basis = self._timing_basis(base["source"].get("route_preset", "basic"))
        if took is None:
            # No measured basis here yet: a listening is assumed to take its window and half a
            # minute more, and the preview says it is an assumption.
            took = window + 30
            basis = f"Assumed ({window:g} s a window and 30 s more): no complete listening with this preset here yet"
        # A live window cannot be heard faster than it lasts; a file's, not faster than a few
        # seconds. A measured basis faster than that is not believed.
        floor_seconds = window if not files else 5.0
        if took < floor_seconds:
            took = floor_seconds
            basis += f" (held to at least {floor_seconds:g} s a listening)"
        per_hour = max(1, int(3600 // took))
        if order.timing.pulse:
            per_hour = min(per_hour, max(1, int(3600 // order.timing.pulse.every_seconds)))
        expected = int(math.ceil(per_hour * hours))
        if order.timing.sounds:
            if files and not stations and not inputs:
                per_sounds = sum(
                    _windows(f["duration"], window, order.hearing.file)
                    for f in files[: order.timing.sounds]
                )
            else:
                stay = order.hearing.station.stay_seconds if stations else window
                per_sounds = order.timing.sounds * max(1, math.ceil(stay / took))
            expected = min(expected, per_sounds)
        each, disk_basis = self._bytes_per_listening()
        disk = expected * each
        free = self.free(self.root)
        floor = ceilings["disk_floor_gib"] * 1024**3
        if free - disk < floor:
            raise SessionError(507, dict(
                message="This session would leave less free disk than the floor",
                disk_bytes=disk, free_bytes=free, floor_bytes=floor,
            ))  # fmt: skip
        if order.recursion.enabled:
            from . import recursion as rc

            provider = rc.provider_of(order.recursion.decider)
            decider_preview = dict(
                kind="router"
                if provider == "akouo"
                else "rules"
                if provider == "rules"
                else "reasoner",
                provider=provider,
            )
            if order.recursion.decision_harness:
                decider_preview.update(
                    harness=order.recursion.decision_harness.model_dump(),
                    effort=order.recursion.decision_effort,
                    fallback="stop",
                )
            will_not = [
                "Each window is one listening with its account; recursion decides the next move "
                "between windows, with generation off."
            ]
        else:
            decider_preview = dict(kind="fixed")
            will_not = [
                "Each window is one listening with its account: no reasoning, routing, circuit or "
                "generation, whatever the preset holds (fixed rotation)."
            ]
        if order.background:
            will_not.append(
                "A background session yields at a boundary whenever another item enters the line."
            )
        return dict(
            contract=PREVIEW,
            digest=digest(order),
            order=order.model_dump(mode="json"),
            workspace=dict(id=workspace.get("id"), slug=workspace.get("slug"), open=True),
            preset=dict(id=preset["id"], name=preset.get("name")),
            sources=dict(
                stations=[s["key"] for s in stations],
                files=len(files),
                file_seconds=round(sum(f["duration"] for f in files), 1),
                inputs=[i["key"] for i in inputs],
                cannot=cannot,
            ),
            window_seconds=window,
            expect=dict(
                listenings_per_hour=per_hour,
                listenings=expected,
                basis=basis,
                disk_bytes=disk,
                disk_basis=disk_basis,
                free_bytes=free,
                floor_bytes=floor,
            ),  # fmt: skip
            ceiling=dict(hours=own_word, applies="the hours an agent listens on its own word")
            if own_word is not None
            else dict(hours=ceilings["session_hours"], applies="session"),
            will_not=will_not,
            decider=decider_preview,
        ), (order, base, stations, files, inputs)

    def _workspace(self):
        try:
            from .compatibility import environment_value

            return dict(
                id=environment_value("KHIPU_WORKSPACE_ID") or None,
                slug=environment_value("KHIPU_WORKSPACE_SLUG") or None,
            )
        except Exception as exc:
            logging.getLogger(__name__).debug("sessions._workspace failed (%s)", type(exc).__name__)
            return {}

    # -- starting -------------------------------------------------------------------------

    def start(
        self, raw, expected_digest, *, origin=None, agent=None, session_id=None, approved=False
    ):
        """Start a prepared order now, when Khipu is free. The digest must be the preview's."""
        if session_id:
            try:
                self.get(session_id)
            except SessionError:
                pass
            else:
                raise SessionError(409, "A session with this id was already started")
        preview, (order, base, stations, files, inputs) = self.prepare(
            raw, agent=agent, approved=approved
        )
        if (origin or {}).get("ingress", "loopback") != "loopback" and (
            order.recursion.allow_external_text or base["source"].get("external")
        ):
            raise SessionError(403, "Only the local operator can grant external access")
        if expected_digest != preview["digest"]:
            raise SessionError(409, "The order changed since it was prepared; prepare it again")
        identifier = session_id or "ses_" + uuid.uuid4().hex[:24]
        with self.lock, self.control.lock:
            if self.control.reserved_by or any(t.is_alive() for t in self.control.threads.values()):
                raise SessionError(409, "Khipu is busy; wait for the active work or stop it")
            self.control.reserved_by = identifier
        try:
            order_seed = order.rotation.seed if order.rotation.order == "seeded" else None
            slots = [dict(kind="radio", key=s["key"], label=s["label"]) for s in stations]
            if files:
                slots.append(dict(kind="files"))
            slots += [dict(kind="input", key=i["key"], label=i["label"]) for i in inputs]
            if order_seed is not None:
                random.Random(order_seed).shuffle(slots)
            if order.selection.order == "seeded":
                random.Random(order.selection.seed).shuffle(files)
            if order.selection.mode == "count" and order.selection.order != "decider":
                files = files[: order.selection.count]
            started = self.clock()
            value = dict(
                contract=SESSION,
                id=identifier,
                title=order.title,
                order=order.model_dump(mode="json"),
                order_digest=preview["digest"],
                workspace=preview["workspace"]["id"],
                origin=dict(
                    origin or {},
                    **({"agent": agent} if agent else {}),
                    **({"approved_by_owner": True} if agent and approved else {}),
                ),  # fmt: skip
                agent_ceiling_hours=(
                    preview["ceiling"]["hours"] if agent and not approved else None
                ),
                state="listening",
                started_at=now_iso(started),
                started_epoch=started,
                ended_at=None,
                end=None,
                end_reason=None,
                ran_seconds=0.0,
                listened_seconds=0.0,
                yielded_seconds=0.0,
                sounds=0,
                windows=0,
                failed=0,
                current=None,
                runs=[],
                plan=dict(
                    slots=slots, window=preview["window_seconds"], base=base, files=len(files)
                ),
                cursor=dict(
                    slot=0, file=0, window=0, stay_started=None, passes=0, files_done=False
                ),
                dropped={},
                failures={},
                memory=None
                if not order.recursion.enabled
                else __import__("khipu.recursion", fromlist=["x"]).empty_memory(),
                files_heard=0,
                decisions=0,
                report=None,
                moves=[],
                marks=[],
                computer=dict(memory=None, free_disk_bytes=None, read_at=None),
            )
            self._mark(value, "started")
            self.save(value, files=files)
            self._launch(value)
        except BaseException:
            with self.lock, self.control.lock:
                if self.control.reserved_by == identifier:
                    self.control.reserved_by = None
            raise
        return self.view(value)

    def _launch(self, value):
        from .transport import bind_worker

        live = dict(
            stop=threading.Event(), wake=threading.Event(), reason=None, thread=None,
            background=bool(value["order"].get("background")), run=None, skip=False, resting=False,
        )  # fmt: skip
        live["yield"] = threading.Event()
        live["thread"] = threading.Thread(
            target=bind_worker(self.work), args=(value,), daemon=True, name="session-" + value["id"]
        )
        with self.lock:
            self.live[value["id"]] = live
        live["thread"].start()

    def resume(self, identifier, *, agent=None, from_yield=False):
        """Continue an interrupted session, or one that yielded to the line, from where it was,
        under the same id."""
        value = self.get(identifier)
        wanted = "yielded" if from_yield else "interrupted"
        if value["state"] != wanted:
            raise SessionError(
                409,
                f"Only {'a yielded' if from_yield else 'an interrupted'} session is continued here",
            )
        owner = (value.get("origin") or {}).get("agent")
        if agent and agent != owner:
            raise SessionError(
                403, "Only its owner or the agent that started it continues a session"
            )
        if agent:
            # The switches are read again, as when the line starts an agent's session.
            approved = bool((value.get("origin") or {}).get("approved_by_owner"))
            self._agent_switches(SessionOrder.model_validate(value["order"]), approved)
        with self.lock, self.control.lock:
            if self.control.reserved_by or any(t.is_alive() for t in self.control.threads.values()):
                raise SessionError(409, "Khipu is busy; wait for the active work or stop it")
            self.control.reserved_by = identifier
        if from_yield:
            value["yielded_seconds"] = round(
                value.get("yielded_seconds", 0.0)
                + self.clock()
                - (value.get("yielded_epoch") or self.clock()),
                1,
            )
            value.pop("yielded_epoch", None)
        value.update(state="listening", note=None, yield_reason=None)
        self._mark(value, "returned" if from_yield else "continued")
        self.save(value)
        try:
            self._launch(value)
        except BaseException:
            with self.lock, self.control.lock:
                self.control.reserved_by = None
            raise
        return self.view(value)

    def stop(self, identifier, *, agent=None):
        value = self.get(identifier)
        owner = (value.get("origin") or {}).get("agent")
        if agent and agent != owner:
            raise SessionError(403, "An agent stops only a session it started")
        with self.lock:
            live = self.live.get(identifier)
            if live is None or not live["thread"].is_alive():
                raise SessionError(409, "This session is not running")
            # The reason is said before the stop is seen, and a session resting between pulses
            # is woken: its next boundary is now.
            live["reason"] = "stopped_by_agent" if agent else "stopped"
            live["stop"].set()
            live["wake"].set()
        return dict(self.view(value), stopping="at the next boundary")

    def close(self, identifier):
        value = self.get(identifier)
        if value["state"] != "interrupted":
            raise SessionError(
                409, "Only an interrupted session is closed this way; stop a running one"
            )
        self._end(value, "closed", "Closed by its owner after an interruption")
        self.save(value)
        return self.view(value)

    # -- the brief ------------------------------------------------------------------------

    def _mark(self, value, reason):
        marks = value.setdefault("marks", [])
        # Moves are numbered from the first; a mark remembers how many had been made, so
        # trimming old moves never shifts what "since this mark" means.
        made = sum(int(value.get(k) or 0) for k in ("windows", "failed", "skipped"))
        marks.append(dict(mark=len(marks) + 1, at=now_iso(self.clock()), reason=reason, move=made))  # fmt: skip

    def brief(self, identifier, since_mark=0, after_move=None, limit=100):
        with self.db(immediate=False) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT payload FROM sessions WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise SessionError(404, "No session has that id")
            value = json.loads(row[0])
            marks = value.get("marks") or []
            since = (
                next((m["move"] for m in marks if m["mark"] == since_mark), 0) if since_mark else 0
            )
            by_source = self._by_source_counts(value, db)
            recent = db.execute(
                """SELECT record FROM session_records WHERE session=? AND seq>?
                               AND record IS NOT NULL ORDER BY seq DESC LIMIT 50""",
                (identifier, since),
            ).fetchall()
            page = (
                session_ledger.page(db, identifier, after_move, limit)
                if after_move is not None
                else None
            )
        moves = [
            {
                k: m.get(k)
                for k in ("at", "move", "source", "label", "window", "status", "record", "reason")
            }
            for m in (value.get("moves") or [])
            if m["move"] > since
        ][-20:]
        elapsed = max(
            0.0,
            (value.get("ended_epoch") or self.clock())
            - value["started_epoch"]
            - float(value.get("yielded_seconds") or 0.0),
        )
        order = value["order"]
        hours = order["timing"].get("hours")
        remaining_seconds = None
        if hours:
            remaining_seconds = max(0.0, hours * 3600 - elapsed)
        remaining_sounds = None
        if order["timing"].get("sounds"):
            remaining_sounds = max(0, order["timing"]["sounds"] - value["sounds"])
        out = dict(
            contract=BRIEF,
            session=value["id"],
            state=value["state"],
            end=value.get("end"),
            mark=len(marks),
            since_mark=since_mark,
            elapsed_seconds=round(elapsed, 1),
            remaining=dict(seconds=remaining_seconds, sounds=remaining_sounds),
            heard=dict(
                sounds=value["sounds"],
                windows=value["windows"],
                by_source=[dict(source=k, windows=n) for k, n in sorted(by_source.items())],
            ),
            moves=moves,
            failed=[
                dict(source=k, reason=v) for k, v in sorted((value.get("dropped") or {}).items())
            ],
            records=[r[0] for r in reversed(recent)]
            or [
                m["record"]
                for m in (value.get("moves") or [])
                if m["move"] > since and m.get("record")
            ][-50:],
            computer=value.get("computer"),
            current=value.get("current"),
            move_count=session_ledger.count(value),
        )
        if page is not None:
            out["move_page"] = page
        return out

    # -- the work -------------------------------------------------------------------------

    def _checkpoint(self, value, move):
        try:
            self.save(value, move=move)
        except Exception:
            # The finalizer must never re-save a rolled-back cursor without its evidence.
            previous = self.get(value["id"])
            value.clear()
            value.update(previous)
            raise

    def _end(self, value, end, reason):
        moment = self.clock()
        value.update(
            state="ended", end=end, end_reason=reason, ended_at=now_iso(moment), ended_epoch=moment,
            current=None, ran_seconds=round(moment - value["started_epoch"], 1),
        )  # fmt: skip
        self._mark(value, "ended")

    def _sleep(self, live, seconds):
        """Wait between pulses; a stop or a yield ends the wait."""
        if self.wait is not None:
            self.wait(seconds)
            return live["stop"].is_set() or live["yield"].is_set()
        live["wake"].wait(max(0.0, seconds))
        live["wake"].clear()
        return live["stop"].is_set() or live["yield"].is_set()

    def _at_boundary(self, value):
        """Whether the session may give way now: between windows of a station or an input,
        between pulses, and between files, never inside a file heard whole."""
        slots = value["plan"]["slots"]
        if not slots:
            return True
        slot = slots[value["cursor"]["slot"] % len(slots)]
        return slot["kind"] != "files" or value["cursor"]["window"] == 0

    def _read_computer(self, value):
        value["computer"] = dict(
            memory=self.pressure(),
            free_disk_bytes=self.free(self.root),
            read_at=now_iso(self.clock()),
        )
        return value["computer"]

    def _next(self, value, files):
        """The next window, as `(slot, selection, after)` or None when nothing is left to hear."""
        plan, cursor, order = value["plan"], value["cursor"], value["order"]
        slots = plan["slots"]
        window = plan["window"]
        for _ in range(len(slots) + 1):
            live = [i for i, s in enumerate(slots) if _slot_key(s) not in value["dropped"]]
            if not live:
                return None
            index = cursor["slot"] % len(slots)
            slot = slots[index]
            if _slot_key(slot) in value["dropped"]:
                cursor.update(slot=cursor["slot"] + 1, stay_started=None)
                continue
            forced = cursor.pop("forced", None)
            if forced and value.get("last") and value["last"].get("ref") == forced["ref"]:
                # The same window again, through another listening mode (a decider's relisten).
                if slot["kind"] == "radio":
                    from .recursion import require_held_window

                    require_held_window(value.get("lease"), slot["key"], forced)
                again = dict(value["last"], listening_mode=forced["listening_mode"], relisten=True)
                if forced.get("lease_id") and forced.get("lease_sha256"):
                    again["lease_id"] = forced["lease_id"]
                    again["lease_sha256"] = forced["lease_sha256"]
                return slot, again
            if slot["kind"] == "radio":
                if cursor["stay_started"] is None:
                    cursor["stay_started"] = self.clock()
                return slot, dict(
                    kind="radio",
                    ref=slot["key"],
                    label=slot["label"],
                    start_seconds=0.0,
                    seconds=window,
                )
            if slot["kind"] == "input":
                seconds = min(order["hearing"]["input"]["seconds"], window, INPUT_SECONDS)
                return slot, dict(
                    kind="microphone",
                    ref=slot["key"],
                    label=slot["label"],
                    start_seconds=0.0,
                    seconds=seconds,
                )
            # files
            if cursor["file"] >= len(files):
                if (
                    order["selection"]["when_done"] == "again"
                    and files
                    and order["selection"]["mode"] != "count"
                ):
                    cursor.update(file=0, window=0, passes=cursor["passes"] + 1)
                else:
                    value["dropped"]["files"] = "Every file was heard"
                    cursor["files_done"] = True
                    continue
            item = files[cursor["file"]]
            start = cursor["window"] * window
            seconds = min(window, max(0.0, item["duration"] - start))
            if seconds <= 0.05:
                cursor.update(file=cursor["file"] + 1, window=0)
                continue
            return slot, dict(
                kind="file",
                ref=item["ref"],
                label=item["name"][:256],
                start_seconds=round(start, 3),
                seconds=round(seconds, 3),
            )
        return None

    def _advance(self, value, slot, files, heard_ok, skipped=False, selection=None):
        """After a window: move the cursor, count sounds. A skip moves on to the next sound.

        With recursion on, the decider moves the session between stations, files and kinds of
        source; this only steps through a file's windows and counts what was heard."""
        cursor, order = value["cursor"], value["order"]
        recursive = order["recursion"]["enabled"]
        if selection and selection.get("relisten"):
            return
        if skipped:
            if slot["kind"] == "files":
                cursor.update(file=cursor["file"] + 1, window=0)
            if slot["kind"] != "files" or len(value["plan"]["slots"]) > 1:
                cursor.update(slot=cursor["slot"] + 1, stay_started=None)
            self._mark(value, "skipped")
            return
        if slot["kind"] == "radio":
            if recursive:
                return
            stay = order["hearing"]["station"]["stay_seconds"]
            if self.clock() - (cursor["stay_started"] or self.clock()) >= stay:
                value["sounds"] += 1
                cursor.update(slot=cursor["slot"] + 1, stay_started=None)
                self._mark(value, "source changed")
        elif slot["kind"] == "input":
            value["sounds"] += 1
            if len(value["plan"]["slots"]) > 1 and not recursive:
                cursor["slot"] += 1
                self._mark(value, "source changed")
        else:
            item = files[cursor["file"]]
            total = _windows(item["duration"], value["plan"]["window"], order["hearing"]["file"])
            if heard_ok and cursor["window"] + 1 < total:
                cursor["window"] += 1
                return
            if heard_ok:
                value["sounds"] += 1
                value["files_heard"] = value.get("files_heard", 0) + 1
            cursor.update(file=cursor["file"] + 1, window=0)
            if len(value["plan"]["slots"]) > 1 and not recursive:
                cursor["slot"] += 1
                self._mark(value, "source changed")

    # -- recursion ------------------------------------------------------------------------

    def _recurse(self, value, slot, files, run, selection, live):
        """Fold this window into the session's memory, fill the last decision's outcome, and
        ask the decider at a decision point."""
        from . import recursion as rc

        record = (run.get("results") or {}).get("record_id")
        source = _source_of(selection)
        move = "relisten" if selection.get("relisten") else "listen"
        heard_mode = selection.get("listening_mode") or (
            ((value.get("plan") or {}).get("base") or {}).get("source") or {}
        ).get("listening_mode")
        value["memory"] = rc.fold(value.get("memory") or rc.empty_memory(), source, move=move,
                                  mode=heard_mode)  # fmt: skip
        clean_last = {
            k: v
            for k, v in selection.items()
            if k not in {"relisten", "listening_mode", "lease_id", "lease_sha256"}
        }
        if slot["kind"] != "files" or selection.get("relisten"):
            value["last"] = clean_last
        elif value["cursor"]["window"] != 0:
            value["last"] = clean_last
            return  # inside a file heard whole: no decision until its end
        else:
            value["last"] = clean_last
        if value["order"]["recursion"].get("decision_harness"):
            # Never spend another turn after the last authorized sound or file.
            if end := self._bounds(value, live):
                self._end(value, *end)
                return
            if not record:
                self._end(value, "failed", "Direct routing requires a retained account")
                return
        if record:
            self._decide(value, slot, files, record, selection, live, run=run)

    def _preferred_modes(self, run) -> list[str]:
        """Listening modes prioritized by Jev's audio_route and AKOÚŌ's route."""
        results = (run or {}).get("results") or {}
        ordered: list[str] = []
        audio_route = results.get("audio_route")
        if isinstance(audio_route, dict):
            ear = audio_route.get("primary_ear")
            if isinstance(ear, str) and ear and ear not in ordered:
                ordered.append(ear)
        route = results.get("route")
        if isinstance(route, dict):
            for key in ("primary", "corrective", "secondary"):
                ear = route.get(key)
                if isinstance(ear, str) and ear and ear not in ordered:
                    ordered.append(ear)
        return ordered

    def _modes(self, live):
        if "modes" not in live:
            try:
                controls = self.control.call("oida", "/listening/options").get("controls") or {}
                from .circuit import CIRCUIT_MODES

                names = [
                    m if isinstance(m, str) else m.get("id") for m in controls.get("modes") or []
                ]
                names = [n for n in names if n]
                live["modes"] = [m for m in CIRCUIT_MODES if m in names] + [
                    n for n in names if n not in CIRCUIT_MODES
                ]
            except Exception:
                live["modes"] = []
        return live["modes"]

    def _persons_allowed(self):
        try:
            from .agent_access import AgentAccess
            from .state_paths import station_root

            root = station_root()
            return bool(root and AgentAccess(root / "agents").read()["persons_notes"])
        except Exception:
            return False

    def _related(self, value, record):
        """Heard files of this session acoustically related to `record`, nearest first, and the
        related records themselves (for the workspace's context)."""
        try:
            found = self.control.call(
                "akousmata", "/api/acoustic/query",
                dict(asset_id="record:" + record, scope="memory", limit=12, include_generated=False),
            )  # fmt: skip
        except Exception:
            return [], []
        records = [
            str(r.get("asset_id") or "").removeprefix("record:")
            for r in found.get("results") or [] if str(r.get("asset_id") or "").startswith("record:")
        ]  # fmt: skip
        records = [r for r in records if r and r != record]
        by_record = self._record_to_source(value)
        refs = []
        for r in records:
            ref = by_record.get(r)
            if (
                ref
                and (ref.startswith("folder:") or ref.startswith("arrival:"))
                and ref not in refs
            ):
                refs.append(ref)
        return refs, records

    def _comparisons(self, value, record, context, related_records, *, skip_radio=False):
        """Records the decider may compare with, as the session's context says."""
        if isinstance(context, dict) and context.get("session"):
            try:
                other = self.get(context["session"])
            except SessionError:
                return []
            return self._recent_records(other, limit=8, skip_radio=skip_radio)
        if context == "workspace":
            chosen = []
            allowed = self._persons_allowed()
            from .accounts import is_persons_account

            for r in related_records[:8]:
                if not allowed:
                    try:
                        held = self.control.call("akousmata", "/api/records/" + r)
                    except Exception as exc:
                        logging.getLogger(__name__).debug(
                            "sessions: skipping unreadable akousmata record %s (%s)",
                            r,
                            type(exc).__name__,
                        )
                        continue
                    if is_persons_account((held or {}).get("record")):
                        continue
                chosen.append(r)
            return chosen
        return self._recent_records(value, exclude=record, limit=8, skip_radio=skip_radio)

    def _decide(self, value, slot, files, record, selection, live, *, run=None):
        from . import recursion as rc
        from .circuit import circuit_context
        from .operations import safe_error

        rec = value["order"]["recursion"]
        rules = rc.rules_of(rec)
        context = rec.get("context") or "session"
        memory = value["memory"]
        if isinstance(context, dict) and context.get("session"):
            try:
                memory = rc.merged(memory, self.get(context["session"]).get("memory"))
            except SessionError:
                pass
        related_refs, related_records = (
            self._related(value, record)
            if (slot["kind"] == "files" or context == "workspace")
            else ([], [])
        )
        offered, not_offered = rc.candidates(
            value,
            slot,
            files,
            rules=rules,
            memory=memory,
            modes=self._modes(live),
            related=related_refs,
            preferred_modes=self._preferred_modes(run),
            lease=value.get("lease"),
            heard_sources=self._heard_sources(value) if slot["kind"] == "files" else None,
        )
        if not offered:
            return
        source = _source_of(dict(selection, relisten=False))
        heard_modes = list(((memory.get("sources") or {}).get(source) or {}).get("modes") or {})
        circuit = circuit_context(memory, source, rules, layer="general", depth=0,
                                  heard_modes=[], heard_listening_modes=heard_modes[:8])  # fmt: skip
        # The decider tells staying from leaving by comparing this key with the moves' own
        # `source_key`, which names the station, the file or the input as the moves do.
        circuit["source_key"] = selection["ref"]
        direct = rec.get("decision_harness")
        # A radio grant covers the current window only. Its system-output account
        # cannot be reused as historical evidence on the next direct decision.
        comparisons = self._comparisons(
            value, record, context, related_records, skip_radio=bool(direct)
        )
        step = value.get("decisions", 0) + 1
        wanted = rc.provider_of(rec.get("decider"))
        tried, chosen, result, sent = [], None, None, None
        if direct:
            offered.append(
                dict(id="stop", action="stop", description="End this session", arguments={})
            )
        for attempt, provider in enumerate(
            [wanted] if direct else dict.fromkeys([wanted, "akouo"])
        ):
            request = rc.routing_request(value, provider=provider, record_id=record, offered=offered,
                                         circuit=circuit, comparison_ids=comparisons, step=step * 10 + attempt)  # fmt: skip
            sent = request
            try:
                if provider not in {"akouo", "rules", "local_ecology", "local_structured"}:
                    # Stored sessions from before these grants may be reopened.
                    Recursion.model_validate(rec)
                    origin = value.get("origin") or {}
                    if origin.get("agent") or origin.get("ingress", "loopback") != "loopback":
                        raise SessionError(403, "Only the local operator can grant external access")
                    if slot["kind"] == "radio":
                        from .source_registry import require

                        require(selection["ref"], "external_processing")
                if direct:
                    from .external_access import ExternalAccess
                    from .routing_candidates import validate_decision

                    current_source = self._window_options(value, selection).source
                    current_source.external = ExternalAccess(
                        kind=current_source.kind,
                        ref=current_source.ref,
                        text=rec["allow_external_text"],
                        speech=rec["allow_external_speech"],
                        memory=rec["allow_external_memory"],
                    )
                    service = self.control.situated.direct_text
                    result, gate = service.route(
                        current_source,
                        direct,
                        rec["decision_effort"],
                        request,
                        stopped=lambda: (
                            live["stop"].is_set()
                            or live["yield"].is_set()
                            or self._time_left(value) <= 0
                        ),
                    )
                    if problem := validate_decision(result, request):
                        raise ValueError(problem)
                    gate.admit(request, result)
                    if result["proposal"]["abstained"]:
                        break
                else:
                    result = rc.ask(self.control.call, request, sleep=self.decision_sleep)
                proposal = result.get("proposal") or {}
                candidate = next(
                    (c for c in offered if c["id"] == proposal.get("candidate_id")), None
                )
                if candidate is None or not rc.unchanged(candidate, proposal):
                    raise ValueError(
                        "The decider answered outside the offered moves, or changed a move's arguments"
                    )
                if direct and slot["kind"] == "radio" and candidate["action"] == "relisten":
                    rc.require_held_window(value.get("lease"), slot["key"], candidate["arguments"])
                chosen = candidate
                break
            except Exception as exc:
                tried.append(dict(provider=provider, error=safe_error(exc)[:300]))
        before = (value["cursor"]["slot"], value["cursor"].get("file"))
        if direct and (not chosen or chosen["action"] == "stop"):
            value.pop("pending_decision", None)
            self._end(
                value,
                "failed" if tried else "stopped",
                tried[0]["error"] if tried else "Direct decider stopped or declined all moves",
            )
            decider = dict(
                kind="reasoner",
                provider=wanted,
                model=(result or {}).get("model_id"),
                fallback_from=None,
            )
        elif chosen is not None:
            rc.apply(value, chosen, files)
            provider = (result or {}).get("provider_id") or ("akouo" if tried else wanted)
            fallback_from = (
                tried[0]["provider"] if tried else (wanted if provider != wanted else None)
            )
            decider = dict(
                kind="router" if provider == "akouo" else "rules" if provider == "rules" else "reasoner",
                provider=provider, model=((result or {}).get("proposal") or {}).get("actual_model"),
                fallback_from=fallback_from,
            )  # fmt: skip
        else:
            decider = dict(kind="fixed", provider=None, model=None, fallback_from=wanted)
            if slot["kind"] == "radio":
                # Oída could not decide: the stay rule decides, as a fixed rotation would.
                value["cursor"].update(slot=value["cursor"]["slot"] + 1, stay_started=None)
        if (
            slot["kind"] == "radio"
            and (value["cursor"]["slot"], value["cursor"].get("file")) != before
        ):
            value["sounds"] += 1
            self._mark(value, "source changed")
        value["decisions"] = step
        decision = dict(
            contract=rc.DECISION,
            id=f"dec_{value['id'][4:]}_{step:05d}",
            session=value["id"],
            step=step,
            at=now_iso(self.clock()),
            record=record,
            context=dict(
                digest=rc.context_digest(sent or {}),
                source_key=source,
                kind=context if isinstance(context, str) else "session:" + context["session"],
                comparisons=len(comparisons),
            ),  # fmt: skip
            offered=[
                dict(
                    id=c["id"],
                    action=c["action"],
                    pick=c["arguments"].get("pick"),
                    label=c["description"],
                )
                for c in offered
            ],
            not_offered=not_offered,
            chosen=chosen["id"] if chosen else None,
            decider=decider,
            tried=tried,
            overridden_by_rules=False,
            reasoning=((result or {}).get("proposal") or {}).get("arguments", {}).get("reasoning")
            if chosen
            else None,
            outcome=None,
        )
        if direct:
            decision.update(
                harness=direct,
                effort=rec["decision_effort"],
                operation=sent["request_id"],
                is_authorizing=False,
                abstained=bool(((result or {}).get("proposal") or {}).get("abstained")),
            )
        if chosen is not None and chosen["action"] != "stop":
            value["pending_decision"] = decision["id"]
        value.setdefault("decisions_tail", []).append(
            dict(move=chosen["action"] if chosen else "stop" if direct else "fixed")
        )
        value["decisions_tail"] = value["decisions_tail"][-8:]

        try:
            self.save(value, decision=(decision, sent))
        except Exception:
            previous = self.get(value["id"])
            value.clear()
            value.update(previous)
            raise

    def _store_decision(self, decision, sent, *, db=None):
        if db is None:
            with self.db() as conn:
                return self._store_decision(decision, sent, db=conn)
        else:
            db.execute(
                "INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?)",
                (decision["id"], decision["session"], decision["step"], json.dumps(decision),
                 json.dumps((sent or {}).get("context") or {})),
            )  # fmt: skip

    def _outcome(self, identifier, outcome, *, db=None):
        if db is None:
            with self.db() as conn:
                return self._outcome(identifier, outcome, db=conn)
        else:
            row = db.execute("SELECT payload FROM decisions WHERE id=?", (identifier,)).fetchone()
            if row:
                value = json.loads(row[0])
                value["outcome"] = outcome
                db.execute(
                    "UPDATE decisions SET payload=? WHERE id=?", (json.dumps(value), identifier)
                )

    def decisions(self, session):
        self.get(session)
        with self.db(immediate=False) as db:
            rows = db.execute(
                "SELECT payload FROM decisions WHERE session=? ORDER BY step", (session,)
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def mark(self, identifier, mark, candidate=None):
        """A person's mark on a decision: kept, or another offered candidate was better."""
        from . import recursion as rc

        if mark not in {"kept", "would_choose"}:
            raise SessionError(422, "mark: kept or would_choose")
        with self.db() as db:
            row = db.execute("SELECT payload FROM decisions WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise SessionError(404, "No decision has that id")
            value = json.loads(row[0])
            offered = {c["id"] for c in value["offered"]}
            if mark == "would_choose" and candidate not in offered:
                raise SessionError(422, "would_choose names one of the offered candidates")
            value["mark"] = dict(contract=rc.MARK, decision=identifier, mark=mark,
                                 candidate=candidate if mark == "would_choose" else None, by="person",
                                 at=now_iso(self.clock()))  # fmt: skip
            db.execute("UPDATE decisions SET payload=? WHERE id=?", (json.dumps(value), identifier))
        return value

    def export_decisions(self, *, session=None, with_accounts=False):
        """The decisions of this workspace (or one session), one line each, written to a local
        file. No audio; a person's notes only with the owner's switch; account text only when
        asked."""
        from . import recursion as rc
        from .accounts import is_persons_account
        from .state_paths import station_root

        root = station_root()
        if root is None:
            raise SessionError(503, "Configure local storage for exports")
        with self.db() as db:
            rows = db.execute(
                "SELECT payload, context FROM decisions" + (" WHERE session=?" if session else "") + " ORDER BY session, step",
                ((session,) if session else ()),
            ).fetchall()  # fmt: skip
        allowed = self._persons_allowed()
        lines = []
        for raw, context in rows:
            decision = json.loads(raw)
            line = dict(contract=rc.EXPORT, decision={k: v for k, v in decision.items() if k != "mark"},
                        context=json.loads(context or "{}"), mark=decision.get("mark"))  # fmt: skip
            if with_accounts and decision.get("record"):
                try:
                    held = (
                        self.control.call("akousmata", "/api/records/" + decision["record"]) or {}
                    )
                    record = held.get("record") or {}
                    if not is_persons_account(record) or allowed:
                        line["account"] = dict(summary=record.get("summary"),
                                               whose="person" if is_persons_account(record) else "machine")  # fmt: skip
                except Exception:
                    line["account"] = None
            lines.append(json.dumps(line, sort_keys=True, ensure_ascii=False))
        folder = root / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        name = (
            f"decisions-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}.jsonl"
        )
        body = ("\n".join(lines) + ("\n" if lines else "")).encode()
        target = folder / name
        target.write_bytes(body)
        target.chmod(0o600)
        return dict(contract=rc.EXPORT, name=name, lines=len(lines),
                    sha256=hashlib.sha256(body).hexdigest(), with_accounts=with_accounts,
                    persons_notes=allowed)  # fmt: skip

    # -- what agents may reach --------------------------------------------------------------

    def _agent_switches(self, order, approved):
        """Refuse what the owner's switches keep from agents; answer the hours an agent may
        listen on its own word (None when the owner approved this order)."""
        from .agent_access import current

        access = current()
        for kind, present in (
            ("radio", order.sources.radio is not None),
            ("pools", bool(order.sources.pools)),
            ("inputs", bool(order.sources.inputs)),
        ):
            if present and not access["sources"][kind]:
                words = {
                    "radio": "Radio is",
                    "pools": "Pools are",
                    "inputs": "The computer's inputs are",
                }[kind]
                raise SessionError(
                    403, f"{words} off for agents in this workspace (switch sources.{kind})"
                )
        if order.recursion.enabled:
            external = order.recursion.decider.startswith("provider:")
            switch = "external" if external else "local"
            if not access["deciders"][switch]:
                raise SessionError(
                    403,
                    f"{'Other' if external else 'Local'} deciders are off for agents in this workspace (switch deciders.{switch})",
                )
        if approved:
            return None
        own = access["sessions"]["own_word_hours"]
        if own == 0:
            raise SessionError(
                403,
                "Agents start no session on their own word in this workspace (switch sessions.own_word_hours); the owner approves each one",
            )
        if order.timing.hours and order.timing.hours > own:
            raise SessionError(
                403,
                f"Longer than the {_hours(own)} an agent listens on its own word here (switch "
                "sessions.own_word_hours); a longer session needs the owner's approval for this order",
            )
        return own

    # -- reports --------------------------------------------------------------------------

    def reports(self, session, *, agent=None):
        """A session's reports: every final one, and drafts to their authors and the owner."""
        self.get(session)
        with self.db(immediate=False) as db:
            rows = db.execute(
                "SELECT payload FROM reports WHERE session=? ORDER BY id", (session,)
            ).fetchall()
        found = [json.loads(r[0]) for r in rows]
        if agent:
            label = agent.removeprefix("agent:")
            found = [r for r in found if r["state"] == "final" or _authored_by(r, label)]
        return found

    def write_report(self, session, identifier, body, *, agent=None):
        """Write or revise a report on a session: free text that always says, beside it, what
        sounded and through which sources and models (Khipu adds that basis itself)."""
        import re

        from .agent_access import current

        if agent and not current()["reports"]:
            raise SessionError(403, "Agents write no reports in this workspace (switch reports)")
        value = self.get(session)
        if not re.fullmatch(r"rep_[a-z0-9-]{4,40}", identifier or ""):
            raise SessionError(
                422, "A report id is rep_ and 4 to 40 lowercase letters, digits or hyphens"
            )
        if not isinstance(body, dict):
            raise SessionError(422, "Expected the report")
        text, title = body.get("text"), body.get("title")
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 64 * 1024:
            raise SessionError(422, "text: 1 byte to 64 KiB of Markdown")
        if not isinstance(title, str) or not 0 < len(title.strip()) <= 200:
            raise SessionError(422, "title: 1 to 200 characters")
        state = body.get("state", "draft")
        if state not in {"draft", "final"}:
            raise SessionError(422, "state: draft or final")
        authors = body.get("authors")
        if authors is None:
            authors = (
                [dict(kind="agent", label=agent.removeprefix("agent:"))]
                if agent
                else [dict(kind="person")]
            )
        if (
            not isinstance(authors, list)
            or not 0 < len(authors) <= 4
            or any(
                not isinstance(a, dict)
                or a.get("kind") not in {"agent", "person"}
                or (
                    a.get("kind") == "agent"
                    and not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", str(a.get("label") or ""))
                )
                for a in authors
            )
        ):
            raise SessionError(
                422, "authors: up to four, each {kind: agent, label} or {kind: person}"
            )
        writer = (
            dict(kind="agent", label=agent.removeprefix("agent:")) if agent else dict(kind="person")
        )
        if agent and any(a.get("kind") == "person" for a in authors):
            raise SessionError(
                403,
                "An agent names no person as an author; the person writes their own, or answers with responds_to",
            )
        if not any(_same_author(a, writer) for a in authors):
            raise SessionError(403, "A report is written only by one of its authors")
        records = self._all_records(value)
        cites = body.get("cites") or []
        if not isinstance(cites, list) or len(cites) > 200 or any(c not in records for c in cites):
            raise SessionError(422, "cites: records this session made")
        responds = body.get("responds_to")
        with self.lock, self.db() as db:
            row = db.execute("SELECT payload FROM reports WHERE id=?", (identifier,)).fetchone()
            previous = json.loads(row[0]) if row else None
            if previous and previous["session"] != session:
                raise SessionError(409, "That report id belongs to another session")
            if previous and not any(_same_author(a, writer) for a in previous["authors"]):
                raise SessionError(403, "A report is revised only by one of its authors")
            revision = previous["revision"] if previous else 0
            if body.get("expected_revision") != revision:
                raise SessionError(409, "The report changed since it was read; reload it")
            if responds is not None:
                other = db.execute("SELECT payload FROM reports WHERE id=?", (responds,)).fetchone()
                if (
                    other is None
                    or json.loads(other[0])["session"] != session
                    or responds == identifier
                ):
                    raise SessionError(422, "responds_to: another report on this session")
            order = value["order"]
            base = (value.get("plan") or {}).get("base") or {}
            source = base.get("source") or {}
            basis = dict(
                sources=sorted(self._heard_sources(value, db=db)),
                windows=value.get("windows", 0),
                preset=order["listening"]["preset"],
                route_preset=source.get("route_preset"),
                model=source.get("model_id") or (source.get("audio_model") or {}).get("model_id"),
                decider=(order.get("recursion") or {}).get("decider") if (order.get("recursion") or {}).get("enabled") else "fixed",
                session_state=value["state"],
            )  # fmt: skip
            report = dict(
                contract=REPORT, id=identifier, session=session, authors=authors, responds_to=responds,
                title=title.strip(), text=text, format="markdown", cites=cites, state=state,
                revision=revision + 1, written_at=now_iso(self.clock()), basis=basis,
                sha256=hashlib.sha256(text.encode()).hexdigest(),
                earlier=((previous or {}).get("earlier") or []) + ([previous["sha256"]] if previous else []),
            )  # fmt: skip
            db.execute(
                "INSERT OR REPLACE INTO reports VALUES (?,?,?)",
                (identifier, session, json.dumps(report)),
            )
        if state == "final":
            value["report"] = identifier
            self.save(value)
        return report

    # -- saved orders -----------------------------------------------------------------------

    def presets(self):
        with self.db(immediate=False) as db:
            rows = db.execute("SELECT payload FROM session_presets ORDER BY id").fetchall()
        return [json.loads(r[0]) for r in rows]

    def save_preset(self, identifier, name, raw, expected_revision):
        """Keep a session order under a name, validated as it would be ordered. The owner's."""
        import re

        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,46}[a-z0-9]", identifier or ""):
            raise SessionError(
                422, "A saved order's id is 2 to 48 lowercase letters, digits or hyphens"
            )
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 80:
            raise SessionError(422, "name: 1 to 80 characters")
        try:
            order = SessionOrder.model_validate(raw)
        except ValidationError as exc:
            error = exc.errors()[0]
            raise SessionError(
                422, ".".join(str(p) for p in error["loc"]) + ": " + error["msg"]
            ) from exc
        with self.lock, self.db() as db:
            row = db.execute(
                "SELECT payload FROM session_presets WHERE id=?", (identifier,)
            ).fetchone()
            revision = json.loads(row[0])["revision"] if row else 0
            if expected_revision != revision:
                raise SessionError(409, "The saved order changed since it was read; reload it")
            value = dict(contract=PRESET, id=identifier, name=name.strip(), order=order.model_dump(mode="json"),
                         digest=digest(order), revision=revision + 1, saved_at=now_iso(self.clock()))  # fmt: skip
            db.execute(
                "INSERT OR REPLACE INTO session_presets VALUES (?,?)",
                (identifier, json.dumps(value)),
            )
        return value

    def delete_preset(self, identifier):
        with self.lock, self.db() as db:
            if db.execute("DELETE FROM session_presets WHERE id=?", (identifier,)).rowcount == 0:
                raise SessionError(404, "No saved order has that id")
        return dict(removed=identifier)

    def planner_admission(self):
        """The owner's admission of the local planner as a decider here, or None."""
        try:
            value = json.loads((self.root / "decider-admissions.json").read_text())
        except (OSError, ValueError):
            return None
        entry = value.get("local_planner") if isinstance(value, dict) else None
        return entry if isinstance(entry, dict) and entry.get("result_sha256") else None

    def admit_planner(self, result_sha256):
        """Admit the local planner, naming a stored, passing result of the decision exercises."""
        from .decision_exercises import stored_result

        result = stored_result(self.root, result_sha256)
        if result is None:
            raise SessionError(404, "No stored exercise result has that digest")
        if result.get("provider") != "local_ecology" or not result.get("passed"):
            raise SessionError(409, "That result is not a passing run of the local planner")
        value = dict(local_planner=dict(result_sha256=result_sha256, admitted_at=now_iso(self.clock()),
                                        set_sha256=result["set_sha256"]))  # fmt: skip
        target = self.root / "decider-admissions.json"
        target.write_text(json.dumps(value, sort_keys=True) + "\n")
        target.chmod(0o600)
        return value["local_planner"]

    def _hold(self, value, selection, begin):
        """An arrival being heard whole is held, so it is neither dismissed nor removed between windows."""
        if selection["kind"] != "file" or not selection["ref"].startswith("arrival:"):
            return
        try:
            from .arrivals import store

            arrivals = store()
            identifier = selection["ref"].removeprefix("arrival:")
            if begin:
                arrivals.program_begins(identifier, value["id"], workspace_id=value.get("workspace"),
                                        until=self.clock() + 3600)  # fmt: skip
            else:
                arrivals.program_ends(identifier, value["id"])
        except Exception as exc:
            logging.getLogger(__name__).debug(
                "sessions: arrival program hook failed (%s)", type(exc).__name__
            )

    def _window_options(self, value, selection):
        from .run_contracts import RunOptions

        options = deepcopy(value["plan"]["base"])
        source = options["source"]
        if (source.get("kind"), source.get("ref")) != (selection.get("kind"), selection.get("ref")):
            source.pop("external", None)
            source.pop("allow_external_audio", None)
        for key in (
            "folder_sweep",
            "expected_source_sha256",
            "live_end_seconds",
            "declared_lineage",
            "window_bounds",
        ):
            source.pop(key, None)
        source.update(
            {
                k: v
                for k, v in selection.items()
                if k not in {"relisten", "lease_id", "lease_sha256"}
            }
        )
        options.update(
            reasoning=False, decision=None, circuit=None, generation="off",
            acoustic_retrieval="off", review_generation=False,
            initiator_class="model_proposed_admitted"
            if (value.get("origin") or {}).get("agent") or (value.get("origin") or {}).get("proposed_by")
            else "operator_manual",
        )  # fmt: skip
        for field in (
            "decision_harness",
            "reasoning_harness",
            "reasoning_effort",
            "decision_effort",
        ):
            options.pop(field, None)
        return RunOptions.model_validate(options)

    def _release_lease(self, value, reason: str) -> None:
        """Release any Oída held-window lease owned by this session."""
        lease = value.pop("lease", None)
        if not isinstance(lease, dict) or lease.get("status") != "leased" or not lease.get("id"):
            return
        try:
            receipt = self.control.call(
                "oida",
                "/sources/window-leases/"
                + quote(str(lease["id"]), safe="")
                + "?reason="
                + quote(reason[:200], safe=""),
                method="DELETE",
                timeout=15,
            )
            kept = (
                {
                    k: receipt.get(k)
                    for k in ("id", "sha256", "status", "deleted_at", "audio_deleted", "reason")
                }
                if isinstance(receipt, dict)
                else {"id": lease["id"], "status": "released", "reason": reason[:200]}
            )
        except Exception as exc:
            kept = {
                "id": lease["id"],
                "sha256": lease.get("sha256"),
                "status": "release_unconfirmed",
                "reason": str(exc)[:200],
            }
        value.setdefault("lease_receipts", []).append(kept)
        del value["lease_receipts"][:-32]

    def _listen(self, value, live, selection):
        """One window as one run of Control; waits for it to settle. Returns the run."""
        from .run_contracts import Start
        from .transport import checkpoint as station_checkpoint

        number = value["windows"] + value["failed"] + value.get("skipped", 0) + 1
        run_id = f"ses-{value['id'][4:]}-{number:06d}"
        options = self._window_options(value, selection)

        def guard(operation=None):
            station_checkpoint()

        guard.paused = lambda: False
        guard.deadline_at = lambda: None
        origin = {
            k: v
            for k, v in (value.get("origin") or {}).items()
            if k in {"ingress", "device_label", "agent"}
        }
        origin.setdefault("ingress", "loopback")
        origin["session"] = value["id"]
        rec = (value.get("order") or {}).get("recursion") or {}
        window_lease = None
        if (
            selection.get("relisten")
            and selection.get("lease_id")
            and selection.get("lease_sha256")
        ):
            window_lease = {
                "id": selection["lease_id"],
                "sha256": selection["lease_sha256"],
            }
        elif selection["kind"] == "radio" and rec.get("enabled") and rec.get("lease_seconds"):
            window_lease = {"seconds": float(rec["lease_seconds"])}
        start_kwargs = dict(
            owner=value["id"],
            guard=guard,
            policy={},
            request_origin=origin,
        )
        if window_lease is not None:
            start_kwargs["window_lease"] = window_lease
        self.control.start(
            Start(request_id=run_id, options=options, initiator_class=options.initiator_class),
            **start_kwargs,
        )
        with self.lock:
            live["run"] = run_id
        try:
            # Wake as soon as the window's run ends, not on the next tick of a poll.
            while self.control.is_active(run_id):
                thread = self.control.threads.get(run_id)
                if thread is not None:
                    thread.join(0.5)
                else:
                    time.sleep(0.05)
        finally:
            with self.lock:
                live["run"] = None
        return self.control.get(run_id)

    def _bounds(self, value, live):
        """Why the session ends now, or None."""
        order = value["order"]
        timing = order["timing"]
        ceilings = self.ceilings()
        elapsed = max(
            0.0,
            self.clock() - value["started_epoch"] - float(value.get("yielded_seconds") or 0.0),
        )
        if live["stop"].is_set():
            said = {
                "stopped": "Stopped by its owner",
                "stopped_by_agent": "Stopped by the agent that started it",
            }
            return "stopped", said.get(live["reason"], "Stopped")
        if timing.get("sounds") and value["sounds"] >= timing["sounds"]:
            return "sounds_heard", f"{value['sounds']} sounds heard"
        selection = order["selection"]
        if selection["mode"] == "count" and selection["order"] == "decider":
            if value.get("files_heard", 0) >= selection["count"]:
                return "sounds_heard", f"{value['files_heard']} files heard, as asked"
        if timing.get("hours") and elapsed >= timing["hours"] * 3600:
            return "time_passed", f"{timing['hours']} hours passed"
        if elapsed >= ceilings["session_hours"] * 3600:
            return "ceiling", f"The session ceiling of {ceilings['session_hours']} hours"
        own = value.get("agent_ceiling_hours")
        if own is not None and elapsed >= own * 3600:
            return "ceiling", f"The {_hours(own)} an agent listens on its own word"
        free = self.free(self.root)
        if free < ceilings["disk_floor_gib"] * 1024**3:
            value["computer"]["free_disk_bytes"] = free
            return "disk", "Free disk fell below the floor"
        return None

    def _time_left(self, value):
        """Seconds until the nearest bound of time: the order's hours, the session ceiling, or
        the hours an agent listens on its own word."""
        hours = [self.ceilings()["session_hours"]]
        for given in (value["order"]["timing"].get("hours"), value.get("agent_ceiling_hours")):
            if given:
                hours.append(given)
        elapsed = max(
            0.0,
            self.clock() - value["started_epoch"] - float(value.get("yielded_seconds") or 0.0),
        )
        return min(hours) * 3600 - elapsed

    def _memory(self, value, live):
        """Read memory once an hour; rest while it is critical, end if it stays so."""
        last = value["computer"].get("read_epoch")
        if last is not None and self.clock() - last < 3600:
            return None
        reading = self._read_computer(value)
        value["computer"]["read_epoch"] = self.clock()
        if reading["memory"] != "critical":
            return None
        give_up = self.ceilings()["memory_give_up_minutes"] * 60
        began = self.clock()
        value.update(state="resting", rest_reason="The computer's memory is critical")
        with self.lock:
            live["resting"] = True
        self.save(value)
        try:
            while self.clock() - began < give_up:
                # A resource rest is also a session boundary. The clock, disk
                # floor and stop request may all change while we are waiting.
                remaining = min(give_up - (self.clock() - began), self._time_left(value))
                self._sleep(live, max(0, min(30, remaining)))
                if ended := self._bounds(value, live):
                    return ended
                if live["yield"].is_set() and self._at_boundary(value):
                    # Check pressure again on return, even within the same hour.
                    value["computer"].pop("read_epoch", None)
                    return None
                reading = self._read_computer(value)
                reading["read_epoch"] = self.clock()
                if reading["memory"] != "critical":
                    value["state"] = "listening"
                    return None
        finally:
            value["rest_reason"] = None
            with self.lock:
                live["resting"] = False
        return "memory", "The computer's memory stayed critical"

    def work(self, value):
        live = self.live[value["id"]]
        checkpoint_pending = False
        files = self._files(value["id"])
        held = None  # the arrival this session holds while it hears it whole
        last_pulse = value.get("last_pulse_epoch")
        yielded_from_rest = False
        mark_at = self.clock()
        try:
            while True:
                ended = self._bounds(value, live) or self._memory(value, live)
                if ended:
                    self._end(value, *ended)
                    break
                if live["yield"].is_set() and (self._at_boundary(value) or yielded_from_rest):
                    self._release_lease(value, "session yielded")
                    with self.lock:
                        live["skip"] = False
                    moment = self.clock()
                    value.update(
                        state="yielded", current=None, yielded_epoch=moment,
                        yielded_at=now_iso(moment), yield_reason=live.get("yield_reason"),
                    )  # fmt: skip
                    self._mark(value, "yielded")
                    break
                yielded_from_rest = False
                pulse = value["order"]["timing"].get("pulse")
                if pulse and last_pulse is not None:
                    # A rest never outlasts the session: it ends with the session's own time.
                    pause = min(
                        last_pulse + pulse["every_seconds"] - self.clock(), self._time_left(value)
                    )
                    if pause > 0:
                        value.update(state="resting", current=None)
                        with self.lock:
                            live["resting"] = True
                        self.save(value)
                        try:
                            self._sleep(live, pause)
                        finally:
                            with self.lock:
                                live["resting"] = False
                        value["state"] = "listening"
                        if live["yield"].is_set():
                            yielded_from_rest = True
                        # The bounds are read again after every rest, never skipped.
                        continue
                chosen = self._next(value, files)
                if chosen is None:
                    if (
                        value["dropped"].get("files") == "Every file was heard"
                        and len(value["dropped"]) == len(value["plan"]["slots"])
                        and value.get("windows", 0) > 0
                    ):
                        self._end(value, "heard_all", "Every file was heard")
                    else:
                        self._end(value, "sources_failed", "No source is left to hear")
                    break
                slot, selection = chosen
                if not selection.get("relisten") and value.get("lease"):
                    self._release_lease(value, "moved to next window")
                current_file = None
                if slot["kind"] == "files":
                    if selection.get("relisten"):
                        current_file = next(
                            (f for f in files if f["ref"] == selection["ref"]), None
                        )
                    elif value["cursor"]["file"] < len(files):
                        current_file = files[value["cursor"]["file"]]
                value["current"] = dict(
                    source=_source_of(selection),
                    label=selection["label"],
                    window=(value["cursor"]["window"] + 1) if slot["kind"] == "files" else None,
                    of=(
                        _windows(
                            current_file["duration"],
                            value["plan"]["window"],
                            value["order"]["hearing"]["file"],
                        )
                        if current_file is not None
                        else None
                    ),
                )
                value["state"] = "listening"
                self.save(value)
                if held and held != selection["ref"]:
                    self._hold(value, dict(kind="file", ref=held), False)
                    held = None
                if selection["kind"] == "file" and selection["ref"].startswith("arrival:"):
                    self._hold(value, selection, True)
                    held = selection["ref"]
                began = self.clock()
                last_pulse = began
                value["last_pulse_epoch"] = began
                try:
                    run = self._listen(value, live, selection)
                except HTTPException as exc:
                    run = dict(id=None, status="refused", error=str(exc.detail)[:300], results={})
                with self.lock:
                    skipped = bool(live.get("skip"))
                    live["skip"] = False
                ok = run.get("status") == "complete" and not skipped
                # Until checkpointed, counters and cursor updates belong to this window only.
                checkpoint_pending = True
                value["run_count"] = value.get("run_count", len(value["runs"])) + int(
                    bool(run.get("id"))
                )
                value["runs"] = (value["runs"] + [run.get("id")])[-64:]
                move = dict(
                    at=now_iso(self.clock()), move=value["windows"] + value["failed"] + value.get("skipped", 0) + 1,
                    source=_source_of(selection), label=selection["label"],
                    window=selection.get("start_seconds"), run=run.get("id"),
                    status="skipped" if skipped else run.get("status"),
                    record=(run.get("results") or {}).get("record_id"),
                    reason=("Skipped by its owner" if skipped else None) if ok or skipped
                    else (run.get("error") or "The listening did not complete")[:240],
                )  # fmt: skip
                origin = value.get("origin") or {}
                move.update(
                    seconds=selection["seconds"],
                    started_at=now_iso(began),
                    elapsed_seconds=round(max(0, self.clock() - began), 3),
                    listened_seconds=selection["seconds"] if ok else 0,
                    decision=value.get("pending_decision"),
                    mode=selection.get("listening_mode")
                    or value["plan"]["base"]["source"].get("listening_mode"),
                    relisten=bool(selection.get("relisten")),
                    permission=dict(
                        order_digest=value.get("order_digest"),
                        agent=bool(origin.get("agent")),
                        approved_by_owner=origin.get("approved_by_owner"),
                        allow_external_audio=bool(
                            ((run.get("options") or {}).get("source") or {}).get(
                                "allow_external_audio"
                            )
                        ),
                        lease=bool(selection.get("lease_id")),
                    ),
                )
                if ok:
                    value.pop("pending_decision", None)
                value["moves"] = (value["moves"] + [move])[-64:]
                if skipped:
                    value["skipped"] = value.get("skipped", 0) + 1
                elif ok:
                    value["windows"] += 1
                    value["listened_seconds"] = round(
                        value["listened_seconds"] + selection["seconds"], 3
                    )
                    value["failures"].pop(_slot_key(slot), None)
                    if selection.get("relisten") and selection.get("lease_id"):
                        active_lease = value.get("lease")
                        if (
                            isinstance(active_lease, dict)
                            and active_lease.get("id") == selection["lease_id"]
                        ):
                            heard_mode = selection.get("listening_mode")
                            if heard_mode:
                                active_lease.setdefault("modes_heard", []).append(heard_mode)
                    else:
                        wl = (run.get("results") or {}).get("window_lease")
                        if (
                            isinstance(wl, dict)
                            and wl.get("status") == "leased"
                            and wl.get("id")
                            and wl.get("sha256")
                        ):
                            initial_mode = selection.get("listening_mode") or (
                                ((value.get("plan") or {}).get("base") or {}).get("source") or {}
                            ).get("listening_mode")
                            value["lease"] = dict(
                                status="leased",
                                id=wl["id"],
                                sha256=wl["sha256"],
                                expires_at=wl.get("expires_at"),
                                source_key=_source_of(selection),
                                ref=selection["ref"],
                                modes_heard=[initial_mode] if initial_mode else [],
                            )
                        elif isinstance(wl, dict) and wl.get("reason"):
                            value["lease"] = dict(
                                status=wl.get("status") or "not_leased",
                                reason=str(wl.get("reason"))[:300],
                                ref=selection["ref"],
                            )
                else:
                    value["failed"] += 1
                    key = _slot_key(slot)
                    if slot["kind"] != "files":
                        value["failures"][key] = value["failures"].get(key, 0) + 1
                        if value["failures"][key] >= FAILURES_IN_A_ROW:
                            value["dropped"][key] = move["reason"]
                            self._mark(value, "source failed")
                self._advance(value, slot, files, ok, skipped=skipped, selection=selection)
                recurse = value["order"]["recursion"]["enabled"] and ok
                if recurse:
                    # Checkpoint before waiting for the owner. No SQLite lock spans the call.
                    self._checkpoint(value, move)
                    checkpoint_pending = False
                    self._recurse(value, slot, files, run, selection, live)
                    if value["state"] == "ended":
                        break
                if held and slot["kind"] == "files" and value["cursor"]["window"] == 0:
                    self._hold(value, dict(kind="file", ref=held), False)
                    held = None
                if self.clock() - mark_at >= MARK_SECONDS:
                    self._mark(value, "quarter hour")
                    mark_at = self.clock()
                value["ran_seconds"] = round(self.clock() - value["started_epoch"], 1)
                self._checkpoint(value, None if recurse else move)
                checkpoint_pending = False
        except InterruptedError:
            if checkpoint_pending:
                value = self.get(value["id"])
            self._end(value, "stopped", "Stopped with the transport")
        except Exception as exc:  # a defect, said and kept
            if checkpoint_pending:
                value = self.get(value["id"])
            from .operations import safe_error

            self._end(value, "failed", safe_error(exc))
        finally:
            if value.get("lease"):
                self._release_lease(value, "session " + str(value.get("state") or "ended"))
            if held:
                self._hold(value, dict(kind="file", ref=held), False)
            if value["state"] not in {"ended", "yielded"}:
                self._end(value, "failed", "The session ended without a said reason")
            self.save(value)
            with self.lock, self.control.lock:
                live["skip"] = False
                live["resting"] = False
                self.live.pop(value["id"], None)
                if self.control.reserved_by == value["id"]:
                    self.control.reserved_by = None


def _hours(n):
    return f"{n} hour" if n == 1 else f"{n} hours"


def _same_author(a, b) -> bool:
    return a.get("kind") == b.get("kind") and (
        a.get("kind") == "person" or a.get("label") == b.get("label")
    )


def _authored_by(report, label) -> bool:
    return any(
        a.get("kind") == "agent" and a.get("label") == label for a in report.get("authors") or []
    )


def _windows(duration, window, hearing) -> int:
    total = max(1, math.ceil(max(0.0, float(duration) - 0.05) / float(window)))
    mode = hearing["mode"] if isinstance(hearing, dict) else hearing.mode
    count = hearing.get("count") if isinstance(hearing, dict) else hearing.count
    if mode == "first":
        return 1
    if mode == "windows":
        return min(total, int(count))
    return total


def _slot_key(slot) -> str:
    return "files" if slot["kind"] == "files" else f"{slot['kind']}:{slot['key']}"


def _source_of(selection) -> str:
    if selection["kind"] == "file":
        return selection["ref"]
    if selection["kind"] == "radio":
        return "radio:" + selection["ref"]
    return "input:" + selection["ref"]


# ── routes ───────────────────────────────────────────────────────────────────────────


class _Participant:
    """The transport's view of sessions: their workers, and a stop."""

    is_sessions = True

    def __init__(self, current):
        self.current = current

    def workers(self):
        service = self.current()
        return service.workers() if service else []

    def transport_command(self, action):
        service = self.current()
        if service:
            service.transport_command(action)


def proposed_of(body: dict) -> dict:
    """What an order made from a sentence says of itself: proposed by the local planner, and the
    sentence's digest. Attribution only; the order is admitted by its owner like any other."""
    proposed = body.get("proposed") if isinstance(body, dict) else None
    if not isinstance(proposed, dict) or proposed.get("by") != "local_planner":
        return {}
    digest_ = proposed.get("sentence_sha256")
    ok = (
        isinstance(digest_, str)
        and len(digest_) == 64
        and all(c in "0123456789abcdef" for c in digest_)
    )
    return dict(proposed_by="local_planner", **({"direction": digest_} if ok else {}))


def build_router(get_control) -> APIRouter:
    from .operation_policy import agent_of, ingress

    router = APIRouter(prefix="/api/owner/sessions")
    instance = None
    lock = threading.Lock()

    def get_service():
        nonlocal instance
        with lock:
            if instance is None:
                instance = SessionService(get_control())
            return instance

    router.get_service = get_service
    router.participant = _Participant(lambda: instance)

    def refusing(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except SessionError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    async def body(request: Request, limit=32 * 1024):
        raw = await request.body()
        if len(raw) > limit:
            raise HTTPException(413, f"A session order holds {limit // 1024} KiB at most")
        try:
            value = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(422, "Expected a JSON object") from exc
        if not isinstance(value, dict):
            raise HTTPException(422, "Expected a JSON object")
        return value

    @router.get("")
    def listing(limit: int = Query(50, ge=1, le=200)):
        return dict(contract=SESSION, sessions=get_service().list(limit=limit))

    @router.get("/presets")
    def presets():
        return dict(contract=PRESET, presets=get_service().presets())

    @router.put("/presets/{identifier}")
    async def save_preset(identifier: str, request: Request):
        if agent_of(request):
            raise HTTPException(403, "Saved session orders are the owner's to keep")
        value = await body(request)
        return await asyncio.to_thread(
            refusing,
            get_service().save_preset,
            identifier,
            value.get("name"),
            value.get("order"),
            value.get("expected_revision"),
        )

    @router.delete("/presets/{identifier}")
    def delete_preset(identifier: str, request: Request):
        if agent_of(request):
            raise HTTPException(403, "Saved session orders are the owner's to keep")
        return refusing(get_service().delete_preset, identifier)

    direction_router = APIRouter(prefix="/api/owner/direction")
    router.direction = direction_router

    @direction_router.post("")
    async def direction(request: Request):
        """A sentence read by the local planner as a session order. Nothing starts."""
        from .direction import direct

        if agent_of(request):
            raise HTTPException(
                403, "An agent writes the typed order itself; sentences are a person's"
            )
        value = await body(request, 4096)
        try:
            return await asyncio.to_thread(direct, get_service(), value.get("sentence"))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/ceilings")
    def read_ceilings():
        return get_service().ceilings()

    @router.put("/ceilings")
    async def write_ceilings(request: Request):
        if agent_of(request):
            raise HTTPException(403, "The session ceilings are the owner's to set")
        value = await body(request, 4096)
        return await asyncio.to_thread(
            refusing,
            get_service().set_ceilings,
            value.get("changes"),
            value.get("expected_revision"),
        )

    @router.post("/preview")
    async def preview(request: Request):
        value = await body(request)
        agent = agent_of(request)
        approved = bool(agent and value.get("approved_by_owner") is True)
        return await asyncio.to_thread(
            refusing,
            lambda: get_service().prepare(value.get("order"), agent=agent, approved=approved)[0],
        )

    @router.post("/start")
    async def start(request: Request):
        value = await body(request)
        agent = agent_of(request)
        origin = dict(ingress=ingress(request), **proposed_of(value))
        label = request.headers.get("x-khipu-device-label")
        if label and 0 < len(label) <= 80:
            origin["device_label"] = label
        approved = bool(agent and value.get("approved_by_owner") is True)
        return await asyncio.to_thread(
            refusing,
            get_service().start,
            value.get("order"),
            value.get("digest"),
            origin=origin,
            agent=agent,
            approved=approved,
        )

    @router.get("/{identifier}")
    def detail(identifier: str):
        if not __import__("re").fullmatch(SESSION_ID, identifier):
            raise HTTPException(422, "A session id is ses_ and 24 hexadecimal digits")
        return refusing(lambda: get_service().view(get_service().get(identifier)))

    @router.get("/{identifier}/reports")
    def session_reports(identifier: str, request: Request):
        return dict(
            contract=REPORT,
            reports=refusing(get_service().reports, identifier, agent=agent_of(request)),
        )

    @router.put("/{identifier}/reports/{report}")
    async def write_report(identifier: str, report: str, request: Request):
        value = await body(request, 80 * 1024)
        return await asyncio.to_thread(
            refusing,
            get_service().write_report,
            identifier,
            report,
            value,
            agent=agent_of(request),
        )

    @router.get("/{identifier}/decisions")
    def decisions(identifier: str):
        from .recursion import DECISION

        return dict(contract=DECISION, decisions=refusing(get_service().decisions, identifier))

    decisions_router = APIRouter(prefix="/api/owner/decisions")
    router.decisions = decisions_router

    def owner_only(request: Request, what: str):
        if agent_of(request):
            raise HTTPException(403, what + " is the owner's")

    @decisions_router.put("/admissions/local_planner")
    async def admit_planner(request: Request):
        owner_only(request, "Admitting a decider")
        value = await body(request, 4096)
        return await asyncio.to_thread(
            refusing, get_service().admit_planner, value.get("result_sha256")
        )

    @decisions_router.get("/admissions")
    def admissions():
        return dict(local_planner=get_service().planner_admission())

    @decisions_router.post("/exercises/results")
    async def store_exercises(request: Request):
        """Keep a run of the decision exercises: Khipu grades the raw answers itself."""
        from .decision_exercises import grade, store_result

        owner_only(request, "Storing an exercise result")
        value = await body(request, 256 * 1024)
        answers, provider = value.get("answers"), value.get("provider")
        if not isinstance(answers, dict) or not isinstance(provider, str) or not provider:
            raise HTTPException(422, "Send the raw answers and the provider they came from")

        def _store():
            result = grade(answers, provider=provider, model=value.get("model"))
            result["answers"] = answers
            store_result(get_service().root, result)
            return result

        return await asyncio.to_thread(_store)

    @decisions_router.post("/export")
    async def export(request: Request):
        owner_only(request, "Exporting decisions")
        value = await body(request, 4096)
        session = value.get("session")
        if session is not None and not __import__("re").fullmatch(SESSION_ID, str(session)):
            raise HTTPException(422, "session: a session id")
        return await asyncio.to_thread(
            refusing,
            get_service().export_decisions,
            session=session,
            with_accounts=bool(value.get("with_accounts")),
        )

    @decisions_router.put("/{identifier}/mark")
    async def mark(identifier: str, request: Request):
        owner_only(request, "Marking a decision")
        value = await body(request, 4096)
        return await asyncio.to_thread(
            refusing,
            get_service().mark,
            identifier,
            value.get("mark"),
            value.get("candidate"),
        )

    @router.get("/{identifier}/brief")
    def brief(
        identifier: str,
        since_mark: int = Query(0, ge=0, le=100000),
        after_move: int | None = Query(None, ge=0),
        limit: int = Query(100, ge=1, le=200),
    ):
        return refusing(get_service().brief, identifier, since_mark, after_move, limit)

    @router.post("/{identifier}/{action}")
    def act(identifier: str, action: str, request: Request):
        agent = agent_of(request)
        service = get_service()
        if action == "stop":
            return refusing(service.stop, identifier, agent=agent)
        if action == "continue":
            return refusing(service.resume, identifier, agent=agent)
        if action == "close":
            if agent:
                raise HTTPException(403, "Closing an interrupted session is the owner's")
            return refusing(service.close, identifier)
        raise HTTPException(404, "route not available")

    return router
