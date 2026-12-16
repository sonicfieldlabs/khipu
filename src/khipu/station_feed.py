"""The Listening Station feed: a journal of station events, and the projector that fills it.

The projector reads Khipu's own stores (runs, programs, Swarms, attention paths,
discoveries, operation receipts, transport state) with plain read-only
connections, reads the owners only through the paths Khipu already uses (records
filtered by Oída's archive visibility, GERM's library), turns what changed into
``telar/station-event/v1`` events with ``station_projection``, and appends them
to ``station/feed/feed.sqlite3``.

The journal follows the public journal's cursor rules: an ``epoch`` and a
monotonic ``offset``; a reader resumes with ``after``; a reset rotates the epoch
and a stale cursor is refused with ``ResetRequired``. Inserts are idempotent by
event id, so re-projecting a receipt never duplicates it.

Basis: the first pass after a process starts reads receipts it did not see
happen, so its events are ``reconstructed_from_receipt``. Only a change seen on a
later tick is ``observed_live``. Graph events are ``deterministic_derived``.

Record numbers are Khipu's: a record gets the next workspace ordinal the first
time the journal sees it, and an ordinal is never reused, including across a
journal reset. A record that becomes withheld keeps its number and gains a
``memory.record_withheld`` event; nothing already written is rewritten.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import sqlite3
import threading
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import HTTPException

from . import sqlite_util
from . import station_projection as sp
from .library_pages import library_inventory
from .operations import now, safe_error

try:
    import resource
except ImportError:  # Windows has no getrusage; the rest of the diagnostic remains available.
    resource = None

logger = logging.getLogger(__name__)

CONTRACT_FEED = "telar/station-feed/v1"
UPDATED_TABLES = {
    "runs": ("station/control/control.sqlite3", "runs"),
    "programs": ("station/control/programs.sqlite3", "programs"),
    "chains": ("station/situated/chains.sqlite3", "chains"),
    "discoveries": ("station/discovery/discovery.sqlite3", "runs"),
}
RECORD_ID = re.compile(r"[A-Za-z0-9_:-]{1,100}")
OWNER_INTERVAL = 10.0
#: While work is active, records and sounds are re-read this often, so a new memory reaches a Station in seconds.
ACTIVE_OWNER_INTERVAL = 4.0
#: GERM's library read scans its whole library (about 16 s on the Testing workspace on
#: 23 Sept 2026), so it gets a longer timeout and is re-read at most this often.
GERM_TIMEOUT = 30
LIBRARY_INTERVAL = 30.0
VISIBILITY_INTERVAL = 30.0
#: Records are listed newest first, and a tick needs only the new ones (and the newest 80 for
#: the graph): between full listings a tick reads the newest page. Every record, with Oída's
#: visibility of each, was read every 4 s during a run until 30 October 2026, and those reads
#: queued behind the owners' work.
FULL_LISTING_INTERVAL = 60.0
NEWEST_PAGES = 1
#: How many records read whole are kept, by digest, between two readings of a session.
VIEW_CACHE = 6000
_METADATA_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="station-metadata")
_METADATA_SLOTS = threading.BoundedSemaphore(4)


class ResetRequired(ValueError):
    pass


# ── journal ──────────────────────────────────────────────────────────────────


class Journal:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "feed.sqlite3"
        self.lock = threading.RLock()
        self.diagnostics = deque(maxlen=20)
        self.connections = 0
        with self.db("__init__") as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS events (offset INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,"
                " family TEXT NOT NULL, kind TEXT NOT NULL, order_at TEXT, payload TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS ordinals (record_id TEXT PRIMARY KEY, ordinal INTEGER UNIQUE NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS marks (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO meta VALUES ('epoch', ?)", (uuid4().hex,))

    @contextmanager
    def db(self, operation="journal"):
        started = time.monotonic()
        conn = None
        try:
            conn = sqlite_util.connect(self.path, timeout=10, isolation_level="")
            self.connections += 1
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn
        except sqlite3.Error as exc:
            # No SQL, paths, receipt payloads or exception messages in telemetry.
            try:
                free = shutil.disk_usage(self.root).free
                wal = Path(str(self.path) + "-wal")
                wal_bytes = wal.stat().st_size if wal.exists() else 0
            except OSError:
                free = wal_bytes = None
            self.diagnostics.append(
                {
                    "at": now(),
                    "operation": operation,
                    "sqlite_code": getattr(exc, "sqlite_errorcode", None),
                    "sqlite_name": getattr(exc, "sqlite_errorname", type(exc).__name__),
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                    "journal_mode": "WAL",
                    "wal_bytes": wal_bytes,
                    "disk_free_bytes": free,
                    "process_maxrss_native": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    if resource
                    else None,
                    "checkpoint": "not attempted during failure",
                    "memory_pressure": "not sampled",
                }
            )
            logger.warning("Station journal SQLite failure: %s", json.dumps(self.diagnostics[-1]))
            raise
        finally:
            if conn is not None:
                conn.close()

    def status(self) -> dict:
        with self.db("status") as db:
            db.execute("BEGIN")
            epoch = db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()[0]
            high, count = db.execute(
                "SELECT COALESCE(MAX(offset), 0), COUNT(*) FROM events"
            ).fetchone()
        return {"epoch": epoch, "high_water_offset": high, "events": count}

    @property
    def epoch(self) -> str:
        with self.db("epoch") as db:
            return db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()[0]

    def high_water(self) -> int:
        with self.db("high_water") as db:
            return db.execute("SELECT COALESCE(MAX(offset), 0) FROM events").fetchone()[0]

    def count(self) -> int:
        with self.db("count") as db:
            return db.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def mark(self, key: str, default=None):
        with self.db("mark") as db:
            row = db.execute("SELECT value FROM marks WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_mark(self, key: str, value) -> None:
        with self.lock, self.db("set_mark") as db:
            db.execute("INSERT OR REPLACE INTO marks VALUES (?, ?)", (key, json.dumps(value)))

    def ordinals(self) -> dict[str, int]:
        with self.db("ordinals") as db:
            return {
                r["record_id"]: r["ordinal"]
                for r in db.execute("SELECT record_id, ordinal FROM ordinals")
            }

    def insert(
        self, events: list[dict], *, expected_epoch: str | None = None, marks: dict | None = None
    ) -> int:
        """Append new events; an id already present is ignored. Returns how many were new."""
        if not events and not marks:
            return 0
        written = 0
        with self.lock, self.db("insert") as db:
            if (
                expected_epoch is not None
                and db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()[0]
                != expected_epoch
            ):
                return 0
            known = {
                row[0]
                for chunk in _chunks([e["id"] for e in events], 500)
                for row in db.execute(
                    f"SELECT id FROM events WHERE id IN ({','.join('?' * len(chunk))})", chunk
                )
            }
            fresh = [e for e in events if e["id"] not in known]
            # Records are numbered in the order they were retained, never reused.
            records = sorted(
                (e for e in fresh if e["kind"] == "memory.record_retained"),
                key=lambda e: (e.get("order_at") or "", e["subject"]["id"]),
            )
            highest = db.execute("SELECT COALESCE(MAX(ordinal), 0) FROM ordinals").fetchone()[0]
            for item in records:
                rid = item["subject"]["id"]
                row = db.execute(
                    "SELECT ordinal FROM ordinals WHERE record_id=?", (rid,)
                ).fetchone()
                if row is None:
                    highest += 1
                    db.execute("INSERT INTO ordinals VALUES (?, ?)", (rid, highest))
                    ordinal = highest
                else:
                    ordinal = row[0]
                item.setdefault("facts", {})["ordinal"] = ordinal
            seen = set()
            for item in sorted(
                fresh, key=lambda e: (e.get("order_at") or "", e["evidence"]["locator"], e["id"])
            ):
                if item["id"] in seen:
                    continue
                seen.add(item["id"])
                db.execute(
                    "INSERT OR IGNORE INTO events (id, family, kind, order_at, payload) VALUES (?, ?, ?, ?, ?)",
                    (
                        item["id"],
                        item["family"],
                        item["kind"],
                        item.get("order_at"),
                        json.dumps(item, separators=(",", ":"), ensure_ascii=False),
                    ),
                )
                written += 1
            committed_marks = dict(marks or {})
            visibility = [
                e
                for e in fresh
                if e["kind"] in {"memory.record_withheld", "memory.record_available"}
            ]
            if visibility:
                row = db.execute("SELECT value FROM marks WHERE key='visibility'").fetchone()
                states = json.loads(row[0]) if row else {}
                row = db.execute(
                    "SELECT value FROM marks WHERE key='visibility_changes'"
                ).fetchone()
                count = json.loads(row[0]) if row else 0
                for event in visibility:
                    states[event["subject"]["id"]] = event["facts"]["visibility"]
                committed_marks.update(
                    visibility=states, visibility_changes=count + len(visibility)
                )
            for key, value in committed_marks.items():
                db.execute("INSERT OR REPLACE INTO marks VALUES (?, ?)", (key, json.dumps(value)))
        return written

    def read(
        self,
        *,
        epoch: str | None,
        after: int = 0,
        limit: int = 200,
        families: set[str] | None = None,
    ) -> dict:
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("invalid feed bounds")
        with self.db("read") as db:
            db.execute("BEGIN")
            active = db.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()[0]
            high = db.execute("SELECT COALESCE(MAX(offset), 0) FROM events").fetchone()[0]
            if (epoch is not None and epoch != active) or (after and epoch is None) or after > high:
                raise ResetRequired(
                    "The feed was reset or the cursor is ahead of it; read a new snapshot"
                )
            rows = db.execute(
                "SELECT offset, family, payload FROM events WHERE offset > ? ORDER BY offset LIMIT ?",
                (after, limit + 1),
            ).fetchall()
        page = rows[:limit]
        events = []
        for row in page:
            if families is not None and row["family"] not in families:
                continue
            events.append(dict(json.loads(row["payload"]), seq=row["offset"]))
        return {
            "contract": CONTRACT_FEED,
            "epoch": active,
            "after": after,
            "offset": page[-1]["offset"] if page else after,
            "high_water_offset": high,
            "has_more": len(rows) > limit,
            "events": events,
        }

    def tail(self, limit: int, families: set[str] | None = None) -> list[dict]:
        with self.db("tail") as db:
            rows = db.execute(
                "SELECT offset, family, payload FROM events ORDER BY offset DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            dict(json.loads(r["payload"]), seq=r["offset"])
            for r in reversed(rows)
            if families is None or r["family"] in families
        ]

    def reset(self) -> str:
        """Rotate the epoch and clear events and marks. Ordinals are kept: a number is never reused."""
        epoch = uuid4().hex
        with self.lock, self.db("reset") as db:
            db.execute("DELETE FROM events")
            db.execute("DELETE FROM marks")
            db.execute("UPDATE meta SET value=? WHERE key='epoch'", (epoch,))
        return epoch


def _chunks(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]


# ── owner reads, only through the paths Khipu already uses ───────────────────


class OwnerReads:
    """Records under Oída's current visibility, and GERM's library, with short caches."""

    def __init__(self, origins: dict, request=None):
        from .source_inputs import owner_request

        self.origins = origins
        self.request = request or owner_request
        self.lock = threading.Lock()
        self.cache: dict[str, tuple[float, object]] = {}
        self.ttl = OWNER_INTERVAL
        self.inflight: dict[str, Future] = {}
        self.deadline = threading.local()
        # Records already read, by the digest Oída named for them (see `record_views`).
        self.views: dict[str, tuple[str, dict]] = {}
        self.batch_states: bool | None = None

    @contextmanager
    def budget(self, seconds: float):
        previous = getattr(self.deadline, "at", None)
        self.deadline.at = (
            min(previous, time.monotonic() + seconds) if previous else time.monotonic() + seconds
        )
        try:
            yield
        finally:
            self.deadline.at = previous

    def call(self, owner: str, path: str, *, data=None, limit=8 * 1024 * 1024):
        if owner not in self.origins:
            raise LookupError(f"{owner} is not connected")
        timeout = GERM_TIMEOUT if owner == "germ" else 6
        end = getattr(self.deadline, "at", None)
        if end is not None:
            timeout = min(timeout, end - time.monotonic())
            if timeout <= 0:
                raise TimeoutError("Content budget exhausted")
        return self.request(
            self.origins[owner], path, data=data, timeout=timeout, response_limit=limit
        )

    def _cached(self, key: str, seconds: float, load):
        with self.lock:
            hit = self.cache.get(key)
            if hit and time.monotonic() - hit[0] < seconds:
                return hit[1]
            future = self.inflight.get(key)
            leader = future is None
            if leader:
                future = self.inflight[key] = Future()
        if leader:

            def fill():
                # A short content request may stop waiting, but it must not repeatedly
                # cancel a slow metadata scan that the projector also needs.
                self.deadline.at = time.monotonic() + 35
                try:
                    value = load()
                    with self.lock:
                        self.cache[key] = (time.monotonic(), value)
                    future.set_result(value)
                except BaseException as exc:
                    future.set_exception(exc)
                finally:
                    self.deadline.at = None
                    with self.lock:
                        self.inflight.pop(key, None)
                    _METADATA_SLOTS.release()

            if not _METADATA_SLOTS.acquire(blocking=False):
                with self.lock:
                    self.inflight.pop(key, None)
                future.set_exception(TimeoutError("Metadata workers busy; retry"))
            else:
                try:
                    _METADATA_POOL.submit(fill)
                except BaseException as exc:
                    _METADATA_SLOTS.release()
                    with self.lock:
                        self.inflight.pop(key, None)
                    future.set_exception(exc)
        end = getattr(self.deadline, "at", None)
        return future.result(timeout=max(0, end - time.monotonic()) if end else 35)

    def visibility(self, ids: list[str]) -> dict[str, str]:
        states: dict[str, str] = {}
        for chunk in _chunks([i for i in dict.fromkeys(ids) if RECORD_ID.fullmatch(i)], 100):
            value = self.call(
                "oida",
                "/reasoning/workspace/routing/archive/visibility",
                data=json.dumps({"ids": chunk}).encode(),
                limit=64 * 1024,
            )
            given = value.get("states") if isinstance(value, dict) else None
            if not isinstance(given, dict):
                raise ValueError("Oída returned invalid visibility states")
            states.update({k: str(v) for k, v in given.items() if k in chunk})
        return states

    def cards(self, pages: int = 20) -> list[dict]:
        """Record cards Oída currently lets Khipu read, newest first, bounded."""

        def load():
            out, offset = [], 0
            for _ in range(pages):
                value = self.call(
                    "akousmata",
                    "/api/records?"
                    + urlencode(
                        dict(app_filter="oida", accountable="true", limit=101, offset=offset)
                    ),
                )
                rows = [
                    r
                    for r in value.get("records", [])
                    if isinstance(r, dict) and isinstance(r.get("akousma_id"), str)
                ]
                page = rows[:100]
                out.extend(page)
                if len(rows) <= 100:
                    break
                offset += 100
            return list({r["akousma_id"]: r for r in out}.values())

        cards = self._cached(f"cards:{pages}", self.ttl, load)
        states = self.visibility([r["akousma_id"] for r in cards])
        return [r for r in cards if states.get(r["akousma_id"]) == "available"]

    def library(self, *, fresh: bool = False) -> list[dict]:
        def load():
            value = library_inventory(
                lambda path: self.call("germ", path, limit=16 * 1024 * 1024),
                owner=self.origins.get("germ"),
            )
            return [
                i
                for i in value.get("items", [])
                if isinstance(i, dict) and isinstance(i.get("sound_id"), str)
            ]

        return load() if fresh else self._cached("library", max(self.ttl, LIBRARY_INTERVAL), load)

    def research_samples(self, *, fresh: bool = False) -> list[dict]:
        """Oída's unexpired research samples: metadata only, never a path."""

        def load():
            value = self.call("oida", "/sources/research-samples", limit=2 * 1024 * 1024)
            return [
                s
                for s in (value.get("samples") if isinstance(value, dict) else None) or []
                if isinstance(s, dict)
                and isinstance(s.get("id"), str)
                and re.fullmatch(r"rs_[0-9a-f]{24}", s["id"])
            ]

        return load() if fresh else self._cached("research", max(self.ttl, LIBRARY_INTERVAL), load)

    def research(self, alias: str, *, fresh: bool = False) -> dict | None:
        return next(
            (s for s in self.research_samples(fresh=fresh) if sp.research_alias(s["id"]) == alias),
            None,
        )

    def _last(self, key: str):
        """The last value a cache entry held, whatever its age, or None."""
        with self.lock:
            hit = self.cache.get(key)
        return hit[1] if hit else None

    def sound(self, alias: str, *, fresh: bool = False) -> dict | None:
        def find(items):
            return next((i for i in items if sp.sound_alias(i["sound_id"]) == alias), None)

        if not fresh:
            return find(self.library())
        # Only the alias-to-key lookup may use an older listing: GERM authorizes this one
        # sound afresh just below, and refuses it if it is no longer permitted. Refreshing
        # the whole listing first made every expired-cache audio or peaks request pay for
        # GERM's permission check of every library item (seconds), and the Station's
        # 2 s peak reads kept GERM saturated (memory renders, 25 September).
        item = find(self._last("library") or [])
        if item is None:
            item = find(self.library())
        if item is None:
            return None
        value = self.call("germ", f"/library/audio/{item['key']}/authorization", limit=64 * 1024)
        if (
            value.get("contract") != "germ/audio-authorization/v1"
            or value.get("key") != item["key"]
            or sp.sound_alias(value.get("sound_id", "")) != alias
        ):
            raise HTTPException(502, "GERM returned an invalid audio authorization")
        return value

    def read_record(self, identifier: str) -> dict | None:
        """The canonical record under current policy, read whole, or None when it is not
        readable. Oída resolves the record's relations to answer, so this is the costly read."""
        if not RECORD_ID.fullmatch(identifier):
            return None
        value = self.call(
            "oida", "/reasoning/workspace/routing/archive/" + identifier, limit=16 * 1024 * 1024
        )
        view = value.get("view") if isinstance(value, dict) else None
        record = value.get("record") if isinstance(value, dict) else None
        if not isinstance(view, dict) or view.get("state") != "available":
            return None
        if not isinstance(record, dict) or record.get("akousma_id") != identifier:
            return None
        return record

    def record_states(self, ids: list[str]) -> dict[str, dict] | None:
        """Each record's state under current policy and its digest, in one request for up to 500
        (`oida/archive-digests/v1`), or None from an Oída that has no such route."""
        if self.batch_states is False:
            return None
        states: dict[str, dict] = {}
        for chunk in _chunks(ids, 500):
            try:
                value = self.call(
                    "oida",
                    "/reasoning/workspace/routing/archive/digests",
                    data=json.dumps({"ids": chunk}).encode(),
                    limit=1024 * 1024,
                )
            except Exception as exc:
                if getattr(exc, "status_code", None) in {404, 405}:
                    self.batch_states = False
                    return None
                raise
            given = value.get("views") if isinstance(value, dict) else None
            if not isinstance(given, dict):
                self.batch_states = False
                return None
            states.update({k: v for k, v in given.items() if k in chunk and isinstance(v, dict)})
        return states

    def record_views(self, identifiers) -> tuple[dict[str, dict], dict[str, str]]:
        """Each record under current policy, and for every other one why it is missing.

        Oída is asked every time for the state and the digest of all of them, so what is shown
        follows current policy. A record already read whose digest is unchanged is not read
        again: a session's timeline read each of its records whole on every reading, 11 s for
        81 records beside a running circuit (13 November 2026). An Oída without the digest route
        is asked for each record, as before."""
        ids = [
            i for i in dict.fromkeys(identifiers) if isinstance(i, str) and RECORD_ID.fullmatch(i)
        ]
        found: dict[str, dict] = {}
        missing: dict[str, str] = {}
        denied = "owner did not disclose this record"
        failed = "record lookup failed; retry when its owner is reachable"
        try:
            states = self.record_states(ids) if ids else {}
        except Exception as exc:
            logger.debug("station feed: record states are unread (%s)", type(exc).__name__)
            return found, dict.fromkeys(ids, failed)
        for identifier in ids:
            digest = None
            if states is not None:
                view = states.get(identifier) or {}
                digest = view.get("record_sha256")
                if view.get("state") != "available" or not isinstance(digest, str):
                    missing[identifier] = denied
                    continue
                with self.lock:
                    hit = self.views.get(identifier)
                if hit and hit[0] == digest:
                    found[identifier] = copy.deepcopy(hit[1])
                    continue
            try:
                record = self.read_record(identifier)
            except Exception as exc:
                logger.debug("station feed: a record is unread (%s)", type(exc).__name__)
                missing[identifier] = failed
                continue
            if record is None:
                missing[identifier] = denied
                continue
            found[identifier] = record
            if digest:
                with self.lock:
                    self.views[identifier] = (digest, copy.deepcopy(record))
                    while len(self.views) > VIEW_CACHE:
                        self.views.pop(next(iter(self.views)))
        return found, missing

    def record_view(self, identifier: str) -> dict | None:
        """One record under current policy, or None when it is not readable; a failed lookup
        raises, so a caller can tell an owner that is away from one that declines."""
        if not RECORD_ID.fullmatch(identifier):
            return None
        found, missing = self.record_views([identifier])
        if "lookup failed" in missing.get(identifier, ""):
            raise ConnectionError(missing[identifier])
        return found.get(identifier)

    def routing_disclosed(self, ids: list[str]) -> dict[str, bool]:
        out: dict[str, bool] = {}
        from .disclosure import DISCLOSURE_BATCH

        for chunk in _chunks(sorted(set(ids)), DISCLOSURE_BATCH):
            value = self.call(
                "oida",
                "/reasoning/workspace/routing/disclosure",
                data=json.dumps({"ids": chunk}).encode(),
                limit=64 * 1024,
            )
            states = value.get("states", {}) if isinstance(value, dict) else {}
            out.update({i: states.get(i) is True for i in chunk})
        return out


# ── Khipu's own stores ───────────────────────────────────────────────────────


def _open(path: Path):
    """A plain read-only connection. The projector is idempotent, so a row that
    lands between two statements is simply read on the next tick."""
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def read_stores(workspace: Path, since: dict, *, limit: int = 2000, operations: int = 300) -> dict:
    """Receipts changed since each store's watermark, all Swarms, recent operations,
    the transport mode, and the new watermarks. Missing stores are skipped."""
    out: dict = {"problems": [], "watermarks": dict(since), "has_more": {}}
    for name, (relative, table) in UPDATED_TABLES.items():
        out[name] = []
        path = workspace / relative
        if not path.is_file():
            continue
        try:
            conn = _open(path)
            try:
                mark = since.get(name, "")
                # Legacy timestamp marks are inclusively replayed once on upgrade.
                stamp, identifier = mark if isinstance(mark, list) else [mark, ""]
                rows = conn.execute(
                    f'SELECT payload, updated, id FROM "{table}" '
                    "WHERE updated > ? OR (updated = ? AND id > ?) "
                    "ORDER BY updated, id LIMIT ?",
                    (stamp, stamp, identifier, limit + 1),
                ).fetchall()
                out["has_more"][name] = len(rows) > limit
                rows = rows[:limit]
            finally:
                conn.close()
        except sqlite3.Error as exc:
            out["problems"].append(
                {"locator": relative, "reason": f"unreadable: {type(exc).__name__}"}
            )
            continue
        for payload, updated, identifier in rows:
            try:
                value = json.loads(payload)
            except (TypeError, ValueError):
                value = None
            if isinstance(value, dict) and isinstance(value.get("id"), str):
                out[name].append(value)
            if isinstance(updated, str):
                out["watermarks"][name] = [updated, identifier]
    out["swarms"], out["operations"], out["transport_mode"] = [], [], None
    programs_db = workspace / "station/control/programs.sqlite3"
    if programs_db.is_file():
        try:
            conn = _open(programs_db)
            try:
                out["swarms"] = [
                    v
                    for v in (json.loads(r[0]) for r in conn.execute("SELECT payload FROM swarms"))
                    if isinstance(v, dict) and isinstance(v.get("id"), str)
                ]
                row = conn.execute("SELECT mode FROM transport_state").fetchone()
                out["transport_mode"] = row[0] if row else None
            finally:
                conn.close()
        except (sqlite3.Error, ValueError):
            out["problems"].append(
                {"locator": "station/control/programs.sqlite3", "reason": "unreadable"}
            )
    operations_db = workspace / "station/monitoring/operations.sqlite3"
    if operations_db.is_file():
        try:
            conn = _open(operations_db)
            try:
                out["operations"] = [
                    v
                    for v in (
                        json.loads(r[0])
                        for r in conn.execute(
                            "SELECT payload FROM operations ORDER BY created DESC LIMIT ?",
                            (operations,),
                        )
                    )
                    if isinstance(v, dict) and isinstance(v.get("id"), str)
                ]
            finally:
                conn.close()
        except (sqlite3.Error, ValueError):
            out["problems"].append(
                {"locator": "station/monitoring/operations.sqlite3", "reason": "unreadable"}
            )
    return out


def load_receipts(
    workspace: Path, cards: list[dict], *, include_operations: bool = True
) -> sp.Receipts:
    """Everything a historical timeline reads, from Khipu's stores, with visible cards."""
    stores = read_stores(
        workspace, {}, limit=100000, operations=100000 if include_operations else 0
    )
    for name, more in stores["has_more"].items():
        if more:
            stores["problems"].append(
                {
                    "locator": name,
                    "reason": "history read limit reached (100000); view is incomplete",
                }
            )
    if len(stores["operations"]) == 100000:
        stores["problems"].append(
            {
                "locator": "operations",
                "reason": "history read limit reached (100000); view may be incomplete",
            }
        )
    listening = {"listening_sessions": [], "reports": []}
    relative = sp.STORES["listening_sessions"][0]
    if (workspace / relative).is_file():
        try:
            conn = _open(workspace / relative)
            try:
                from .session_ledger import hydrate

                conn.execute("BEGIN")
                for name in listening:
                    table = sp.STORES[name][1]
                    listening[name] = sp.read_payloads(
                        conn, table, f"{relative}#{table}", stores["problems"]
                    )
                hydrate(conn, listening["listening_sessions"], stores["problems"])
            finally:
                conn.close()
        except sqlite3.Error:
            stores["problems"].append({"locator": relative, "reason": "unreadable"})
    return sp.Receipts(
        runs=stores["runs"],
        programs=stores["programs"],
        swarms=stores["swarms"],
        chains=stores["chains"],
        discoveries=stores["discoveries"],
        operations=stores["operations"],
        listening_sessions=listening["listening_sessions"],
        reports=listening["reports"],
        records=cards,
        problems=stores["problems"],
    )


# ── the projector ────────────────────────────────────────────────────────────


class Projector:
    def __init__(self, journal: Journal, settings, workspace: Path, reads: OwnerReads | None):
        self.journal = journal
        self.settings = settings
        self.workspace = Path(workspace)
        self.reads = reads
        self.first_pass = True
        self.programs: dict[str, dict] = {}
        self.runs: dict[str, dict] = {}
        self.chains: dict[str, dict] = {}
        self.swarms: dict[str, dict] = {}
        self.owner_at = 0.0
        self.visibility_at = 0.0
        self.listing_at = float("-inf")
        self.health = {
            "state": "stopped",
            "last_tick": None,
            "last_error": None,
            "events_written": 0,
            "ticks": 0,
            "owner_reads": "not yet",
        }
        self.owner_thread: threading.Thread | None = None
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.lock = threading.RLock()

    # lanes: a Swarm's agents are listener-1…N in agent order; everything else is listener-1.
    def _membership(self):
        lanes, runs = {}, {}
        for swarm in self.swarms.values():
            for index, agent in enumerate(
                a for a in swarm.get("agent_ids") or [] if isinstance(a, str)
            ):
                lanes[agent] = (f"listener-{index + 1}", swarm["id"])
        for program in self.programs.values():
            lane, swarm = lanes.get(program["id"], ("listener-1", program.get("swarm_id")))
            for rid in sp._program_run_ids(program):
                runs[rid] = (lane, program["id"], swarm)
        return lanes, runs

    def tick(self, *, include_owners=True) -> int:
        with self.lock, self.journal.lock:
            return self._tick(include_owners=include_owners)

    def _tick(self, *, include_owners=True) -> int:
        basis = "reconstructed_from_receipt" if self.first_pass else "observed_live"
        observed = None if self.first_pass else now()
        since = {} if self.first_pass else self.journal.mark("watermarks", {})
        # The first pass reads the whole backlog so its events are all reconstructed.
        stores = read_stores(self.workspace, since, limit=100000 if self.first_pass else 2000)
        for name in ("programs", "runs", "chains"):
            store = getattr(self, name)
            for item in stores[name]:
                store[item["id"]] = item
            if len(store) > 2000:
                for key in sorted(store, key=lambda k: store[k].get("updated_at") or "")[
                    : len(store) - 2000
                ]:
                    store.pop(key, None)
        self.swarms = {s["id"]: s for s in stores["swarms"]}
        lanes, membership = self._membership()
        events: list[dict] = []

        def add(function, *args, **kwargs):
            try:
                events.extend(function(*args, basis=basis, observed_at=observed, **kwargs))
            except (KeyError, TypeError, ValueError, AttributeError):
                pass  # a malformed receipt is skipped here; timelines report it as a problem

        for swarm in stores["swarms"]:
            add(
                sp.swarm_events,
                swarm,
                lanes={a: lanes[a][0] for a in swarm.get("agent_ids") or [] if a in lanes},
            )
        for program in stores["programs"]:
            lane, swarm = lanes.get(program["id"], ("listener-1", program.get("swarm_id")))
            add(sp.program_events, program, lane=lane)
            for index, discovery in enumerate(sp._embedded_discoveries(program)):
                add(
                    sp.discovery_events,
                    discovery,
                    lane=lane,
                    program=program["id"],
                    swarm=swarm,
                    locator=f"programs[id={program['id']}].discoveries[{index}]",
                )
        run_lane = {}
        for run in stores["runs"]:
            lane, program, swarm = membership.get(run["id"], ("listener-1", None, None))
            run_lane[run["id"]] = lane
            add(sp.run_events, run, lane=lane, program=program, swarm=swarm)
        for chain in stores["chains"]:
            parent = chain.get("parent_id")
            lane, program, swarm = membership.get(
                parent, (run_lane.get(parent, "listener-1"), None, None)
            )
            add(
                sp.chain_events,
                chain,
                lane=lane,
                run=parent if parent in self.runs else None,
                program=program,
                swarm=swarm,
            )
        for discovery in stores["discoveries"]:
            add(sp.discovery_events, discovery, lane="listener-1")
        chain_ids = set(self.chains)
        for operation in stores["operations"]:
            reference = (
                operation.get("reference") if isinstance(operation.get("reference"), str) else ""
            )
            refs = {}
            if reference.startswith("control-"):
                refs["run"] = reference[8:]
            elif reference.startswith("situated-") and reference[9:] in chain_ids:
                refs["chain"] = reference[9:]
            elif reference in chain_ids:
                refs["chain"] = reference
            add(
                sp.operation_events,
                operation,
                lane=membership.get(refs.get("run"), ("listener-1",))[0],
                refs=refs,
            )
        marks = {"watermarks": stores["watermarks"]}
        mode = stores.get("transport_mode")
        if mode and mode != self.journal.mark("transport_mode"):
            count = self.journal.mark("transport_changes", 0) + 1
            stamp = now()
            events.append(
                sp.event(
                    "transport",
                    "transport.mode",
                    subject={"owner": sp.STATION_OWNER, "kind": "transport", "id": "transport"},
                    basis=basis,
                    observed_at=observed,
                    store="station/control/programs.sqlite3",
                    locator="transport_state.mode",
                    clock_at=stamp,
                    clock_kind="observation",
                    status=mode,
                    actor={"role": sp.STATION_OWNER},
                    facts={"mode": mode},
                    discriminator=f"{count}:{mode}",
                )
            )
            marks.update(transport_mode=mode, transport_changes=count)
        # Khipu's own events are journaled before the owner reads, which can be slow
        # while a model is loading, so a slow owner never delays what Khipu already knows.
        written = self.journal.insert(events, marks=marks)
        if include_owners:
            written += self.journal.insert(self._owners(basis, observed))
        self.first_pass = False
        self.health.update(
            last_tick=now(),
            events_written=self.health["events_written"] + written,
            ticks=self.health["ticks"] + 1,
            store_problems=stores["problems"],
        )
        return written

    def _owners(
        self, basis: str, observed: str | None, *, expected_epoch: str | None = None
    ) -> list[dict]:
        interval = ACTIVE_OWNER_INTERVAL if self._active() else OWNER_INTERVAL
        if self.reads is None or time.monotonic() - self.owner_at < interval:
            return []
        with self.lock:
            runs, programs, chains = (
                list(self.runs.values()),
                list(self.programs.values()),
                list(self.chains.values()),
            )
        self.reads.ttl = interval
        self.owner_at = time.monotonic()
        events: list[dict] = []
        cards: list[dict] = []
        library: list[dict] = []
        try:
            if time.monotonic() - self.listing_at >= FULL_LISTING_INTERVAL:
                cards = self.reads.cards()
                self.listing_at = time.monotonic()
            else:
                cards = self.reads.cards(pages=NEWEST_PAGES)
            for card in cards:
                events.extend(sp.record_events(card, basis=basis, observed_at=observed))
            library = self.reads.library() if "germ" in self.reads.origins else []
            for item in library:
                events.extend(sp.sound_events(item, basis=basis, observed_at=observed))
            if "oida" in self.reads.origins:
                try:
                    for sample in self.reads.research_samples():
                        events.extend(
                            sp.research_sample_events(sample, basis=basis, observed_at=observed)
                        )
                except Exception as exc:  # an Oída without research samples lists none
                    logger.debug(
                        "station feed: research samples are unread (%s)", type(exc).__name__
                    )
            self.health["owner_reads"] = "ok"
            self.health["last_owner_tick"] = now()
        except Exception as exc:  # an owner being down must not stop the Khipu-owned feed
            self.health["owner_reads"] = safe_error(exc)
            # Without the visible records the graph would journal memories as stubs for good.
            return events
        try:
            from .observatory import project

            parts = {
                "memory": {
                    "records": sorted(cards, key=lambda c: c.get("created_at") or "", reverse=True)[
                        :80
                    ]
                },
                "library": {"items": library[:100]},
                "control": {
                    "runs": sorted(runs, key=lambda r: r.get("updated_at") or "", reverse=True)[:30]
                },
                "programs": {"programs": programs},
                "attention": {
                    "chains": sorted(chains, key=lambda c: c.get("updated_at") or "", reverse=True)[
                        :24
                    ]
                },
            }
            events.extend(
                sp.graph_events(
                    project(parts),
                    basis="deterministic_derived",
                    fallback_at=now(),
                    observed_at=observed,
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
        if time.monotonic() - self.visibility_at >= VISIBILITY_INTERVAL:
            self.visibility_at = time.monotonic()
            events.extend(self._visibility(basis, observed, expected_epoch=expected_epoch))
        return events

    def _visibility(
        self, basis: str, observed: str | None, *, expected_epoch: str | None = None
    ) -> list[dict]:
        """Say when a numbered record stops being readable, or becomes readable again."""
        epoch = expected_epoch or self.journal.epoch
        known = self.journal.ordinals()
        if not known:
            return []
        try:
            states = self.reads.visibility(list(known))
        except Exception as exc:
            self.health["owner_reads"] = safe_error(exc)
            return []
        with self.journal.lock:
            if self.journal.epoch != epoch:
                return []
            previous = self.journal.mark("visibility", {})
            count = self.journal.mark("visibility_changes", 0)
            events = []
            for rid, state in states.items():
                was = previous.get(rid, "available")
                if state == was:
                    continue
                count += 1
                stamp = now()
                events.append(
                    sp.event(
                        "memory",
                        "memory.record_withheld"
                        if state != "available"
                        else "memory.record_available",
                        subject={"owner": "akousmata", "kind": "record", "id": rid},
                        basis=basis,
                        observed_at=observed,
                        store=f"oida archive visibility ({sp.READ_THROUGH})",
                        locator=f"visibility[{rid}]",
                        clock_at=stamp,
                        clock_kind="observation",
                        status=state,
                        actor={"role": "memory"},
                        refs={"record": rid},
                        facts={"ordinal": known.get(rid), "visibility": state},
                        discriminator=f"{count}:{state}",
                    )
                )
                previous[rid] = state
            return events

    # thread

    def start(self):
        if (self.thread and self.thread.is_alive()) or (
            self.owner_thread and self.owner_thread.is_alive()
        ):
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name="station-projector", daemon=True)
        self.thread.start()
        self.owner_thread = threading.Thread(
            target=self._owner_loop, name="station-owners", daemon=True
        )
        self.owner_thread.start()

    def stop(self):
        self.stop_event.set()

    def _loop(self):
        while not self.stop_event.is_set():
            value = self.settings.read()
            if not value["enabled"]:
                self.health["state"] = "paused: sharing is off"
                self.stop_event.wait(2)
                continue
            try:
                self.health["state"] = "running"
                self.tick(include_owners=False)
                self.health["last_error"] = None
            except Exception as exc:  # the projector must never raise into Khipu's work
                self.health.update(state="failed", last_error=safe_error(exc))
            pacing = value["pacing"]
            active = self._active()
            self.stop_event.wait(
                pacing["projector_active_seconds"] if active else pacing["projector_idle_seconds"]
            )
        self.health["state"] = "stopped"

    def _owner_loop(self):
        first, last_epoch = True, None
        while not self.stop_event.is_set():
            if self.settings.read()["enabled"]:
                started = time.monotonic()
                try:
                    epoch = self.journal.epoch
                    if epoch != last_epoch:
                        first, self.owner_at, last_epoch = True, 0, epoch
                    previous_attempt = self.owner_at
                    if self.reads:
                        self.reads.deadline.at = started + 35
                    events = self._owners(
                        "reconstructed_from_receipt" if first else "observed_live",
                        None if first else now(),
                        expected_epoch=epoch,
                    )
                    if not self.stop_event.is_set() and self.settings.read()["enabled"]:
                        written = self.journal.insert(events, expected_epoch=epoch)
                        with self.lock:
                            self.health["events_written"] += written
                    first = False
                    if self.owner_at != previous_attempt:
                        self.health["owner_elapsed_ms"] = round(
                            (time.monotonic() - started) * 1000, 3
                        )
                except Exception as exc:
                    self.health["owner_reads"] = safe_error(exc)
                finally:
                    if self.reads:
                        self.reads.deadline.at = None
            self.stop_event.wait(1)

    def _active(self) -> bool:
        with self.lock:
            return any(
                item.get("status") in sp.ACTIVE
                for store in (self.runs, self.programs, self.chains)
                for item in store.values()
            )
