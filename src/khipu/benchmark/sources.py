"""Read existing stores without instantiating services or recovering executions."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ..operations import now
from ..sqlite_util import revision as store_revision


@dataclass(frozen=True)
class Source:
    name: str
    path: str
    table: str
    kind: str


SOURCES = (
    Source("runs", "control/control.sqlite3", "runs", "run"),
    Source("programs", "control/programs.sqlite3", "programs", "program"),
    Source("swarms", "control/programs.sqlite3", "swarms", "swarm"),
    Source("attention", "situated/chains.sqlite3", "chains", "attention"),
    Source("discovery", "discovery/discovery.sqlite3", "runs", "discovery"),
    Source("operations", "monitoring/operations.sqlite3", "operations", "operation"),
    Source("schedule", "control/programs.sqlite3", "occurrences", "schedule"),
    Source("transport", "control/programs.sqlite3", "station_actions", "transport"),
    Source("snapshots", "history/snapshots.sqlite3", "snapshots", "snapshot"),
)
MAX_ROWS = 50_000
MAX_BYTES = 128 * 1024 * 1024
MAX_RECEIPT_BYTES = 4 * 1024 * 1024
PAGE_SIZE = 256


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def read_only(path: Path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA query_only=ON")
    return db


def scan(root: Path | None, *, max_rows=MAX_ROWS, max_bytes=MAX_BYTES, inventory=None) -> dict:
    """Keyset-page every table inside its own SQLite read transaction.

    Bounds are explicit coverage gaps, never a claim that a summary is a full
    cohort. There is no cross-store atomic snapshot and no retained content cache.
    """
    started = now()
    receipts, coverage = [], []
    used_rows = used_bytes = 0
    for source in SOURCES:
        mark = dict(
            source=source.name,
            locator=f"{source.path}#{source.table}",
            state="missing",
            total=None,
            scanned=0,
            retained=0,
            invalid=0,
            oversized=0,
            pages=0,
            cursor=0,
            high_water=None,
            has_more=False,
        )
        coverage.append(mark)
        if root is None:
            mark["state"] = "unconfigured"
            continue
        path = root / source.path
        if not path.resolve().is_relative_to(root.resolve()):
            mark["state"] = "outside_workspace"
            continue
        if not path.is_file():
            continue
        start_row, start_bytes = len(receipts), used_bytes
        stamp = store_revision(path) if inventory is not None else None
        if inventory is not None:
            cached = inventory.get(source.name)
            if (
                stamp
                and cached
                and cached[0] == stamp
                and used_rows + cached[1]["scanned"] <= max_rows
                and used_bytes + cached[2] <= max_bytes
            ):
                _, prior, size, items, _ = cached
                mark.update(prior)
                used_bytes += size
                used_rows += prior["scanned"]
                receipts.extend(items)
                continue
            inventory.pop(source.name, None)
        db = None
        try:
            db = read_only(path)
            db.execute("BEGIN")
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (source.table,)
            ).fetchone():
                mark["state"] = "missing_table"
                continue
            total, high = db.execute(
                f'SELECT count(*), max(rowid) FROM "{source.table}"'
            ).fetchone()
            mark.update(total=total, high_water=high, state="complete")
            columns = {r[1] for r in db.execute(f'PRAGMA table_info("{source.table}")')}
            # Schedule keys are composite, all other retained stores have an id.
            key_columns = (
                "entry_id, scheduled_utc, status" if source.name == "schedule" else "id, NULL, NULL"
            )
            if source.name == "transport":
                key_columns = "id, NULL, status"
            required = (
                {"payload", "entry_id", "scheduled_utc", "status"}
                if source.name == "schedule"
                else {"id", "payload"}
            )
            if source.name == "transport":
                required.add("status")
            if not required <= columns:
                raise ValueError("Unsupported columns")
            while mark["scanned"] < total:
                if used_rows >= max_rows or used_bytes >= max_bytes:
                    mark.update(state="limited", has_more=True)
                    break
                rows = db.execute(
                    f"SELECT rowid, {key_columns}, length(CAST(payload AS BLOB)), "
                    "CASE WHEN length(CAST(payload AS BLOB)) <= ? THEN payload ELSE NULL END "
                    f'FROM "{source.table}" WHERE rowid > ? AND rowid <= ? '
                    "ORDER BY rowid LIMIT ?",
                    (MAX_RECEIPT_BYTES, mark["cursor"], high, min(PAGE_SIZE, max_rows - used_rows)),
                ).fetchall()
                if not rows:
                    break
                mark["pages"] += 1
                for rowid, identifier, scheduled, status, size, raw in rows:
                    if size and size <= MAX_RECEIPT_BYTES and used_bytes + size > max_bytes:
                        mark.update(state="limited", has_more=True)
                        break
                    used_rows += 1
                    mark["scanned"] += 1
                    mark["cursor"] = rowid
                    if size and size > MAX_RECEIPT_BYTES:
                        mark["oversized"] += 1
                        continue
                    used_bytes += size or 0
                    try:
                        value = json.loads(raw)
                        if not isinstance(value, dict) or not isinstance(identifier, str):
                            raise ValueError("Invalid receipt")
                        if source.name == "schedule":
                            identifier += "~" + float(scheduled).hex()
                            value = {**value, "status": status}
                        elif value.get("id", identifier) != identifier:
                            raise ValueError("Mismatched receipt id")
                        if source.name == "transport":
                            value = {**value, "status": status}
                        payload_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
                        payload_hash = digest(payload_bytes)
                        revision = digest(
                            json.dumps(
                                [payload_hash, identifier, status], separators=(",", ":")
                            ).encode()
                        )
                        receipts.append(
                            dict(
                                key=digest(f"{source.name}:{identifier}".encode()),
                                source=source.name,
                                kind=source.kind,
                                id=identifier,
                                sha256=revision,
                                payload_sha256=payload_hash,
                                rowid=rowid,
                                payload=value,
                            )
                        )
                        mark["retained"] += 1
                    except (ValueError, TypeError, OverflowError, RecursionError):
                        mark["invalid"] += 1
                if mark["has_more"]:
                    break
            if mark["state"] == "complete" and (mark["invalid"] or mark["oversized"]):
                mark["state"] = "partial"
            if stamp and mark["state"] == "complete" and stamp == store_revision(path):
                # Save only the projection and its disclosure dependencies. Never keep a
                # raw receipt or a permission verdict, even for an unchanged database.
                from .projection import dependencies, project

                compact = []
                size = 0
                budget = 32 * 1024 * 1024 - sum(x[-1] for x in inventory.values())
                for receipt in receipts[start_row:]:
                    deps = dependencies(receipt["payload"])
                    item = {k: v for k, v in receipt.items() if k != "payload"}
                    item.update(deps=deps, projection=project(receipt, deps))
                    size += len(json.dumps(item, default=list))
                    if size > budget:
                        break
                    compact.append(item)
                else:
                    inventory[source.name] = (
                        stamp,
                        mark.copy(),
                        used_bytes - start_bytes,
                        compact,
                        size,
                    )
                    receipts[start_row:] = compact
        except (sqlite3.Error, OSError, ValueError) as exc:
            mark.update(state="unavailable", reason=type(exc).__name__)
        finally:
            if db is not None:
                db.close()
    return dict(
        receipts=receipts,
        sources=coverage,
        started_at=started,
        finished_at=now(),
        scanned_bytes=used_bytes,
        atomic_across_sources=False,
        limits=dict(rows=max_rows, bytes=max_bytes, receipt_bytes=MAX_RECEIPT_BYTES),
    )
