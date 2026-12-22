"""Immutable configuration and durable, at-most-once agenda admission."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import sqlite_util

CONTRACT = "centaur/configuration/v1"
TARGETS = {"quick", "chain", "loop", "swarm", "discovery"}
PRIVATE = {
    "password",
    "token",
    "api_key",
    "credentials",
    "authorization",
    "playback",
    "playback_enabled",
    "session_id",
    "microphone_session_id",
    "capture_grant",
    "allow_external_audio",
    "allow_external_text",
    "allow_external_memory",
    "allow_external_speech",
    "permission_ref",
    "expires_at",
    "operation_id",
    "request_id",
    "lease_id",
    "audio_bytes",
    "record",
    "records",
}


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def normalize(value):
    """One serializer for shared options and all four legacy program draft stores."""
    if not isinstance(value, dict) or set(value) - {
        "contract",
        "target",
        "options",
        "chain",
        "loop",
        "swarm",
        "discovery",
        "drafts",
    }:
        raise ValueError("Unknown configuration fields")
    if value.get("contract", CONTRACT) != CONTRACT or value.get("target") not in TARGETS:
        raise ValueError("Unsupported configuration contract or target")
    if len(canonical(value).encode()) > 512 * 1024:
        raise ValueError("Configuration exceeds 512 KiB")

    def clean(item, depth=0):
        if depth > 24:
            raise ValueError("Configuration is too deeply nested")
        if isinstance(item, dict):
            result = {k: clean(v, depth + 1) for k, v in item.items() if k.lower() not in PRIVATE}
            if "kind" in item and "ref" in item:
                result.pop("external", None)
            if item.get("kind") in {"microphone", "remote"}:
                result["ref"] = ""
            if "retention" in result:
                result.pop("retention")
                result["views"] = []
            return result
        if isinstance(item, list):
            return [clean(v, depth + 1) for v in item]
        return item

    if not isinstance(value.get("options"), dict):
        raise ValueError("Configuration needs shared options")
    for key in ("chain", "loop"):
        if key in value and not isinstance(value[key], dict):
            raise ValueError("Program draft must be an object")
    if "swarm" in value and (not isinstance(value["swarm"], list) or len(value["swarm"]) > 3):
        raise ValueError("Swarm draft must contain at most three agents")
    result = clean(value)
    result["contract"] = CONTRACT
    return result


def next_occurrence(entry, after):
    """First fold only. Round-trip a local time to distinguish DST gaps."""
    zone = ZoneInfo(entry["timezone"])
    schedule = entry["schedule"]
    if schedule["kind"] == "once":
        instant = datetime.fromisoformat(schedule["at"])
        return (instant.timestamp(), "eligible") if instant.timestamp() > after else None
    hour, minute = map(int, schedule["time"].split(":"))
    day = datetime.fromtimestamp(after, zone).date()
    for offset in range(370):
        local = datetime.combine(day + timedelta(days=offset), datetime.min.time()).replace(
            hour=hour, minute=minute
        )
        aware = local.replace(tzinfo=zone, fold=0)
        instant = aware.timestamp()
        if instant <= after:
            continue
        valid = datetime.fromtimestamp(instant, zone).replace(tzinfo=None) == local
        return instant, "eligible" if valid else "skipped_dst_gap"
    raise ValueError("No next occurrence")


def scheduled_configuration(snapshot, entry):
    """Bind a separate agenda grant to the frozen target. Never authorize a loaded draft."""
    from copy import deepcopy

    from .external_access import external_audio, remote_text
    from .run_contracts import RunOptions

    configuration = deepcopy(snapshot["configuration"])
    target = entry["target"]
    if (
        entry.get("snapshot_hash") != snapshot["sha256"]
        or entry.get("revision") != snapshot["revision"]
    ):
        raise ValueError("Agenda must pin the exact snapshot revision and hash")

    def program_steps(plan):
        if not isinstance(plan, dict) or not isinstance(plan.get("steps", []), list):
            raise ValueError("Invalid scheduled program")
        return plan.get("steps", [])

    if target == "quick":
        steps = [configuration["options"]]
    elif target in {"loop", "chain"}:
        steps = program_steps(configuration.get(target, {}))
    elif target == "swarm":
        steps = [step for agent in configuration.get("swarm", []) for step in program_steps(agent)]
    else:
        steps = []
    direct = False
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("Invalid scheduled step")
        if not (step.get("reasoning_harness") or step.get("decision_harness")):
            continue
        direct = True
        if entry.get("direct_text") is not True or target != configuration["target"]:
            raise ValueError("Authorize direct text for this exact scheduled target")
        if not isinstance(step.get("source"), dict) or not step["source"].get("ref"):
            raise ValueError("Scheduled direct text requires a persistent source")
        options = RunOptions.model_validate(step)
        source = options.source
        decision = options.decision
        if (
            not source.ref
            or source.kind in {"cosmic", "microphone"}
            or source.ref.startswith("folder:")
            or external_audio(source)
            or source.allow_external_audio
            or source.external
            or (
                options.reasoning
                and not options.reasoning_harness
                and remote_text(options.provider_id, options.model_id)
            )
            or (options.reasoning and "web" in options.reasoning_context)
            or (
                decision
                and decision.enabled
                and (
                    decision.fallback != "stop"
                    or (
                        not options.decision_harness
                        and remote_text(decision.provider_id, decision.model_id)
                    )
                )
            )
        ):
            raise ValueError(
                "Scheduled direct text requires a persistent source, local audio and no other external routes"
            )
        step["source"]["external"] = dict(
            kind=source.kind, ref=source.ref, text=True, memory=True, speech=True
        )
        if options.decision_harness:
            step["decision"]["allow_external_text"] = True
    if entry.get("direct_text") and not direct:
        raise ValueError("No direct models in this scheduled target")
    return configuration


def validate_entry(value):
    if set(value) - {
        "name",
        "direct_text",
        "snapshot_id",
        "snapshot_hash",
        "revision",
        "target",
        "schedule",
        "timezone",
        "window_seconds",
        "enabled",
        "overlap",
    }:
        raise ValueError("Unknown agenda fields")
    if type(value.get("direct_text", False)) is not bool:
        raise ValueError("Direct text permission must be boolean")
    if value.get("target") not in TARGETS:
        raise ValueError("Choose a run target")
    ZoneInfo(value["timezone"])
    schedule = value["schedule"]
    if schedule.get("kind") == "daily" and set(schedule) == {"kind", "time"}:
        parsed = datetime.strptime(schedule["time"], "%H:%M")
        if parsed.strftime("%H:%M") != schedule["time"]:
            raise ValueError("Use HH:MM")
    elif schedule.get("kind") == "once" and set(schedule) == {"kind", "at"}:
        if datetime.fromisoformat(schedule["at"]).tzinfo is None:
            raise ValueError("One-time schedule needs an explicit UTC offset")
    else:
        raise ValueError("Choose daily local time or an offset-qualified one-time schedule")
    window = value.get("window_seconds", 60)
    if type(window) is not int or not 10 <= window <= 3600:
        raise ValueError("Eligibility window must be 10–3600 seconds")
    if value.get("overlap", "skip") not in {"skip", "queue"}:
        raise ValueError("Choose skip or queue overlap")
    if type(value.get("enabled", False)) is not bool:
        raise ValueError("Enabled must be boolean")
    return dict(
        value,
        name=str(value.get("name", "Scheduled listening"))[:80],
        window_seconds=window,
        enabled=value.get("enabled", False),
        overlap=value.get("overlap", "skip"),
    )


class ScheduleStore:
    def __init__(self, root, clock):
        self.path = Path(root) / "programs.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        # Forward-only additive migration; the pre-migration database remains restorable.
        if self.path.exists():
            with closing(sqlite3.connect(self.path, timeout=15)) as source:
                exists = source.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='station_schema'"
                ).fetchone()
                if not exists:
                    backup = self.path.with_suffix(".pre-phase6.sqlite3")
                    if not backup.exists():
                        with closing(sqlite3.connect(backup, timeout=15)) as target:
                            source.backup(target)
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS station_schema (version INTEGER PRIMARY KEY)")
            versions = [r[0] for r in db.execute("SELECT version FROM station_schema")]
            if any(v > 1 for v in versions):
                raise ValueError("Khipu schema is newer than this runtime")
            db.execute("INSERT OR IGNORE INTO station_schema VALUES (1)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS configurations (id TEXT PRIMARY KEY, name TEXT, created REAL, revision INTEGER, sha256 TEXT, payload TEXT)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS agenda (id TEXT PRIMARY KEY, payload TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS occurrences (entry_id TEXT, scheduled_utc REAL, status TEXT, payload TEXT, PRIMARY KEY(entry_id,scheduled_utc))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS transport_state (id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT)"
            )
            db.execute("INSERT OR IGNORE INTO transport_state VALUES (1,'running')")
            db.execute(
                "CREATE TABLE IF NOT EXISTS station_actions (id TEXT PRIMARY KEY, status TEXT, payload TEXT)"
            )

            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_station_actions_status ON station_actions(status)"
            )

    @contextmanager
    def db(self):
        db = sqlite_util.connect(self.path, timeout=15, isolation_level="")
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def read_db(self):
        if not self.path.is_file():
            raise HTTPException(404, "Khipu schedule storage is missing")
        try:
            db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
            yield db
        except sqlite3.OperationalError as exc:
            status = 423 if "locked" in str(exc).lower() else 409
            raise HTTPException(status, "Khipu schedule storage is locked or unreadable") from exc
        except sqlite3.DatabaseError as exc:
            raise HTTPException(409, "Khipu schedule storage is corrupt or unsupported") from exc
        finally:
            if "db" in locals():
                db.close()

    def snapshots(self):
        with self.read_db() as db:
            return [
                dict(id=r[0], name=r[1], created_at=r[2], revision=r[3], sha256=r[4])
                for r in db.execute(
                    "SELECT id,name,created,revision,sha256 FROM configurations ORDER BY created DESC"
                )
            ]

    def snapshot(self, identifier, db=None):
        if db is None:
            with self.read_db() as connection:
                return self.snapshot(identifier, connection)
        row = db.execute("SELECT * FROM configurations WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise HTTPException(404, "Snapshot is missing or revoked")
        value = json.loads(row[5])
        if hashlib.sha256(canonical(value).encode()).hexdigest() != row[4]:
            raise HTTPException(409, "Snapshot integrity check failed")
        return dict(
            id=row[0],
            name=row[1],
            created_at=row[2],
            revision=row[3],
            sha256=row[4],
            configuration=value,
        )

    def save_snapshot(self, name, configuration):
        value = normalize(configuration)
        payload = canonical(value)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError("Name must contain 1–80 characters")
        identifier = uuid4().hex
        with self.db() as db:
            if db.execute("SELECT count(*) FROM configurations").fetchone()[0] >= 64:
                raise HTTPException(409, "Snapshot limit reached (64)")
            db.execute(
                "INSERT INTO configurations VALUES (?,?,?,?,?,?)",
                (
                    identifier,
                    name.strip(),
                    self.clock(),
                    1,
                    hashlib.sha256(payload.encode()).hexdigest(),
                    payload,
                ),
            )
        return self.snapshot(identifier)

    def edit_snapshot(self, identifier, action, name=None):
        value = self.snapshot(identifier)
        if action == "duplicate":
            return self.save_snapshot(
                name or ("Copy · " + value["name"])[:80], value["configuration"]
            )
        with self.db() as db:
            if action == "rename" and isinstance(name, str) and 1 <= len(name.strip()) <= 80:
                db.execute(
                    "UPDATE configurations SET name=? WHERE id=?", (name.strip(), identifier)
                )
            elif action == "delete":
                db.execute("DELETE FROM configurations WHERE id=?", (identifier,))
                for eid, raw in db.execute("SELECT * FROM agenda").fetchall():
                    entry = json.loads(raw)
                    if entry["snapshot_id"] == identifier:
                        entry.update(enabled=False, disabled_reason="Snapshot deleted")
                        db.execute(
                            "UPDATE agenda SET payload=? WHERE id=?", (canonical(entry), eid)
                        )
                        db.execute(
                            "UPDATE occurrences SET status='revoked' WHERE entry_id=? AND status='pending'",
                            (eid,),
                        )
            else:
                raise ValueError("Choose rename, duplicate or delete")
        return {"status": "deleted"} if action == "delete" else self.snapshot(identifier)

    def entries(self):
        with self.read_db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT payload FROM agenda")]

    def add_entry(self, value):
        entry = validate_entry(value)
        with self.db() as db:
            snapshot = self.snapshot(entry["snapshot_id"], db)
            if (
                entry.get("snapshot_hash") != snapshot["sha256"]
                or entry.get("revision") != snapshot["revision"]
            ):
                raise ValueError("Agenda must pin the exact snapshot revision and hash")
            scheduled_configuration(snapshot, entry)
            if db.execute("SELECT count(*) FROM agenda").fetchone()[0] >= 64:
                raise ValueError("Agenda limit reached (64)")
            next_time = next_occurrence(entry, self.clock())
            if next_time is None:
                raise ValueError("Choose a future occurrence")
            entry.update(
                contract="centaur/agenda-entry/v1",
                entry_revision=1,
                id=uuid4().hex,
                created_at=self.clock(),
                last_occurrence=None,
                next_occurrence=next_time[0],
                next_state=next_time[1],
            )
            db.execute("INSERT INTO agenda VALUES (?,?)", (entry["id"], canonical(entry)))
        return entry

    def receipts(self, *, limit=200, offset=0):
        with self.read_db() as db:
            return [
                dict(json.loads(raw), status=status)
                for status, raw in db.execute(
                    "SELECT status,payload FROM occurrences "
                    "ORDER BY (status='needs_review') DESC,scheduled_utc DESC,entry_id DESC "
                    "LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ]

    @staticmethod
    def occurrence_id(entry_id, scheduled_utc):
        return f"{entry_id}~{float(scheduled_utc).hex()}"

    def occurrence_index(self, *, limit=None, text="", kind="all"):
        if kind not in {"all", "schedule"}:
            return []
        rows = []
        search = text.removeprefix("schedule:")
        exact = None
        if "~" in search:
            try:
                exact = (search.rsplit("~", 1)[0], float.fromhex(search.rsplit("~", 1)[1]))
            except ValueError:
                exact = None
        with self.read_db() as db:
            retained = db.execute(
                """
                SELECT o.entry_id,o.scheduled_utc,o.status,o.payload,a.payload
                FROM occurrences o LEFT JOIN agenda a ON a.id=o.entry_id
                WHERE ((? IS NOT NULL AND o.entry_id=? AND o.scheduled_utc=?) OR
                    (? IS NULL AND instr(lower(
                        coalesce(json_extract(a.payload,'$.name'),'') || ' ' ||
                        o.entry_id || ' ' || o.status || ' ' ||
                        coalesce(json_extract(o.payload,'$.target'),'') || ' ' ||
                        coalesce(json_extract(o.payload,'$.execution_id'),'')
                    ),lower(?)) > 0))
                ORDER BY o.scheduled_utc DESC,o.entry_id DESC
                LIMIT ?
                """,
                (
                    exact[0] if exact else None,
                    exact[0] if exact else None,
                    exact[1] if exact else None,
                    exact[0] if exact else None,
                    search,
                    limit if limit is not None else -1,
                ),
            ).fetchall()
        for entry_id, scheduled_utc, status, raw, entry_raw in retained:
            receipt = dict(json.loads(raw), status=status)
            entry = json.loads(entry_raw) if entry_raw else {}
            identifier = self.occurrence_id(entry_id, scheduled_utc)
            title = entry.get("name") or f"Scheduled {receipt.get('target', 'execution')}"
            rows.append(
                dict(
                    id=identifier,
                    key=f"schedule:{identifier}",
                    kind="schedule",
                    title=title,
                    status=receipt["status"],
                    created_at=datetime.fromtimestamp(receipt["scheduled_utc"], UTC).isoformat(),
                    count=0,
                    target=receipt.get("target"),
                    execution_id=receipt.get("execution_id"),
                    counts_as_listening=False,
                )
            )
        rows.sort(key=lambda row: (row["created_at"], row["kind"], row["id"]), reverse=True)
        return rows

    def occurrence(self, identifier):
        try:
            entry_id, encoded = identifier.rsplit("~", 1)
            scheduled_utc = float.fromhex(encoded)
        except (ValueError, TypeError) as exc:
            raise HTTPException(404, "Scheduled occurrence not found") from exc
        with self.read_db() as db:
            row = db.execute(
                "SELECT status,payload FROM occurrences WHERE entry_id=? AND scheduled_utc=?",
                (entry_id, scheduled_utc),
            ).fetchone()
            entry = db.execute("SELECT payload FROM agenda WHERE id=?", (entry_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Scheduled occurrence not found")
        return dict(
            occurrence=dict(json.loads(row[1]), status=row[0]),
            agenda_entry=json.loads(entry[0]) if entry else None,
            identity=f"schedule:{identifier}",
            counts_as_listening=False,
        )

    def recover(self):
        with self.db() as db:
            db.execute("UPDATE occurrences SET status='needs_review' WHERE status='dispatching'")
            db.execute(
                "UPDATE station_actions SET status='needs_review' WHERE status IN ('running','cancelling')"
            )
            if (
                db.execute("SELECT 1 FROM occurrences WHERE status='needs_review'").fetchone()
                or db.execute(
                    "SELECT 1 FROM station_actions WHERE status='needs_review'"
                ).fetchone()
            ):
                db.execute("UPDATE transport_state SET mode='stopped'")

    def pending(self) -> int:
        """Occurrences recorded as due and not yet dispatched."""
        with self.read_db() as db:
            return db.execute("SELECT count(*) FROM occurrences WHERE status='pending'").fetchone()[
                0
            ]

    def claim_due(self, busy, *, claim=True):
        """Record what came due, and claim one pending occurrence to dispatch when Khipu is free.

        With `claim` false (a session is listening and will give way at its next boundary) a
        due occurrence is recorded as pending, as if Khipu were free, and none is claimed yet."""
        now = self.clock()
        ready = []
        with self.db() as db:
            mode = db.execute("SELECT mode FROM transport_state").fetchone()[0]
            for eid, raw in db.execute("SELECT * FROM agenda").fetchall():
                entry = json.loads(raw)
                if not entry["enabled"]:
                    continue
                # Bounded catch-up records missed windows; never replays downtime work.
                for _ in range(370):
                    due = entry["next_occurrence"]
                    if due is None or due > now:
                        break
                    pending = db.execute(
                        "SELECT count(*) FROM occurrences WHERE status='pending'"
                    ).fetchone()[0]
                    own_pending = db.execute(
                        "SELECT 1 FROM occurrences WHERE entry_id=? AND status='pending'", (eid,)
                    ).fetchone()
                    status = entry["next_state"]
                    if status == "eligible":
                        status = (
                            "missed"
                            if now > due + entry["window_seconds"]
                            else "held"
                            if mode != "running"
                            else "pending"
                            if (not busy and pending == 0)
                            or (entry["overlap"] == "queue" and not own_pending and pending < 32)
                            else "skipped_busy"
                        )
                    receipt = dict(
                        contract="centaur/agenda-occurrence/v1",
                        entry_id=eid,
                        scheduled_utc=due,
                        snapshot_hash=entry["snapshot_hash"],
                        target=entry["target"],
                        expires_at=due + entry["window_seconds"],
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO occurrences VALUES (?,?,?,?)",
                        (eid, due, status, canonical(receipt)),
                    )
                    entry["last_occurrence"] = due
                    nxt = next_occurrence(entry, due)
                    entry.update(
                        next_occurrence=nxt[0] if nxt else None, next_state=nxt[1] if nxt else None
                    )
                    if not nxt:
                        entry["enabled"] = False
                db.execute("UPDATE agenda SET payload=? WHERE id=?", (canonical(entry), eid))
            for eid, due, raw in db.execute(
                "SELECT entry_id,scheduled_utc,payload FROM occurrences WHERE status='pending' ORDER BY scheduled_utc"
            ).fetchall():
                receipt = json.loads(raw)
                if now > receipt["expires_at"] or mode == "stopped":
                    db.execute(
                        "UPDATE occurrences SET status=? WHERE entry_id=? AND scheduled_utc=?",
                        ("expired" if now > receipt["expires_at"] else "held", eid, due),
                    )
                elif not busy and claim and mode == "running" and not ready:
                    db.execute(
                        "UPDATE occurrences SET status='dispatching' WHERE entry_id=? AND scheduled_utc=? AND status='pending'",
                        (eid, due),
                    )
                    ready.append(receipt)
        return ready

    def settle(self, receipt, status, **detail):
        with self.db() as db:
            db.execute(
                "UPDATE occurrences SET status=?,payload=? WHERE entry_id=? AND scheduled_utc=?",
                (
                    status,
                    canonical(dict(receipt, **detail)),
                    receipt["entry_id"],
                    receipt["scheduled_utc"],
                ),
            )
