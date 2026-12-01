import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from khipu.scheduling import ScheduleStore, canonical, next_occurrence, normalize


def stamp(value):
    return datetime.fromisoformat(value).timestamp()


@pytest.fixture
def store(tmp_path):
    clock = [stamp("2026-09-12T12:00:00+00:00")]
    result = ScheduleStore(tmp_path, lambda: clock[0])
    result.test_clock = clock
    return result


def snapshot(store):
    return store.save_snapshot(
        "Test", {"target": "quick", "options": {"source": {"kind": "library", "ref": "a" * 64}}}
    )


def entry(store, **changes):
    saved = snapshot(store)
    value = dict(
        name="Test",
        snapshot_id=saved["id"],
        snapshot_hash=saved["sha256"],
        revision=1,
        target="quick",
        schedule={"kind": "once", "at": "2026-09-12T12:01:00+00:00"},
        timezone="America/Bogota",
        window_seconds=60,
        enabled=True,
    )
    return store.add_entry(dict(value, **changes))


def test_snapshot_immutable_canonical_privacy_and_dependent_revocation(store):
    saved = store.save_snapshot(
        "Draft",
        {
            "target": "quick",
            "options": {
                "source": {"kind": "microphone", "ref": "live-session", "permission_ref": "grant"},
                "playback_enabled": True,
                "credentials": {"password": "secret"},
            },
        },
    )
    assert saved["configuration"]["options"] == {"source": {"kind": "microphone", "ref": ""}}
    assert saved["sha256"] == hashlib.sha256(canonical(saved["configuration"]).encode()).hexdigest()
    renamed = store.edit_snapshot(saved["id"], "rename", "Renamed")
    assert renamed["sha256"] == saved["sha256"] and renamed["revision"] == 1
    copy = store.edit_snapshot(saved["id"], "duplicate")
    assert copy["id"] != saved["id"] and copy["sha256"] == saved["sha256"]
    e = entry(store)
    store.edit_snapshot(e["snapshot_id"], "delete")
    assert not store.entries()[0]["enabled"]
    with pytest.raises(ValueError):
        normalize({"target": "quick", "options": {}, "unknown": True})


def test_snapshot_payload_limit_and_hash_tampering(store):
    with pytest.raises(ValueError):
        store.save_snapshot("Huge", {"target": "quick", "options": {"text": "x" * 600000}})
    saved = snapshot(store)
    with store.db() as db:
        db.execute("UPDATE configurations SET payload='{}' WHERE id=?", (saved["id"],))
    with pytest.raises(Exception, match="integrity"):
        store.snapshot(saved["id"])


def test_dst_gap_and_first_fold_only():
    gap = dict(timezone="America/New_York", schedule={"kind": "daily", "time": "02:30"})
    due, state = next_occurrence(gap, stamp("2026-03-08T05:00:00+00:00"))
    assert state == "skipped_dst_gap"
    fold = dict(timezone="America/New_York", schedule={"kind": "daily", "time": "01:30"})
    first, state = next_occurrence(fold, stamp("2026-11-01T04:00:00+00:00"))
    assert first == stamp("2026-11-01T05:30:00+00:00") and state == "eligible"
    following, _ = next_occurrence(fold, first)
    assert following == stamp("2026-11-02T06:30:00+00:00")


def test_concurrent_claims_and_restart_never_replay(store):
    entry(store)
    store.test_clock[0] += 60
    with ThreadPoolExecutor(2) as pool:
        claimed = list(pool.map(lambda _: store.claim_due(False), range(2)))
    assert sum(map(len, claimed)) == 1
    store.recover()
    assert store.receipts()[0]["status"] == "needs_review"
    assert not store.claim_due(False)
    with store.db() as db:
        assert db.execute("SELECT mode FROM transport_state").fetchone()[0] == "stopped"


def test_queue_expiry_stop_and_downtime(store):
    entry(store, overlap="queue")
    store.test_clock[0] += 60
    assert not store.claim_due(True)
    assert store.receipts()[0]["status"] == "pending"
    store.test_clock[0] += 61
    assert not store.claim_due(False)
    assert store.receipts()[0]["status"] == "expired"
    # A stopped Central cannot be restarted by an occurrence.
    store.test_clock[0] = stamp("2026-09-12T12:00:00+00:00")
    entry(store)
    with store.db() as db:
        db.execute("UPDATE transport_state SET mode='stopped'")
    store.test_clock[0] += 60
    assert not store.claim_due(False)
    assert "held" in {r["status"] for r in store.receipts()}


def test_skips_busy_and_missed_windows_and_preserves_timezone(store):
    entry(store)
    store.test_clock[0] += 60
    assert not store.claim_due(True)
    assert store.receipts()[0]["status"] == "skipped_busy"
    assert store.entries()[0]["timezone"] == "America/Bogota"
    store.test_clock[0] -= 60
    entry(store)
    store.test_clock[0] += 1000
    assert not store.claim_due(False)
    assert "missed" in {r["status"] for r in store.receipts()}
    store.test_clock[0] -= 1000  # Backward host-clock jump cannot reclaim a prior occurrence.
    assert not store.claim_due(False)


def test_forward_migration_backup_can_restore_previous_tables(tmp_path):
    path = tmp_path / "programs.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE programs (id TEXT)")
        db.execute("INSERT INTO programs VALUES ('retained')")
    ScheduleStore(tmp_path, lambda: 0)
    with sqlite3.connect(path.with_suffix(".pre-phase6.sqlite3")) as db:
        assert db.execute("SELECT * FROM programs").fetchall() == [("retained",)]
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='agenda'").fetchone()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM programs").fetchall() == [("retained",)]


def test_queue_global_cap_and_default_overlap_have_one_winner(store):
    for _ in range(34):
        entry(store, overlap="queue")
    store.test_clock[0] += 60
    assert store.claim_due(True) == []
    receipts = store.receipts()
    assert sum(r["status"] == "pending" for r in receipts) == 32
    assert sum(r["status"] == "skipped_busy" for r in receipts) == 2
    assert len(store.claim_due(False)) == 1


def test_snapshot_cap_is_enforced_under_transactions(store):
    for _ in range(64):
        snapshot(store)
    with pytest.raises(Exception, match="limit reached"):
        snapshot(store)
