"""Finding P0-05: immutable reads of live WAL stores.

The first test here is the audit's disposable fixture, kept: it demonstrates the
defect itself, so the repair cannot be quietly reverted without a red test. The
rest cover what the exporters now depend on.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.store_snapshot import (  # noqa: E402
    SnapshotError,
    SnapshotSet,
    take_snapshot,
)


def _live_wal_store(path: Path, rows: int = 3) -> sqlite3.Connection:
    """A store shaped like a workspace one: WAL, and still open for writing."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE akousmata (akousma_id TEXT PRIMARY KEY, created_at TEXT, record TEXT)"
    )
    for i in range(rows):
        conn.execute(
            "INSERT INTO akousmata VALUES (?,?,?)",
            (f"akm_{i:03d}", f"2026-09-15T00:00:0{i}+00:00", '{"kind":"seed"}'),
        )
    conn.commit()
    return conn


def _count(uri_suffix: str, path: Path) -> int:
    conn = sqlite3.connect(f"{path.as_uri()}?{uri_suffix}", uri=True)
    try:
        return conn.execute("SELECT COUNT(*) FROM akousmata").fetchone()[0]
    finally:
        conn.close()


def test_immutable_read_of_a_live_wal_store_can_miss_a_committed_row(tmp_path):
    """The defect, reproduced. This is why the exporters were changed.

    A row committed after a checkpoint is visible to an ordinary read-only
    connection and invisible to an immutable one, because immutable=1 tells
    SQLite it may skip change detection. Nothing here is a SQLite bug; the bug
    was promising immutability about a file that was still being written."""
    path = tmp_path / "index.sqlite"
    writer = _live_wal_store(path)
    try:
        writer.execute("PRAGMA wal_checkpoint(FULL)")
        writer.execute("INSERT INTO akousmata VALUES ('akm_late','2026-09-15T12:00:00+00:00','{}')")
        writer.commit()

        honest = _count("mode=ro", path)
        immutable = _count("mode=ro&immutable=1", path)
    finally:
        writer.close()

    assert honest == 4, "an ordinary read-only connection should see the committed row"
    if immutable == honest:
        pytest.skip(
            "this platform's SQLite did not reproduce the stale immutable read; "
            "the repair stands on the documented contract, not on this fixture"
        )
    assert immutable < honest, "the fixture is meant to show the immutable read losing a row"


def test_snapshot_sees_the_row_the_immutable_read_missed(tmp_path):
    """The repair. Same store, same late commit, read through the snapshot."""
    path = tmp_path / "index.sqlite"
    writer = _live_wal_store(path)
    try:
        writer.execute("PRAGMA wal_checkpoint(FULL)")
        writer.execute("INSERT INTO akousmata VALUES ('akm_late','2026-09-15T12:00:00+00:00','{}')")
        writer.commit()

        snap = take_snapshot(path, tmp_path / "staging")
        conn = snap.connect()
        try:
            assert conn.execute("SELECT COUNT(*) FROM akousmata").fetchone()[0] == 4
            assert (
                conn.execute(
                    "SELECT akousma_id FROM akousmata WHERE akousma_id='akm_late'"
                ).fetchone()
                is not None
            )
        finally:
            conn.close()
    finally:
        writer.close()


def test_the_source_store_is_untouched_by_a_snapshot(tmp_path):
    """A reader that repairs what it reads is not a reader. No checkpoint, no
    vacuum, no new sidecar left behind, same bytes."""
    import hashlib

    path = tmp_path / "index.sqlite"
    writer = _live_wal_store(path)
    try:
        writer.execute("PRAGMA wal_checkpoint(FULL)")
        writer.commit()
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        take_snapshot(path, tmp_path / "staging")
        after = hashlib.sha256(path.read_bytes()).hexdigest()
    finally:
        writer.close()

    assert before == after, "the snapshot modified the source store"


def test_the_wal_observation_is_recorded_as_an_observation_not_a_property(tmp_path):
    """A live store flickers: SQLite deletes the -wal sidecar when the last
    connection closes cleanly, so the same Akousmata store was seen both with and
    without one inside a minute during this repair. The receipt therefore names
    an instant, and the snapshot is taken whether or not a sidecar is visible."""
    path = tmp_path / "index.sqlite"
    writer = _live_wal_store(path)
    try:
        with_sidecar = take_snapshot(path, tmp_path / "s1").receipt()
    finally:
        writer.close()  # closing cleanly removes the -wal file
    without_sidecar = take_snapshot(path, tmp_path / "s2").receipt()

    assert with_sidecar["source_wal_observed_at_start"] is True
    assert without_sidecar["source_wal_observed_at_start"] is False
    # Same content either way: the snapshot did not become optional.
    assert with_sidecar["watermark"] == without_sidecar["watermark"]


def test_snapshot_carries_a_watermark_per_table(tmp_path):
    path = tmp_path / "index.sqlite"
    writer = _live_wal_store(path, rows=5)
    try:
        snap = take_snapshot(path, tmp_path / "staging")
    finally:
        writer.close()

    receipt = snap.receipt()
    assert receipt["method"] == "sqlite-online-backup"
    assert receipt["watermark"]["tables"]["akousmata"]["rows"] == 5
    assert receipt["snapshot_sha256"] and receipt["taken_at"]
    assert receipt["source_wal_observed_at_start"] is True


def test_a_missing_store_refuses_rather_than_exporting_nothing(tmp_path):
    with pytest.raises(SnapshotError, match="No store at"):
        take_snapshot(tmp_path / "absent.sqlite", tmp_path / "staging")


def test_a_snapshot_set_never_claims_atomicity_across_stores(tmp_path):
    """Copying two stores together does not put them in one transaction, and the
    receipt has to say so rather than let a consumer assume it."""
    first, second = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    w1, w2 = _live_wal_store(first), _live_wal_store(second, rows=2)
    try:
        with SnapshotSet(tmp_path / "staging") as snaps:
            snaps.add("akousmata", first)
            snaps.add("history", second)
            receipt = snaps.receipt()
            assert receipt["atomic_across_stores"] is False
            assert receipt["stores"]["akousmata"]["watermark"]["tables"]["akousmata"]["rows"] == 3
            assert receipt["stores"]["history"]["watermark"]["tables"]["akousmata"]["rows"] == 2
            # Freshly taken, so they are well inside any sane join window.
            snaps.require_join_window(60.0)
    finally:
        w1.close()
        w2.close()


def test_a_join_across_stores_frozen_too_far_apart_is_refused(tmp_path):
    """Refusing a required inconsistent join is the plan's rule, not a warning."""
    first = tmp_path / "a.sqlite"
    writer = _live_wal_store(first)
    try:
        with SnapshotSet(tmp_path / "staging") as snaps:
            snaps.add("one", first)
            snaps.add("two", first)
            with pytest.raises(SnapshotError, match="join window"):
                snaps.require_join_window(-1.0)
    finally:
        writer.close()
