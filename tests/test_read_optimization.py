"""Generated-only read cost, current access and final integrity fences."""

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from test_build_identity import candidate as candidate
from test_eval_phase10 import setup
from test_eval_phase12 import services

import khipu.benchmark.datasets as datasets_module
from khipu.benchmark.datasets import FreezeDataset
from khipu.build_identity import AssetVerification, capture, seal


def repeated(d, aid):
    return dict(
        name="Repeated source",
        items=[dict(id=f"item-{n}", exercise="sound_matter", asset_ids=[aid]) for n in range(16)],
    )


def test_selectors_check_metadata_and_current_access_without_decoding(tmp_path, monkeypatch):
    col, prep, _, ds = services(tmp_path)

    original = Path.read_bytes

    def no_bytes(path):
        if path.suffix == ".wav":
            raise AssertionError("A selector must not read WAV bytes")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", no_bytes)
    monkeypatch.setattr(
        datasets_module,
        "inspect_audio",
        lambda raw: (_ for _ in ()).throw(AssertionError("selector decoded audio")),
    )
    for kind in ("datasets", "audio_assets"):
        page = col.page(kind)
        assert page["rows"]
        assert page["rows"][0]["validation"] == dict(
            metadata="verified", source_access="checked", audio_bytes="not_checked"
        )


def test_deep_read_deduplicates_only_inside_operation(tmp_path, monkeypatch):
    _, d, ds, _, _ = setup(tmp_path)
    manifest = repeated(d, ds["body"]["items"][0]["asset_ids"][0])
    counts = dict(reads=0, decodes=0)
    read, inspect = Path.read_bytes, datasets_module.inspect_audio

    def bytes_(path):
        if path.suffix == ".wav":
            counts["reads"] += 1
        return read(path)

    def decode(raw):
        counts["decodes"] += 1
        return inspect(raw)

    monkeypatch.setattr(Path, "read_bytes", bytes_)
    monkeypatch.setattr(datasets_module, "inspect_audio", decode)
    for _ in range(2):
        d.preview(manifest)
    assert counts == dict(reads=2, decodes=2)
    row = d.freeze(FreezeDataset(**manifest, expected=d.preview(manifest)["sha256"]))
    counts.update(reads=0, decodes=0)
    with d.read_scope():
        d.read(row["id"])
        d.input(row["id"], "item-0", manifest["items"][0]["asset_ids"][0])
    assert counts == dict(reads=1, decodes=1)


def test_summary_never_claims_byte_integrity_and_detail_detects_same_size_tamper(tmp_path):
    col, prep, _, ds = services(tmp_path)
    asset, raw = prep.datasets.asset(ds["body"]["items"][0]["asset_ids"][0])
    prep.datasets.blob_path(asset["body"]["sha256"]).write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    assert col.page("datasets")["rows"][0]["validation"]["audio_bytes"] == "not_checked"
    with pytest.raises(HTTPException, match="missing or changed"):
        prep.datasets.read(ds["id"])


def test_final_access_and_file_fences_reject_mid_read_changes(tmp_path):
    _, d, ds, _, reads = setup(tmp_path, records=["owner-record"])
    aid = ds["body"]["items"][0]["asset_ids"][0]
    with pytest.raises(HTTPException, match="withheld"):
        with d.read_scope():
            d.asset(aid)
            reads.denied = True
    reads.denied = False
    with pytest.raises(HTTPException, match="changed during read"):
        with d.read_scope():
            asset, raw = d.asset(aid)
            d.blob_path(asset["body"]["sha256"]).write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))


def test_current_access_is_not_shared_between_requests(tmp_path):
    _, d, ds, _, reads = setup(tmp_path, records=["owner-record"])
    assert d.summary(ds["id"])
    reads.denied = True
    with pytest.raises(HTTPException, match="withheld"):
        d.summary(ds["id"])


def test_runtime_receipt_does_not_hash_payloads_and_explicit_check_detects_tamper(candidate):
    tmp_path = candidate
    payload = tmp_path / "dist/index.html"
    seal(tmp_path, capture(tmp_path), ["dist"])
    verification = AssetVerification(tmp_path / "dist")
    assert verification.receipt()["verification"] == "cached_receipt"
    with patch(
        "khipu.build_identity.payload_manifest",
        side_effect=AssertionError("runtime re-hashed payloads"),
    ):
        for _ in range(30):
            assert verification.receipt()["status"] == "verified"
        payload.write_text("other")  # Same length, marker files unchanged.
        assert verification.receipt()["freshness"] == "at_checked_at"
    assert verification.check()["status"] == "mismatch"
    assert verification.receipt()["status"] == "mismatch"
    (tmp_path / "dist/build-info.json").write_text("{}")
    assert verification.receipt()["verification"] == "markers_changed"
