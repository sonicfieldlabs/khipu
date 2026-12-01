"""Interrupted publication recovery, protected objects, and independent-store restore."""

import base64
import io
import json
import sqlite3
import wave
from pathlib import Path

import pytest
from fastapi import HTTPException

from khipu.benchmark.datasets import Crop, Datasets, Upload
from khipu.benchmark.storage import RepairPublications, preview_repair, repair, report
from khipu.workspace_maintenance import (
    restore_workspace,
    snapshot_workspace,
    storage_report,
    verify_bundle,
)


def upload():
    raw = io.BytesIO()
    with wave.open(raw, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0\0" * 800)
    return Upload(
        name="fixture",
        content_base64=base64.b64encode(raw.getvalue()).decode(),
        source="generated fixture",
        rights="generated_fixture",
        rights_note="Test only",
    )


def test_failed_metadata_publication_is_recoverable_and_idempotent(tmp_path, monkeypatch):
    datasets = Datasets(tmp_path, {"id": "fixture"})
    original_save = datasets.store.save

    def fail(kind, *args):
        if kind == "audio_assets":
            raise OSError("fixture interrupted metadata write")
        return original_save(kind, *args)

    monkeypatch.setattr(datasets.store, "save", fail)
    with pytest.raises(OSError):
        datasets.upload(upload())
    state = report(datasets)
    assert state["plan"]["publications"][0]["state"] == "metadata_pending"
    assert state["plan"]["blobs"][0]["cleanup_eligible"] is False
    identifier = state["plan"]["publications"][0]["id"]
    request = RepairPublications(publication_ids=[identifier])
    preview = preview_repair(datasets, request)
    request.expected = preview["sha256"]
    monkeypatch.setattr(datasets.store, "save", original_save)
    first = repair(datasets, request)
    assert first["asset_ids"] == repair(datasets, request)["asset_ids"]
    assert report(datasets)["plan"]["publications"][0]["state"] == "complete"
    assert datasets.upload(upload())["id"] == first["asset_ids"][0]


def test_blob_failure_leaves_intent_and_retry_finishes(tmp_path, monkeypatch):
    datasets = Datasets(tmp_path, {"id": "fixture"})
    original = datasets.save_blob
    monkeypatch.setattr(
        datasets, "save_blob", lambda _: (_ for _ in ()).throw(OSError("interrupted blob"))
    )
    with pytest.raises(OSError):
        datasets.upload(upload())
    assert report(datasets)["plan"]["publications"][0]["state"] == "bytes_pending"
    monkeypatch.setattr(datasets, "save_blob", original)
    datasets.upload(upload())
    assert report(datasets)["plan"]["publications"][0]["state"] == "complete"


def test_repair_refuses_changed_blob_and_revoked_source(tmp_path, monkeypatch):
    datasets = Datasets(tmp_path, {"id": "fixture"})
    asset = datasets.upload(upload())
    intent = report(datasets)["plan"]["publications"][0]
    request = RepairPublications(publication_ids=[intent["id"]])
    request.expected = preview_repair(datasets, request)["sha256"]
    path = datasets.blob_path(asset["body"]["sha256"])
    raw = path.read_bytes()
    path.write_bytes(raw[:-1] + b"x")
    with pytest.raises(HTTPException):
        repair(datasets, request)
    assert path.read_bytes() != raw  # repair never overwrites damaged original bytes
    path.write_bytes(raw)
    monkeypatch.setattr(
        datasets, "permitted", lambda _: (_ for _ in ()).throw(PermissionError("revoked"))
    )
    with pytest.raises(PermissionError):
        repair(datasets, request)


def test_shared_original_and_unknown_orphan_are_never_cleanup_targets(tmp_path):
    datasets = Datasets(tmp_path, {"id": "fixture"})
    original = datasets.upload(upload())
    changed = upload().model_copy(update={"name": "second metadata binding"})
    datasets.upload(changed)
    datasets.crop(Crop(asset_id=original["id"], start_frame=0, end_frame=100))
    orphan = datasets.blob_path("f" * 64)
    orphan.write_bytes(b"unclassified retained bytes")
    before = {p: p.read_bytes() for p in orphan.parent.iterdir() if p.is_file()}
    state = report(datasets)
    assert all(not row["cleanup_eligible"] for row in state["plan"]["blobs"])
    assert any(len(row["asset_ids"]) == 2 for row in state["plan"]["blobs"])
    assert {p: p.read_bytes() for p in before} == before
    assert any(row["state"] == "unreferenced_candidate" for row in state["plan"]["blobs"])


def recovery_fixture(root):
    stores = []
    for name in ("owner_a", "owner_b"):
        path = root / f"{name}.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE evidence (id TEXT PRIMARY KEY, payload TEXT)")
            db.execute("INSERT INTO evidence VALUES ('identity', ?)", (name,))
        stores.append({"name": name, "path": str(path)})
    tree = root / "evidence"
    tree.mkdir()
    (tree / "source.wav").write_bytes(b"fixture original")
    (tree / "identity.json").write_text(json.dumps({"id": "workspace-fixture", "generation": 7}))
    return {
        "workspace": {"id": "workspace-fixture", "generation": 7},
        "stores": stores,
        "trees": [{"name": "evidence", "path": str(tree)}],
    }


def test_recovery_drill_preserves_each_identity_and_states_consistency_limit(tmp_path):
    spec = recovery_fixture(tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    report_value = storage_report(spec)
    assert report_value["read_only"] and all(
        not row["cleanup_eligible"] for row in report_value["stores"]
    )
    bundle = tmp_path / "bundle"
    envelope = snapshot_workspace(spec, bundle)
    assert envelope["manifest"]["atomic_across_stores"] is False
    assert len(envelope["manifest"]["stores"]["stores"]) == 2
    restored = tmp_path / "restored"
    result = restore_workspace(bundle, restored)
    assert result["workspace"] == spec["workspace"]
    assert result["activated"] is False and result["replayed"] is False
    assert verify_bundle(restored) == envelope
    for name in ("owner_a", "owner_b"):
        path = restored / f"stores/{name}.sqlite3"
        with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as db:
            assert (
                db.execute("SELECT payload FROM evidence WHERE id='identity'").fetchone()[0] == name
            )
    assert all(path.read_bytes() == raw for path, raw in before.items())
    with pytest.raises(ValueError):
        restore_workspace(bundle, restored)


def test_recovery_refuses_tampering_symlinks_and_sqlite_raw_copy(tmp_path):
    spec = recovery_fixture(tmp_path)
    bundle = tmp_path / "bundle"
    snapshot_workspace(spec, bundle)
    (bundle / "trees/evidence/source.wav").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        restore_workspace(bundle, tmp_path / "no-restore")
    assert not (tmp_path / "no-restore").exists()
    tree = Path(spec["trees"][0]["path"])
    (tree / "alias").symlink_to(tmp_path / "owner_a.sqlite3")
    with pytest.raises(ValueError):
        snapshot_workspace(spec, tmp_path / "no-bundle")
    assert not (tmp_path / "no-bundle").exists()
    (tree / "alias").unlink()
    (tree / "bad.sqlite3").write_bytes(b"must use online backup")
    with pytest.raises(ValueError):
        snapshot_workspace(spec, tmp_path / "no-raw-copy")


def test_concurrent_publications_share_bytes_without_partial_metadata(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    def write(name):
        return Datasets(tmp_path, {"id": "fixture"}).upload(
            upload().model_copy(update={"name": name})
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(write, ["one", "two"]))
    datasets = Datasets(tmp_path, {"id": "fixture"})
    state = report(datasets)["plan"]
    assert len(state["blobs"]) == 1 and len(state["blobs"][0]["asset_ids"]) == 2
    assert all(row["state"] == "complete" for row in state["publications"])
    assert all(datasets.asset(row["id"])[0] == row for row in rows)


def test_recovery_captures_committed_wal_and_refuses_moving_file_tree(tmp_path, monkeypatch):
    spec = recovery_fixture(tmp_path)
    connection = sqlite3.connect(spec["stores"][0]["path"])
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("INSERT INTO evidence VALUES ('wal-only', 'retained')")
    connection.commit()
    try:
        bundle = tmp_path / "wal-bundle"
        snapshot_workspace(spec, bundle)
        with sqlite3.connect(bundle / "stores/owner_a.sqlite3") as db:
            assert (
                db.execute("SELECT payload FROM evidence WHERE id='wal-only'").fetchone()[0]
                == "retained"
            )
    finally:
        connection.close()
    import shutil

    original_copy = shutil.copyfile
    source = Path(spec["trees"][0]["path"]) / "source.wav"

    def mutate_after_copy(src, dst, **kwargs):
        result = original_copy(src, dst, **kwargs)
        if Path(src) == source:
            source.write_bytes(b"changed during capture")
        return result

    monkeypatch.setattr(shutil, "copyfile", mutate_after_copy)
    with pytest.raises(ValueError):
        snapshot_workspace(spec, tmp_path / "moving-bundle")
    assert not (tmp_path / "moving-bundle").exists()


def test_storage_report_rechecks_current_authority_at_return(tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace

    reads = SimpleNamespace(
        budget=lambda _: nullcontext(), visibility=lambda ids: {i: "available" for i in ids}
    )
    datasets = Datasets(tmp_path, {"id": "fixture"}, reads)
    datasets.upload(upload().model_copy(update={"record_ids": ["akm_source"]}))
    calls = []

    def visibility(ids):
        calls.append(list(ids))
        return {i: "available" if len(calls) == 1 else "revoked" for i in ids}

    reads.visibility = visibility
    with pytest.raises(HTTPException):
        report(datasets)
    assert calls == [["akm_source"], ["akm_source"]]
