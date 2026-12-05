"""Generated fixture evidence, never encrypted-volume or neural qualification."""

import io
import json
import math
import os
import sqlite3
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from jsonschema import validate

from khipu.compatibility import workspace_headers
from khipu.train.api import build_router
from khipu.train.contracts import (
    Budget,
    ExportPreview,
    FamilyRegistry,
    Idea,
    Recipe,
    Review,
    Session,
    Source,
)
from khipu.train.dsp import probe, render
from khipu.train.service import Train
from khipu.train.storage import Store, Volume, sha

KEY = "a" * 64
WS = dict(id="fixture-testing", generation="g1")


class FixtureVolume:
    def __init__(self, root):
        self.root, self.available = root, True

    def check(self, owner_root=None):
        if not self.available:
            raise HTTPException(503, "Fixture volume disconnected")
        return self.root


class Corpus:
    def __init__(self):
        self.visible = True

    def activity(self, **kwargs):
        row = dict(key=KEY, sha256="c" * 64, source="runs", kind="run", status="complete")
        return dict(rows=[row] if self.visible else [], coverage=dict(state="complete"))


@pytest.fixture
def train(tmp_path):
    root = tmp_path / "encrypted-fixture/train"
    root.mkdir(parents=True)
    owner = tmp_path / "owner/station"
    owner.mkdir(parents=True)
    return Train(Store(FixtureVolume(root), owner, WS), Corpus())


def grant(train, key=KEY, **kwargs):
    value = dict(
        key=key,
        family="family-a",
        rights_basis="Explicit generated fixture declaration",
        explore_allowed=True,
        copy_allowed=True,
    )
    value.update(kwargs)
    return train.save_source(
        Source(**value), "grant-" + sha(json.dumps(value, sort_keys=True).encode())
    )


def pcm(freq=2000, seconds=3, rate=8000):
    values = np.rint(np.sin(np.arange(rate * seconds) * 2 * math.pi * freq / rate) * 10000).astype(
        "<i2"
    )
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "NONE"))
        wav.writeframes(values.tobytes())
    return stream.getvalue()


def finish(train, attempt, seconds=30):
    """Wait for an L1 attempt's worker, then return its terminal receipt."""
    live = train.live.get(attempt["id"])
    if live:
        live["thread"].join(seconds)
    view = train.detail(attempt["id"])
    assert view["status"] not in {"running", "interrupted"}, view["status"]
    return train.store.get(view["receipt"])


def audio_grant(train, **kwargs):
    data = pcm()
    path = train.store.volume.root.parent / "intake/demo/test.wav"
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    grant(train, audio_path="demo/test.wav", audio_sha256=sha(data), origin="procedural", **kwargs)
    return data


def test_absent_mount_does_not_create_a_fallback(tmp_path):
    volume = Volume(
        tmp_path / "missing/train", uuid="u", image=tmp_path / "card/image", floors=(1 << 20,) * 3
    )
    store = Store(volume, tmp_path / "owner", WS)
    assert store.status()["state"] == "unavailable"
    with pytest.raises(HTTPException):
        store.all()
    assert not (tmp_path / "missing").exists() and not (tmp_path / "owner").exists()


def test_idempotency_restart_budget_and_no_neural_role(train):
    grant(train)
    session = train.start(
        Session(brief="Explore", sources=[KEY], budget=Budget(turns=2)), "session"
    )
    assert (
        train.start(Session(brief="Explore", sources=[KEY], budget=Budget(turns=2)), "session")[
            "id"
        ]
        == session["id"]
    )
    turn = train.dialog(session["id"], "¿Qué hay?", "turn")
    assert turn["body"]["used_turns"] == 2 and turn["body"]["state"] == "stopped"
    assert turn["body"]["dialog_bytes"] == sum(
        len(t["text"].encode()) for t in turn["body"]["turns"]
    )
    assert [r for r in train.records()["rows"] if r["kind"] == "session"][0]["id"] == turn["id"]
    assert train.dialog(session["id"], "¿Qué hay?", "turn")["id"] == turn["id"]
    with pytest.raises(HTTPException):
        train.session_state(session["id"], "active", "resume")
    with pytest.raises(HTTPException):
        train.dialog(session["id"], "different", "turn")
    before = len(train.store.all())
    with pytest.raises(HTTPException):
        train.start(Session(brief="No remote", sources=[KEY], agent="hmm-0"), "neural")
    assert len(train.store.all()) == before
    restarted = Train(train.store, train.corpus_reader)
    fresh = train.start(Session(brief="Restart", sources=[KEY]), "session2")
    with pytest.raises(HTTPException):
        restarted.dialog(fresh["id"], "Do not auto resume", "restart-turn")
    resumed = restarted.session_state(fresh["id"], "active", "user-resume")
    assert resumed["body"]["used_turns"] == 0
    assert restarted.dialog(resumed["id"], "hello", "new-turn")["body"]["used_turns"] == 2


def test_revocation_reserved_and_owner_withholding_propagate(train):
    grant(train)
    idea = train.idea(Idea(type="hypothesis", text="Fixture interpretation", sources=[KEY]), "idea")
    review = train.review(
        Review(
            target=idea["id"],
            dimension="evidential_grounding",
            operation="accept",
            rationale="Fixture human action",
            outcome_visibility="retrospective",
            prior_outcome_exposure="yes",
        ),
        "review",
    )
    preview = train.preview(ExportPreview(track="h_decision", selected=[idea["id"]]), "preview")
    assert len(preview["body"]["rows"]) == 1 and preview["body"]["is_release"] is False
    grant(train, explore_allowed=False, copy_allowed=False)
    for row in (idea, review, preview):
        with pytest.raises(HTTPException):
            train.detail(row["id"])
    assert train.records("idea")["withheld"] == 1
    grant(train)
    train.family(
        FamilyRegistry(family="family-a", reserved=True, rationale="Future heldout"), "reserve"
    )
    with pytest.raises(HTTPException):
        train.detail(idea["id"])
    assert train.corpus()["rows"] == []
    train.family(
        FamilyRegistry(family="family-a", reserved=False, rationale="Explicit exploration"),
        "unreserve",
    )
    train.corpus_reader.visible = False
    with pytest.raises(HTTPException):
        train.detail(idea["id"])


def test_private_index_has_no_payload_and_recovers_after_lost_index_write(train, monkeypatch):
    grant(train)
    original = train.store.index
    monkeypatch.setattr(
        train.store,
        "index",
        lambda row: (_ for _ in ()).throw(OSError("fixture interrupted index")),
    )
    value = Idea(type="question", text="private secret phrase fixture", sources=[KEY])
    with pytest.raises(OSError):
        train.idea(value, "lost-index")
    monkeypatch.setattr(train.store, "index", original)
    row = train.idea(value, "lost-index")
    assert row["body"]["text"] == value.text
    with train.store.writer():
        train.store.rebuild()
    path = train.store.owner_root / "train/index.sqlite3"
    assert value.text.encode() not in path.read_bytes()
    with sqlite3.connect(path) as db:
        assert [r[1] for r in db.execute("PRAGMA table_info(records)")] == [
            "id",
            "kind",
            "created_at",
        ]
    path.unlink()
    with train.store.writer():
        assert train.store.rebuild()["entries"] == 2
    train.store.volume.available = False
    with pytest.raises(HTTPException):
        train.detail(row["id"])


def test_dsp_identity_filter_modulation_and_capped_recipe(train):
    data = audio_grant(train)
    identity, measure = render(data, Recipe(recipe="l1", source=KEY))
    assert identity == data and measure["rms_delta"] == 0
    filtered, m = render(data, Recipe(recipe="l1", source=KEY, effect="lowpass", cutoff_hz=200.0))
    _, orig = probe(data)
    _, low = probe(filtered)
    assert np.sqrt(np.mean(low**2)) < np.sqrt(np.mean(orig**2)) * 0.2
    _, am = render(data, Recipe(recipe="l1", source=KEY, effect="amplitude_modulation"))
    assert am["rms_delta"] > 0
    recipe = train.recipe(
        Recipe(recipe="l1", source=KEY, effect="lowpass", cutoff_hz=200.0), "recipe"
    )
    attempt = train.cycle(recipe["id"], "start")
    receipt = finish(train, attempt)
    assert receipt["body"]["state"] == "completed" and receipt["body"]["physical_model_calls"] == 0
    assert receipt["body"]["full_listening_cycle_complete"] is False
    assert receipt["parents"][:2] == [recipe["id"], attempt["id"]]
    assert train.cycle(recipe["id"], "start")["id"] == attempt["id"]
    assert train.detail(attempt["id"])["status"] == "completed"
    unsupported = train.recipe(Recipe(recipe="l2", source=KEY), "l2")
    assert train.cycle(unsupported["id"], "l2-start")["body"]["state"] == "not_executed"
    with pytest.raises(HTTPException):
        render(data, Recipe(recipe="l1", source=KEY), lambda: True)


def test_path_escape_hash_drift_expiry_and_mixed_parents(train):
    audio_grant(train)
    with pytest.raises(HTTPException):
        grant(train, key="b" * 64, family="other", parents=[KEY])
    with pytest.raises(HTTPException):
        grant(train, key="b" * 64, audio_path="../../../outside.wav", audio_sha256="0" * 64)
    (train.store.volume.root.parent / "intake/demo/test.wav").write_bytes(pcm(3000))
    with pytest.raises(HTTPException):
        train.input_audio(train.policy()[0][KEY])
    grant(train, key="b" * 64, expires_at="2000-01-01T00:00:00+00:00")
    with pytest.raises(HTTPException):
        train.allowed(["b" * 64])


def test_train_api_refuses_before_write_and_reads_do_not_mutate(train):
    app = FastAPI()
    app.include_router(build_router({}, service=train))
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345))
    root = train.store.volume.root
    assert client.get("/api/owner/train/status").status_code == 200
    assert not (root / "workspaces").exists()
    body = Session(brief="Fixture", sources=[]).model_dump()
    path = "/api/owner/train/sessions"
    assert client.post(path, json=body).status_code == 403
    h = {
        "Origin": "http://localhost",
        "X-Khipu-Workspace": WS["id"],
        "X-Khipu-Generation": "g1",
        "Idempotency-Key": "new",
    }
    assert (
        client.post(path, json=body, headers={**h, "X-Khipu-Generation": "wrong"}).status_code
        == 409
    )
    assert (
        client.post(path, json=body, headers={**h, "Origin": "http://evil.example"}).status_code
        == 403
    )
    assert not (root / "workspaces").exists()
    assert client.post(path, json=body, headers=h).status_code == 200
    assert (
        client.post(
            path, json={**body, "arbitrary_command": "private secret"}, headers=h
        ).status_code
        == 422
    )
    assert (
        "private secret"
        not in client.post(
            path, json={**body, "arbitrary_command": "private secret"}, headers=h
        ).text
    )
    remote = TestClient(app, base_url="http://localhost", client=("192.0.2.1", 12345))
    assert remote.get("/api/owner/train/status").status_code == 403


def test_prospective_claim_cannot_erase_prior_exposure_and_previews_remain_non_trainable(train):
    grant(train)
    idea = train.idea(Idea(type="question", text="Fixture", sources=[KEY]), "idea")
    with pytest.raises(HTTPException):
        train.review(
            Review(
                target=idea["id"],
                dimension="technical_correctness",
                operation="accept",
                rationale="x",
                outcome_visibility="prospective",
                prior_outcome_exposure="yes",
            ),
            "wrong",
        )
    preview = train.preview(ExportPreview(track="o_task", selected=[idea["id"]]), "unreviewed")
    assert preview["body"]["rows"] == [] and preview["body"]["excluded"] == 1
    assert preview["body"]["trainable"] is False


def test_canonical_train_examples_validate():
    folder = Path(__file__).parents[1] / "docs/train"
    examples = list((folder / "examples").glob("*.json"))
    assert len(examples) == 14  # P9: cycle-attempt, cycle-cancel, cycle-dispatch, research-exposure
    for example in examples:
        schema = json.loads((folder / "schemas" / example.name).read_text())
        validate(json.loads(example.read_text()), schema)


def test_mount_checks_exact_image_encryption_uuid_and_space(tmp_path, monkeypatch):
    import plistlib
    import subprocess
    from types import SimpleNamespace

    root = tmp_path / "mount/train"
    root.mkdir(parents=True)
    image = tmp_path / "card/image.sparsebundle"
    image.mkdir(parents=True)
    owner = tmp_path / "owner"
    owner.mkdir()
    # Key shapes as macOS reports them for an attached encrypted sparsebundle (P9,
    # 21 Oct 2026): diskutil has no `Mounted` key; hdiutil info carries encryption.
    info = dict(
        VolumeUUID="uuid",
        MountPoint=str(root.parent),
        FilesystemType="apfs",
        DeviceNode="/dev/d5s1",
    )
    entity = {"mount-point": str(root.parent), "dev-entry": "/dev/d5s1"}
    encryption = {"image-path": str(image), "image-encrypted": True, "system-entities": [entity]}
    images = {"images": [encryption]}
    calls = []

    def response(command, **kwargs):
        calls.append(command[:2])
        assert command[:2] != ["hdiutil", "isencrypted"], "fails on an attached bundle"
        return plistlib.dumps(info if command[0] == "diskutil" else images)

    monkeypatch.setattr(subprocess, "check_output", response)
    monkeypatch.setattr(
        "khipu.train.storage.shutil.disk_usage", lambda p: SimpleNamespace(free=10 << 20)
    )
    volume = Volume(root, uuid="uuid", image=image, floors=(1 << 20,) * 3)
    # tmp_path is writable, so the detached mount point could be recreated there.
    with pytest.raises(HTTPException):
        volume.check(owner)
    real_access = os.access
    monkeypatch.setattr(
        "khipu.train.storage.os.access",
        lambda p, mode: False if Path(p) == root.parent.parent else real_access(p, mode),
    )
    assert volume.check(owner) == root
    for target, key, value in (
        (info, "VolumeUUID", "wrong"),
        (info, "MountPoint", ""),
        (info, "FilesystemType", "exfat"),
        (info, "DeviceNode", "/dev/other"),
        (encryption, "image-encrypted", False),
        (entity, "dev-entry", "/dev/other"),
        (entity, "mount-point", "/Volumes/other"),
    ):
        old = target[key]
        target[key] = value
        with pytest.raises(HTTPException):
            volume.check(owner)
        target[key] = old
    assert volume.check(owner) == root
    images["images"] = [encryption, dict(encryption)]
    with pytest.raises(HTTPException):
        volume.check(owner)
    images["images"] = []
    with pytest.raises(HTTPException):
        volume.check(owner)


def test_owner_revision_drift_requires_new_bound_permission(train):
    grant(train)
    idea = train.idea(Idea(type="question", text="Bound fixture", sources=[KEY]), "bound-idea")
    original = train.corpus_reader.activity

    def changed(**kwargs):
        v = original(**kwargs)
        v["rows"][0]["sha256"] = "d" * 64
        return v

    train.corpus_reader.activity = changed
    with pytest.raises(HTTPException):
        train.detail(idea["id"])
    grant(train, rights_basis="A new scoped fixture permission after source revision")
    with pytest.raises(HTTPException):
        train.detail(idea["id"])


def test_corrupt_record_symlink_and_writer_conflict_fail_closed(train):
    grant(train)
    row = train.idea(Idea(type="critique", text="Fixture", sources=[KEY]), "corrupt")
    path = next(train.store.root().glob("records/idea/*/*.json"))
    original = path.read_bytes()
    path.write_bytes(original + b"bad")
    with pytest.raises(HTTPException):
        train.detail(row["id"])
    path.write_bytes(original)
    with train.store.writer():
        with pytest.raises(HTTPException):
            with train.store.writer():
                pass
    path.unlink()
    path.symlink_to(train.store.owner_root / "outside")
    with pytest.raises(HTTPException):
        train.store.all()


def test_intake_exposure_is_not_assumed_and_rehashed_envelope_drift_is_refused(train):
    from khipu.benchmark.imports import canonical

    audio_grant(train)
    assert train.corpus()["rows"][-1]["exposure"] == "not_assessed"
    row = train.idea(Idea(type="question", text="Fixture", sources=[KEY]), "idea")
    root = train.store.root()
    path = next(root.glob("records/idea/*/*.json"))
    row["contract"] = "khipu/train-session/v1"
    row["id"] = sha(canonical({k: v for k, v in row.items() if k != "id"}))
    path.unlink()
    path.with_name(row["id"] + ".json").write_bytes(canonical(row))
    with pytest.raises(HTTPException, match="checksum"):
        train.records()


def test_repeated_metadata_turn_stops_without_resetting_or_dispatching(train):
    grant(train)
    session = train.start(Session(brief="Fixture stop rule", sources=[KEY]), "repeat-start")
    first = train.dialog(session["id"], "What evidence?", "repeat-first")
    final = train.dialog(first["id"], " WHAT EVIDENCE? ", "repeat-second")
    assert final["body"]["state"] == "stopped"
    assert final["body"]["stop_reason"] == "no_new_evidence"
    assert final["body"]["used_turns"] == 4 and final["body"]["used_calls"] == 0
    assert train.dialog(first["id"], " WHAT EVIDENCE? ", "repeat-second")["id"] == final["id"]
    with pytest.raises(HTTPException):
        train.dialog(final["id"], "One more question", "repeat-extra")


def test_record_capacity_refuses_publication_before_existing_reads_break(train, monkeypatch):
    from khipu.train import storage

    grant(train)
    before, size = train.store.all(with_size=True)
    monkeypatch.setattr(storage, "MAX_SCAN_BYTES", size + 1)
    with pytest.raises(HTTPException, match="byte capacity"):
        train.idea(Idea(type="question", text="No room", sources=[KEY]), "capacity")
    assert train.store.all() == before
    assert len(list(train.store.root().rglob("*.json"))) == len(before)


def test_intake_refuses_known_bytes_and_paths_leaving_their_collection(train):
    # Both were accepted before P9 (21 Oct 2026) on a real encrypted volume.
    data = audio_grant(train)
    intake = train.store.volume.root.parent / "intake"
    (intake / "demo/copy.wav").write_bytes(data)
    (intake / "other").mkdir()
    (intake / "other/tone.wav").write_bytes(pcm(freq=1000))

    def item(name, path, payload):
        return dict(
            key=sha(name.encode()),
            family="family-a",
            rights_basis="Explicit generated fixture declaration",
            explore_allowed=True,
            copy_allowed=True,
            audio_path=path,
            audio_sha256=sha(payload),
        )

    with pytest.raises(HTTPException) as exc:
        train.intake("demo", [item("copy", "demo/copy.wav", data)], "dup")
    assert exc.value.status_code == 409
    other = pcm(freq=1000)
    for path in (
        "demo/../other/tone.wav",
        "demo/./x.wav",
        "demo//x.wav",
        "/demo/x.wav",
        "demo\\x.wav",
    ):
        with pytest.raises(HTTPException) as exc:
            train.intake("demo", [item(path, path, other)], "escape")
        assert exc.value.status_code == 422
    with pytest.raises(HTTPException):
        train.save_source(Source(**item("direct", "demo/../other/tone.wav", other)), "direct")
    assert train.intake("other", [item("other", "other/tone.wav", other)], "ok")["accepted"] == 1


def long_grant(train):
    """A 10 s, 96 kHz stereo clip: the per-frame lowpass takes seconds, long enough to cancel."""
    rate = 96000
    tone = np.rint(np.sin(np.arange(rate * 10) * 2 * math.pi * 440 / rate) * 8000).astype("<i2")
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((2, 2, rate, 0, "NONE", "NONE"))
        out.writeframes(np.repeat(tone, 2).tobytes())
    data = stream.getvalue()
    path = train.store.volume.root.parent / "intake/long/clip.wav"
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    grant(train, audio_path="long/clip.wav", audio_sha256=sha(data), origin="procedural")
    return data


def wait_running(train, attempt):
    import time

    for _ in range(1000):
        if train.detail(attempt["id"])["status"] == "running":
            return
        time.sleep(0.01)
    raise AssertionError("attempt never ran")


def slow_render(data, recipe, stopped):
    """Runs until told to stop, so cancellation is tested independently of machine speed."""
    import time

    for _ in range(3000):
        if stopped():
            raise HTTPException(409, "Cycle cancelled or time allowance exhausted")
        time.sleep(0.01)
    return render(data, recipe, stopped)


def test_inflight_cancel_deadline_and_transport_stop_leave_explicit_receipts(train, monkeypatch):
    monkeypatch.setattr("khipu.train.service.render", slow_render)
    train.isolated_render = False
    long_grant(train)
    recipe = train.recipe(
        Recipe(recipe="l1", source=KEY, effect="lowpass", seconds=10.0), "long-recipe"
    )
    attempt = train.cycle(recipe["id"], "long-1")
    wait_running(train, attempt)
    with pytest.raises(HTTPException) as busy:
        train.cycle(recipe["id"], "long-2")
    assert busy.value.status_code == 409
    view = train.cancel_cycle(attempt["id"], "cancel-1")
    assert view["cancel_requested"] is True or view["status"] == "cancelled"
    receipt = finish(train, attempt)
    assert receipt["body"]["state"] == "cancelled" and receipt["body"]["outcome"] is None
    assert "Cancelled by the user" in receipt["body"]["reason"]
    assert receipt["body"]["written_bytes"] == 0
    assert not train.records("tie")["rows"]
    assert train.cancel_cycle(attempt["id"], "cancel-1")["status"] == "cancelled"

    short = train.recipe(
        Recipe(recipe="l1", source=KEY, effect="lowpass", seconds=10.0, budget=Budget(seconds=1)),
        "deadline-recipe",
    )
    timed = train.cycle(short["id"], "deadline-1")
    receipt = finish(train, timed)
    assert receipt["body"]["state"] == "cancelled"
    assert receipt["body"]["reason"].startswith("Time allowance exhausted")
    assert train.detail(timed["id"])["body"]["retry_of"] is None

    stopped = train.cycle(recipe["id"], "long-3")
    assert train.detail(stopped["id"])["body"]["retry_of"] == attempt["id"]
    wait_running(train, stopped)
    assert train.workers()
    train.transport_command("pause")
    assert train.detail(stopped["id"])["status"] == "running"
    train.transport_command("stop")
    receipt = finish(train, stopped)
    assert "Cancelled by transport stop" in receipt["body"]["reason"]
    assert not train.workers()


def test_restart_leaves_an_interrupted_attempt_that_is_reconciled_never_replayed(
    train, monkeypatch
):
    audio_grant(train)
    recipe = train.recipe(Recipe(recipe="l1", source=KEY, effect="lowpass"), "recipe")
    # The process dies after admitting the attempt: its worker never writes anything.
    monkeypatch.setattr(train, "_run", lambda *args: None)
    lost = train.cycle(recipe["id"], "lost")
    train.live[lost["id"]]["thread"].join(5)
    restarted = Train(train.store, train.corpus_reader)
    assert restarted.detail(lost["id"])["status"] == "interrupted"
    with pytest.raises(HTTPException) as refused:
        restarted.cycle(recipe["id"], "after-restart")
    assert refused.value.status_code == 409 and "reconciliation" in refused.value.detail
    # Replaying the original key starts nothing and reports the same attempt.
    assert restarted.cycle(recipe["id"], "lost")["status"] == "interrupted"
    settled = restarted.reconcile_cycle(lost["id"], "reconcile-1")
    assert settled["status"] == "failed"
    receipt = restarted.store.get(settled["receipt"])
    assert (
        "nothing was replayed" in receipt["body"]["reason"] and receipt["body"]["outcome"] is None
    )
    assert restarted.reconcile_cycle(lost["id"], "reconcile-1")["receipt"] == settled["receipt"]
    retry = restarted.cycle(recipe["id"], "retry")
    assert retry["body"]["retry_of"] == lost["id"] and lost["id"] in retry["parents"]
    assert finish(restarted, retry)["body"]["state"] == "completed"


def test_reconcile_keeps_a_requested_cancel_and_a_committed_tie(train, monkeypatch):
    audio_grant(train)
    recipe = train.recipe(Recipe(recipe="l1", source=KEY), "recipe")
    monkeypatch.setattr(train, "_run", lambda *args: None)
    lost = train.cycle(recipe["id"], "lost")
    train.live[lost["id"]]["thread"].join(5)
    train.cancel_cycle(lost["id"], "cancel")
    assert train.reconcile_cycle(lost["id"], "settle")["status"] == "cancelled"
    # A tie committed just before the process died is found and kept as the outcome.
    second = train.cycle(recipe["id"], "second")
    train.live[second["id"]]["thread"].join(5)
    tie = dict(
        sources=[KEY],
        recipe_id=recipe["id"],
        input_sha256="d" * 64,
        output_sha256="e" * 64,
        origin="procedural",
        support="measured",
        label_status="unreviewed",
        measured_rms_delta=0.0,
        supersedes=None,
    )
    with train.store.writer():
        row = train.store.append(
            "tie", tie, "second:tie", tie, sources=[KEY], parents=[recipe["id"], second["id"]]
        )
    settled = train.reconcile_cycle(second["id"], "settle-2")
    assert settled["status"] == "completed"
    assert train.store.get(settled["receipt"])["body"]["outcome"] == row["id"]


def test_isolated_renderer_matches_the_pinned_renderer_and_stops_on_cancel(train):
    import threading
    import time

    data = long_grant(train)
    recipe = Recipe(recipe="l1", source=KEY, effect="lowpass", seconds=10.0)
    live = dict(cancel=threading.Event(), reason=None)
    output, measured = train._render(data, recipe, live, time.monotonic() + 60)
    expected, measurements = render(data, recipe)
    assert output == expected and measured == measurements
    live = dict(cancel=threading.Event(), reason=None)
    train.live["probe"] = live
    timer = threading.Timer(0.3, lambda: train._signal("probe", "user"))
    timer.start()
    started = time.monotonic()
    with pytest.raises(HTTPException):
        train._render(data, recipe, live, time.monotonic() + 60)
    assert time.monotonic() - started < 5 and "process" not in live


def test_one_operation_reads_the_volume_identity_once_and_again_before_each_link(train):
    calls = []
    check = train.store.volume.check
    train.store.volume.check = lambda owner=None: calls.append(1) or check(owner)
    audio_grant(train)
    calls.clear()
    train.records()
    assert len(calls) == 1
    calls.clear()
    train.idea(Idea(type="question", text="Once per operation?", sources=[KEY]), "idea-checks")
    # Writer entry, after the lock, and right before the record is linked.
    assert len(calls) == 3
    train.store.volume.available = False
    with pytest.raises(HTTPException) as exc:
        train.records()
    assert exc.value.status_code == 503


def test_research_consultation_is_recorded_and_never_becomes_training_permission(train):
    from khipu.train.contracts import ResearchExposure

    grant(train)

    def accepted(text, key, supersedes=None):
        idea = train.idea(
            Idea(type="question", text=text, sources=[KEY], supersedes=supersedes), key
        )
        train.review(
            Review(
                target=idea["id"],
                dimension="evidential_grounding",
                operation="accept",
                rationale="Reviewed fixture",
                outcome_visibility="retrospective",
                prior_outcome_exposure="yes",
            ),
            key + "-review",
        )
        return idea

    plain = accepted("Plain question", "plain")
    consulted = accepted("Question asked with a lexicon entry open", "consulted")
    reference = dict(
        kind="sonicfield",
        reference="sfref:" + "f" * 64,
        title="Sensory Dissonance",
        content_sha256="e" * 64,
    )
    exposure = train.research_exposure(
        ResearchExposure(target=consulted["id"], references=[reference]), "exposure"
    )
    assert exposure["body"]["training_permission"] == "not_granted"
    assert exposure["parents"] == [consulted["id"]] and exposure["sources"] == [KEY]
    revision = accepted("A revision of the consulted question", "revision", consulted["id"])
    preview = train.preview(
        ExportPreview(track="o_task", selected=[plain["id"], consulted["id"], revision["id"]]),
        "preview",
    )
    assert [r["record_id"] for r in preview["body"]["rows"]] == [plain["id"]]
    assert preview["body"]["excluded"] == 2
    assert any("research consulted" in gap for gap in preview["body"]["gaps"])
    with pytest.raises(HTTPException):
        train.research_exposure(
            ResearchExposure(target=exposure["id"], references=[reference]), "nested"
        )
    with pytest.raises(ValueError):
        ResearchExposure(
            target=consulted["id"], references=[reference], training_permission="granted"
        )


MOSS_IDENTITY = dict(
    origin="http://oida.test",
    model_id="MOSS-Audio-4B-Instruct",
    model_selector="local:fixture",
    profile="mac-mps",
    oida_pid=1,
    loaded=True,
    available_memory=1 << 34,
)


class OidaResponse:
    def __init__(self, privacy="incognito", status=200):
        self.status_code = status
        self.privacy = privacy

    def json(self):
        return dict(
            listening_event=dict(
                id="evt_fixture",
                privacy_mode=self.privacy,
                aggregate=dict(title="A steady tone", short_summary="Model narrative"),
                segment=dict(metadata=dict(dsp=dict(features=dict(rmsDbfs=-12.0)))),
            )
        )


def l3(train, monkeypatch, post, key="l3"):
    monkeypatch.setattr(train, "moss", lambda: MOSS_IDENTITY)
    monkeypatch.setattr(
        train,
        "_request_listening",
        lambda origin, request, headers, deadline: post(
            origin.rstrip("/") + "/listen-event",
            json=request,
            timeout=deadline - __import__("time").monotonic(),
        ),
    )
    recipe = train.recipe(Recipe(recipe="l3", source=KEY), "recipe-" + key)
    return recipe, train.cycle(recipe["id"], key)


def test_l3_dispatch_precedes_the_call_and_the_account_stays_on_the_volume(train, monkeypatch):
    audio_grant(train)
    sent = []

    def post(url, json, timeout):
        assert any(r["kind"] == "cycle-dispatch" for r in train.store.all())
        sent.append((url, json))
        return OidaResponse()

    recipe, attempt = l3(train, monkeypatch, post)
    receipt = finish(train, attempt)
    body = receipt["body"]
    assert body["state"] == "completed" and body["physical_model_calls"] == 1
    assert body["full_listening_cycle_complete"] is True
    ((url, request),) = sent
    assert url == "http://oida.test/listen-event"
    assert request["privacy_mode"] == "incognito" and request["raw_audio_policy"] == "not_stored"
    assert request["path"].endswith("/intake/demo/test.wav")
    tie = train.store.get(body["outcome"])
    assert tie["body"]["origin"] == "model_generated" and tie["body"]["support"] == "interpreted"
    blob = tie["body"]["output_sha256"]
    account = json.loads((train.store.root() / "objects" / blob[:2] / blob).read_bytes())
    assert account["event_id"] == "evt_fixture" and account["model_id"] == "MOSS-Audio-4B-Instruct"
    again = finish(train, train.cycle(recipe["id"], "l3-again"))
    assert tie["id"] in train.store.get(again["body"]["outcome"])["parents"]
    assert not list(train.store.owner_root.rglob("*.json"))


def test_l3_cancel_after_dispatch_discards_and_counts_the_call(train, monkeypatch):
    audio_grant(train)
    holder = {}

    def post(url, json, timeout):
        train.cancel_cycle(holder["attempt"], "cancel-l3")
        return OidaResponse()

    monkeypatch.setattr(train, "moss", lambda: MOSS_IDENTITY)
    monkeypatch.setattr(
        train,
        "_request_listening",
        lambda origin, request, headers, deadline: post(
            origin.rstrip("/") + "/listen-event",
            json=request,
            timeout=deadline - __import__("time").monotonic(),
        ),
    )
    recipe = train.recipe(Recipe(recipe="l3", source=KEY), "recipe-cancel")
    original = train._listen

    def listen(attempt, *args):
        holder["attempt"] = attempt["id"]
        return original(attempt, *args)

    monkeypatch.setattr(train, "_listen", listen)
    receipt = finish(train, train.cycle(recipe["id"], "l3-cancel"))
    assert receipt["body"]["state"] == "cancelled" and receipt["body"]["outcome"] is None
    assert receipt["body"]["physical_model_calls"] == 1
    assert "discarded" in receipt["body"]["reason"]
    assert not train.records("tie")["rows"]


def test_l3_timeout_is_unknown_and_holds_the_next_call(train, monkeypatch):
    import httpx

    audio_grant(train)

    def post(url, json, timeout):
        raise httpx.ReadTimeout("no answer")

    recipe, attempt = l3(train, monkeypatch, post)
    receipt = finish(train, attempt)
    assert receipt["body"]["state"] == "unknown" and receipt["body"]["physical_model_calls"] == 1
    with pytest.raises(HTTPException) as held:
        train.cycle(recipe["id"], "l3-next")
    assert held.value.status_code == 409 and "unknown outcome" in held.value.detail


def test_l3_restart_after_dispatch_reconciles_as_unknown_never_redispatched(train, monkeypatch):
    audio_grant(train)
    monkeypatch.setattr(train, "moss", lambda: MOSS_IDENTITY)
    monkeypatch.setattr(train, "_listen", lambda *args: None)
    recipe = train.recipe(Recipe(recipe="l3", source=KEY), "recipe-lost")
    lost = train.cycle(recipe["id"], "l3-lost")
    train.live[lost["id"]]["thread"].join(5)
    dispatch = dict(
        attempt_id=lost["id"],
        owner="oida",
        route="/listen-event",
        model_id="MOSS-Audio-4B-Instruct",
        owner_profile="mac-mps",
        request_sha256="d" * 64,
    )
    with train.store.writer():
        train.store.append(
            "cycle-dispatch",
            dispatch,
            "l3-lost:dispatch",
            dict(attempt=lost["id"]),
            sources=[KEY],
            parents=[lost["id"]],
        )
    restarted = Train(train.store, train.corpus_reader)
    monkeypatch.setattr(restarted, "moss", lambda: MOSS_IDENTITY)
    monkeypatch.setattr("httpx.post", lambda *a, **k: pytest.fail("no call may be replayed"))
    assert restarted.detail(lost["id"])["status"] == "interrupted"
    settled = restarted.reconcile_cycle(lost["id"], "settle")
    receipt = restarted.store.get(settled["receipt"])
    assert settled["status"] == "unknown" and receipt["body"]["physical_model_calls"] == 1
    with pytest.raises(HTTPException) as held:
        restarted.cycle(recipe["id"], "l3-after")
    assert held.value.status_code == 409


def test_l3_unavailable_listener_and_a_non_incognito_answer_are_refused(train, monkeypatch):
    audio_grant(train)
    status = train.status()
    role = next(r for r in status["roles"] if r["id"] == "moss-instruct")
    assert role["available"] is False and "Oida is not configured" in role["reason"]
    assert next(r for r in status["recipes"] if r["id"] == "l3")["available"] is False
    recipe = train.recipe(Recipe(recipe="l3", source=KEY), "recipe-off")
    with pytest.raises(HTTPException) as off:
        train.cycle(recipe["id"], "l3-off")
    assert off.value.status_code == 503
    _, attempt = l3(
        train, monkeypatch, lambda *a, **k: OidaResponse(privacy="session"), key="l3-leak"
    )
    receipt = finish(train, attempt)
    assert receipt["body"]["state"] == "failed" and "incognito" in receipt["body"]["reason"]
    assert (
        next(r for r in train.status()["roles"] if r["id"] == "moss-instruct")["available"] is True
    )


def test_a_stale_snapshot_never_shows_a_finished_attempt_as_interrupted(train):
    audio_grant(train)
    recipe = train.recipe(Recipe(recipe="l1", source=KEY), "recipe")
    attempt = train.cycle(recipe["id"], "start")
    stale = train._ledger()
    finish(train, attempt)
    if attempt["id"] in stale["receipts"]:
        stale["receipts"].pop(attempt["id"])
    view = train.attempt_view(attempt, stale)
    assert view["status"] == "completed" and view["receipt"]


@pytest.mark.parametrize("limit", ["records", "bytes"])
def test_attempt_reserves_terminal_capacity_before_unrelated_writes(train, monkeypatch, limit):
    import threading

    from khipu.train import storage

    audio_grant(train)
    recipe = train.recipe(Recipe(recipe="l1", source=KEY), "recipe")
    ready, release = threading.Event(), threading.Event()
    original = train._run

    def delayed(*args):
        ready.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(train, "_run", delayed)
    if limit == "records":
        monkeypatch.setattr(storage, "MAX_RECORDS", 7)
    else:
        monkeypatch.setattr(
            storage,
            "MAX_SCAN_BYTES",
            train.store.all(with_size=True)[1] + 4 * storage.MAX_RECORD_BYTES + 2048,
        )
    attempt = train.cycle(recipe["id"], "start")
    assert ready.wait(5)
    try:
        with pytest.raises(HTTPException, match="capacity"):
            train.idea(Idea(type="question", text="x" * 4000, sources=[KEY]), "extra")
    finally:
        release.set()
    assert finish(train, attempt)["body"]["state"] == "completed"
    with pytest.raises(HTTPException, match="capacity"):
        train.cycle(recipe["id"], "too-full")


def test_listening_transport_has_a_total_deadline_and_bounded_response(train, monkeypatch):
    import asyncio
    import time

    import httpx

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"x" * 64
            await asyncio.sleep(5)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=Body())), **kw
        ),
    )
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        train._request_listening("http://oida.test", {}, {}, started + 0.02)
    assert time.monotonic() - started < 1
    monkeypatch.setattr("khipu.train.service.MAX_LISTEN_RESPONSE_BYTES", 32)
    with pytest.raises(httpx.ReadError, match="byte allowance"):
        train._request_listening("http://oida.test", {}, {}, time.monotonic() + 5)


def test_legacy_full_store_can_cancel_and_settle_after_source_withdrawal(train, monkeypatch):
    from khipu.train import storage

    audio_grant(train)
    recipe = train.recipe(Recipe(recipe="l1", source=KEY), "recipe")
    monkeypatch.setattr(train, "_run", lambda *args: None)
    attempt = train.cycle(recipe["id"], "lost")
    train.live[attempt["id"]]["thread"].join(5)
    grant(
        train,
        audio_path="demo/test.wav",
        audio_sha256=sha(pcm()),
        origin="procedural",
        explore_allowed=False,
    )
    rows, size = train.store.all(with_size=True)
    monkeypatch.setattr(storage, "MAX_RECORDS", len(rows))
    monkeypatch.setattr(storage, "MAX_SCAN_BYTES", size)
    restarted = Train(train.store, train.corpus_reader)
    assert restarted.status()["recovery"][0]["id"] == attempt["id"]
    cancel = restarted.cancel_cycle(attempt["id"], "cancel")
    assert cancel["content_state"] == "withheld" and "body" not in cancel
    settled = restarted.reconcile_cycle(attempt["id"], "settle")
    assert settled["status"] == "cancelled" and settled["content_state"] == "withheld"
    assert set(settled) == {"id", "kind", "status", "receipt", "cancel_requested", "content_state"}
    assert restarted.reconcile_cycle(attempt["id"], "settle") == settled
    assert restarted.status()["recovery"] == []
    with pytest.raises(HTTPException) as withheld:
        restarted.detail(attempt["id"])
    assert withheld.value.status_code == 403
    with pytest.raises(HTTPException, match="capacity"):
        restarted.idea(Idea(type="question", text="No new admission", sources=[]), "new")


@pytest.mark.parametrize("error", ["ReadError", "RemoteProtocolError", "ReadTimeout"])
def test_l3_transport_loss_has_unknown_outcome(train, monkeypatch, error):
    import httpx

    audio_grant(train)

    def post(*args, **kwargs):
        raise getattr(httpx, error)("response lost after dispatch")

    recipe, attempt = l3(train, monkeypatch, post)
    assert finish(train, attempt)["body"]["state"] == "unknown"
    with pytest.raises(HTTPException, match="unknown outcome"):
        train.cycle(recipe["id"], "again")


@pytest.mark.parametrize("stop", ["cancel", "deadline", "bytes"])
def test_l3_rechecks_limits_at_commit(train, monkeypatch, stop):
    import time

    audio_grant(train)
    original = train._with_writer

    def contention(action, *args, **kwargs):
        if action.__name__ == "commit":
            live = next(iter(train.live.values()))
            if stop == "cancel":
                live["cancel"].set()
            elif stop == "deadline":
                monkeypatch.setattr(
                    "khipu.train.service.time.monotonic", lambda: time.perf_counter() + 1000
                )
        return original(action, *args, **kwargs)

    monkeypatch.setattr(train, "_with_writer", contention)
    monkeypatch.setattr(train, "moss", lambda: MOSS_IDENTITY)
    response = OidaResponse()
    if stop == "bytes":
        response.json = lambda: {
            "listening_event": {
                "privacy_mode": "incognito",
                "aggregate": {"detailed_summary": "x" * 2048},
            }
        }
    monkeypatch.setattr(train, "_request_listening", lambda *a: response)
    recipe = train.recipe(Recipe(recipe="l3", source=KEY, budget=Budget(bytes=1024)), "recipe")
    receipt = finish(train, train.cycle(recipe["id"], "start"))
    assert receipt["body"]["state"] in {"failed", "cancelled"}
    assert receipt["body"]["outcome"] is None
    assert not train.store.all("tie")


def test_l3_checks_owner_binding_before_dispatch_and_sends_headers(train, monkeypatch):
    import time

    import httpx

    audio_grant(train)
    monkeypatch.setattr(train, "moss", lambda: MOSS_IDENTITY)

    def refused(*a):
        raise HTTPException(409, "Wrong workspace")

    monkeypatch.setattr("khipu.owner_binding.admission_headers", refused)
    recipe = train.recipe(Recipe(recipe="l3", source=KEY), "recipe")
    receipt = finish(train, train.cycle(recipe["id"], "wrong"))
    assert receipt["body"]["physical_model_calls"] == 0
    assert not train.store.all("cycle-dispatch")

    headers = workspace_headers(WS["id"], WS["generation"], "bound")
    seen = []

    def handle(request):
        seen.append(request)
        assert all(request.headers[k] == v for k, v in headers.items())
        return httpx.Response(200, json=OidaResponse().json())

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    monkeypatch.setattr("khipu.owner_binding.admission_headers", lambda *a: headers)
    receipt = finish(train, train.cycle(recipe["id"], "bound"))
    assert receipt["body"]["state"] == "completed" and len(seen) == 1
    with pytest.raises(TimeoutError):
        train._request_listening("http://oida.test", {}, headers, time.monotonic() - 1)


def test_deep_shared_lineage_is_checked_once_per_read_and_cycles_fail_closed(train, monkeypatch):
    rows = [
        dict(id=f"{i:064x}", parents=[f"{i - 1:064x}"] if i else [], sources=[], source_bindings={})
        for i in range(1500)
    ]
    monkeypatch.setattr(train, "_rows", lambda: rows)
    visits = []
    monkeypatch.setattr(train, "allowed", lambda keys: visits.append(keys) or {})
    with train.one_read():
        for row in reversed(rows):
            train.visible(row)
    assert len(visits) == 1500
    train.visible(rows[-1])
    assert len(visits) == 3000
    rows[0]["parents"] = [rows[-1]["id"]]
    with pytest.raises(HTTPException, match="lineage contains a cycle"):
        train.visible(rows[-1])


def test_slow_intake_does_not_block_the_asgi_event_loop(train, monkeypatch):
    import asyncio
    import threading

    import httpx

    entered, release = threading.Event(), threading.Event()

    def intake(*args):
        entered.set()
        assert release.wait(5)
        return {"accepted": 0}

    monkeypatch.setattr(train, "intake", intake)
    app = FastAPI()
    app.include_router(build_router({}, service=train))

    @app.get("/health")
    async def health():
        return {"ready": True}

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            task = asyncio.create_task(
                client.post(
                    "/api/owner/train/intake",
                    json={"collection": "demo", "assets": []},
                    headers={
                        "origin": "http://localhost",
                        "idempotency-key": "slow",
                        **workspace_headers(WS["id"], WS["generation"]),
                    },
                )
            )
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                assert (await asyncio.wait_for(client.get("/health"), 0.5)).json() == {
                    "ready": True
                }
            finally:
                release.set()
            assert (await task).status_code == 200

    asyncio.run(exercise())
