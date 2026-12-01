"""Polling does not reserve SQLite's writer; indexes are additive and useful."""

import sqlite3
import threading
import time

from khipu import operations
from khipu.scheduling import ScheduleStore
from khipu.transport import Transport


def test_action_poll_finishes_while_another_connection_reserves_writer(tmp_path):
    store = ScheduleStore(tmp_path, time.time)
    transport = Transport.__new__(Transport)
    transport.store = store
    finished = threading.Event()
    result = []
    with store.db() as writer:
        writer.execute("INSERT INTO station_actions VALUES ('a','running','{}')")
    with store.db():
        thread = threading.Thread(
            target=lambda: (result.extend(transport.actions()), finished.set())
        )
        thread.start()
        passed = finished.wait(1)
    thread.join(2)
    assert passed, "Read waited for the writer reservation"
    assert result == [{"status": "running"}]
    with store.read_db() as db:
        plan = str(
            db.execute(
                "EXPLAIN QUERY PLAN SELECT payload FROM station_actions WHERE status IN ('running','capturing','cancelling','needs_review')"
            ).fetchall()
        )
        assert "idx_station_actions_status" in plan


def test_receipt_reads_do_not_create_or_migrate_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path))
    assert operations.recent() == []
    assert not (tmp_path / "monitoring").exists()
    operations.save({"id": "a", "created_at": "today"})
    path = tmp_path / "monitoring/operations.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        assert operations.recent()[0]["id"] == "a"
        plan = str(
            db.execute(
                "EXPLAIN QUERY PLAN SELECT payload FROM operations ORDER BY created DESC LIMIT 120"
            ).fetchall()
        )
        assert "idx_operations_created" in plan and "TEMP B-TREE" not in plan
