"""Durable public projections, composed from Akousmata's current grants."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from akousma import AkousmataStore
from akousmata_app import publication


class ResetRequired(ValueError):
    pass


class PublicJournal:
    def __init__(self, root: Path):
        self.root = root

    def read(self, *, epoch=None, after=0, limit=100, snapshot=False, at=None):
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("invalid journal bounds")
        store = AkousmataStore(self.root)
        try:
            db = store.conn
            # One transaction covers policy, source bytes and journal materialization.
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS listeningstackweb_journal_meta (singleton INTEGER PRIMARY KEY CHECK(singleton=1), epoch TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS listeningstackweb_journal (offset INTEGER PRIMARY KEY, identifier TEXT UNIQUE NOT NULL, payload TEXT NOT NULL)"
            )
            db.execute(
                "INSERT OR IGNORE INTO listeningstackweb_journal_meta VALUES (1,?)", (str(uuid4()),)
            )
            current = {}
            cursor = None
            while True:
                page = publication.public_page(store, limit=200, cursor=cursor)
                for record in page["records"]:
                    current[record["akousma_id"]] = json.dumps(
                        record, sort_keys=True, separators=(",", ":"), allow_nan=False
                    )
                cursor = page["next_cursor"]
                if cursor is None:
                    break
            previous = {
                row["identifier"]: row["payload"]
                for row in db.execute("SELECT identifier,payload FROM listeningstackweb_journal")
            }
            # Removal or revision invalidates all old replay/snapshot cursors.
            # Purge stale projections instead of replaying revoked content or IDs.
            maximum = db.execute(
                "SELECT COALESCE(MAX(offset),0) FROM listeningstackweb_journal"
            ).fetchone()[0]
            if maximum != len(previous) or any(
                current.get(key) != value for key, value in previous.items()
            ):
                db.execute("DELETE FROM listeningstackweb_journal")
                db.execute("UPDATE listeningstackweb_journal_meta SET epoch=?", (str(uuid4()),))
                previous = {}
            high = db.execute(
                "SELECT COALESCE(MAX(offset),0) FROM listeningstackweb_journal"
            ).fetchone()[0]
            for key in sorted(current):
                if key not in previous:
                    high += 1
                    db.execute(
                        "INSERT INTO listeningstackweb_journal VALUES (?,?,?)",
                        (high, key, current[key]),
                    )
            active_epoch = db.execute(
                "SELECT epoch FROM listeningstackweb_journal_meta"
            ).fetchone()[0]
            # Commit invalidation even if a caller supplied an obsolete cursor.
            if (
                (epoch is not None and epoch != active_epoch)
                or ((after or at is not None) and epoch is None)
                or after > high
                or (at is not None and (type(at) is not int or not after <= at <= high))
            ):
                db.commit()
                raise ResetRequired("journal changed or cursor has a gap; obtain a new snapshot")
            boundary = high if at is None else at
            rows = db.execute(
                "SELECT offset,payload FROM listeningstackweb_journal WHERE offset>? AND offset<=? ORDER BY offset LIMIT ?",
                (after, boundary, limit + 1),
            ).fetchall()
            values = [
                {"offset": r["offset"], "record": json.loads(r["payload"])} for r in rows[:limit]
            ]
            db.commit()
            return {
                "contract": "listeningstackweb/public-journal/v1",
                "audience": "public",
                "epoch": active_epoch,
                "offset": values[-1]["offset"] if values else after,
                "high_water_offset": boundary,
                "has_more": len(rows) > limit,
                "kind": "snapshot" if snapshot else "replay",
                "entries": values,
            }
        finally:
            store.close()
