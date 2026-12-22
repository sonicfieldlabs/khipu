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


@pytest.mark.parametrize("target", ["quick", "chain", "loop", "swarm"])
def test_separate_scheduled_direct_grant_matches_snapshot_and_only_selected_steps(store, target):
    from khipu.run_contracts import RunOptions
    from khipu.scheduling import scheduled_configuration

    pin = dict(
        role="decision",
        harness_id="codex",
        transport="codex_app_server",
        provider_id="openai",
        model_id="test",
        deployment_id="deployment",
    )
    src = dict(kind="library", ref="a" * 64, label="Example")
    step = dict(
        source=dict(
            src,
            external=dict(kind="library", ref=src["ref"], speech=True, text=True),
            allow_external_audio=True,
        ),
        decision=dict(
            enabled=True, provider_id="openai", model_id="test", allow_external_text=True
        ),
        decision_harness=pin,
        decision_effort="medium",
    )
    plan = dict(steps=[step, dict(source=src)])
    saved = store.save_snapshot(
        "Direct", dict(target=target, options=step, chain=plan, loop=plan, swarm=[plan])
    )
    assert "external" not in str(saved["configuration"])
    args = dict(target=target, snapshot_id=saved["id"], snapshot_hash=saved["sha256"], revision=1)
    with pytest.raises(ValueError, match="Authorize"):
        entry(store, **args)
    with pytest.raises(ValueError, match="boolean"):
        entry(store, **args, direct_text=1)
    e = entry(store, **args, direct_text=True)
    active = scheduled_configuration(saved, e)
    step = (
        active["options"]
        if target == "quick"
        else (active["swarm"][0] if target == "swarm" else active[target])["steps"][0]
    )
    selected = RunOptions.model_validate(step)
    assert (
        selected.source.external.ref == src["ref"]
        and selected.source.external.speech
        and selected.source.external.text
        and selected.source.external.memory
        and not selected.source.external.web
    )
    assert selected.decision.allow_external_text and not selected.source.allow_external_audio
    assert str(active).count("'external':") == 1
    assert "external" not in str(saved["configuration"])
    with pytest.raises(ValueError, match="exact"):
        scheduled_configuration(saved, dict(e, snapshot_hash="c" * 64))
    with pytest.raises(ValueError, match="exact"):
        scheduled_configuration(saved, dict(e, target="loop" if target == "quick" else "quick"))


@pytest.mark.parametrize("plan", [None, {"steps": None}, {"steps": [None]}])
def test_invalid_scheduled_swarm_steps_are_refused_before_admission(store, plan):
    saved = store.save_snapshot("Broken", dict(target="swarm", options={}, swarm=[plan]))
    with pytest.raises(ValueError, match="Invalid scheduled"):
        entry(
            store,
            target="swarm",
            snapshot_id=saved["id"],
            snapshot_hash=saved["sha256"],
            direct_text=True,
        )


@pytest.mark.parametrize("case", ["microphone", "web", "external", "audio"])
def test_scheduled_grant_cannot_authorize_additional_routes(store, case):
    step = dict(
        source=dict(kind="library", ref="b" * 64, label="Sound"),
        decision=dict(enabled=True, provider_id="google", model_id="test"),
        decision_harness=dict(
            role="decision",
            harness_id="antigravity",
            transport="antigravity_acp",
            provider_id="google",
            model_id="test",
            deployment_id="deployment",
        ),
        decision_effort="high",
    )
    if case == "microphone":
        step["source"].update(kind="microphone", ref="device")
    if case == "web":
        step.update(reasoning=True, reasoning_context="web", provider_id="local_structured")
    if case == "external":
        step.update(reasoning=True, provider_id="openai", model_id="other")
    if case == "audio":
        step["source"].update(
            audio_model=dict(provider_id="google", model_id="test", deployment_id="remote")
        )
    saved = store.save_snapshot("Other", dict(target="quick", options=step))
    with pytest.raises(ValueError, match="persistent source"):
        entry(store, snapshot_id=saved["id"], snapshot_hash=saved["sha256"], direct_text=True)
