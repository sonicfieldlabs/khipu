import hashlib
import json
import sqlite3

import akousma
import pytest
from akousmata_app import publication

from khipu.observatory_export import ReadOnlyStore, export


def test_export_approved_only_readonly_hashes_and_atomic_destination(tmp_path):
    root, reader, destination = tmp_path / "store", tmp_path / "reader", tmp_path / "artifact"
    reader.mkdir()
    (reader / "artifact.html").write_text("<html>reader</html>")
    store = akousma.AkousmataStore(root)
    record = akousma.new_akousma(
        audio={"asset_id": "fixture", "uri": "file:///private/sound.wav"},
        originating_app="fixture",
        summary="Approved metadata",
        extensions={"oida.spectral": {"private": "NATIVE_CANARY"}},
    )
    record["provenance"]["consent_status"] = "owned"
    store.put(record)
    publication.grant(store, record["akousma_id"], ["summary"])
    before = list(store.conn.execute("SELECT * FROM akousmata_public_grants"))
    manifest = export(root, destination, reader, "2099-01-01T00:00:00Z")
    data = (destination / "observatory.json").read_bytes()
    assert b"NATIVE_CANARY" not in data and b"private" not in data and b"file:" not in data
    assert manifest["sha256"] == hashlib.sha256(data).hexdigest()
    assert json.loads(data)["records"] == [publication.public_record(store, record["akousma_id"])]
    assert json.loads(data)["edges"] == [] and json.loads(data)["spectral"] == []
    assert list(store.conn.execute("SELECT * FROM akousmata_public_grants")) == before
    ro = ReadOnlyStore(root)
    with pytest.raises(sqlite3.OperationalError):
        ro.conn.execute("CREATE TABLE forbidden(x)")
    ro.conn.close()
    with pytest.raises(ValueError, match="new artifact"):
        export(root, destination, reader, "2099-01-01T00:00:00Z")
    publication.revoke(store, record["akousma_id"])
    export(root, tmp_path / "withdrawn", reader, "2099-01-01T00:00:00Z")
    assert not json.loads((tmp_path / "withdrawn/observatory.json").read_text())["records"]
    store.close()


def test_export_rejects_expiry_missing_store_and_symlink_assets(tmp_path):
    with pytest.raises(ValueError, match="existing"):
        ReadOnlyStore(tmp_path / "missing")
    with pytest.raises(ValueError, match="future"):
        export(tmp_path, tmp_path / "out", tmp_path, "2000-01-01T00:00:00Z")
    store = akousma.AkousmataStore(tmp_path / "store")
    store.close()
    reader = tmp_path / "reader"
    reader.mkdir()
    (reader / "artifact.html").write_text("reader")
    (reader / "leak.js").symlink_to(tmp_path / "store/index.sqlite")
    with pytest.raises(ValueError, match="symlink"):
        export(tmp_path / "store", tmp_path / "out", reader, "2099-01-01T00:00:00Z")
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".observatory-*"))


def test_readiness_refuses_to_assume_a_grant():
    """No grant is not permission, and an unchecked store is not a pass."""
    from khipu.observatory_export import audit_readiness

    run = dict(
        id="run-no-grant",
        status="complete",
        options=dict(retention_mode="preserve", source=dict(kind="library", seconds=10.0)),
        results=dict(
            record_id="ak:rec-1",
            retention_receipt=dict(status="retained", retained_clip_id="lib-1"),
            effective_retention=dict(effective_mode="preserve", requested_mode="preserve"),
        ),
    )

    # Without a store the grant is unchecked, which blocks readiness.
    report = audit_readiness(run)
    assert report["contract"] == "centaur/readiness-report/v1"
    assert report["readiness"] == "not_ready"
    assert "grant" in report["blocking_checks"]
    assert report["checks"]["grant"]["checked"] is False
    assert report["reproducibility_level"] == "inspectable"
    assert report["publishes_nothing"] is True

    # A store that reports the record unpublished also blocks, and says so.
    class Unpublished:
        pass

    import khipu.observatory_export as export_module

    original = export_module.publication.grant_status
    export_module.publication.grant_status = lambda store, record_id: {
        "state": "unpublished",
        "fields": [],
    }
    try:
        refused = audit_readiness(run, store=Unpublished())
    finally:
        export_module.publication.grant_status = original
    assert refused["readiness"] == "not_ready"
    assert refused["checks"]["grant"]["state"] == "unpublished"
    assert "not permission" in refused["checks"]["grant"]["reason"]


def test_readiness_uses_the_papers_four_levels_and_real_receipts():
    from khipu.observatory_export import REPRODUCIBILITY_LEVELS, audit_readiness

    assert REPRODUCIBILITY_LEVELS == [
        "inspectable",
        "replayable",
        "rerunnable",
        "reproducible_result",
    ]

    run = dict(
        id="run-granted",
        status="complete",
        options=dict(retention_mode="preserve", source=dict(kind="library", seconds=10.0)),
        results=dict(
            record_id="ak:rec-2",
            retention_receipt=dict(status="retained", retained_clip_id="lib-2"),
            effective_retention=dict(effective_mode="preserve", requested_mode="preserve"),
            features=dict(sample_rate=44100, channels=2, duration_s=10.0),
            pass_provenance=[
                dict(model="MOSS", effective_input=dict(sample_rate_hz=16000, channels=1))
            ],
        ),
    )

    import khipu.observatory_export as export_module

    original = export_module.publication.grant_status
    export_module.publication.grant_status = lambda store, record_id: {
        "state": "granted",
        "fields": ["summary", "source"],
    }
    try:
        report = audit_readiness(run, store=object())
    finally:
        export_module.publication.grant_status = original

    assert report["readiness"] == "ready"
    assert report["blocking_checks"] == []
    # A retained, granted media object can be played again. Nothing more is claimed.
    assert report["reproducibility_level"] == "replayable"
    assert report["checks"]["retention_integrity"]["receipt_status"] == "retained"
    assert report["checks"]["retention_integrity"]["retained_clip_id"] == "lib-2"
    assert report["checks"]["aperture_registers"]["registers"]["analysis_model"] == "recorded"
    assert "physical_capture" in report["checks"]["aperture_registers"]["unrecorded"]


def test_readiness_report_http_endpoint_requires_a_retained_run(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu import observatory

    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path))

    class Control:
        def get(self, identifier):
            if identifier != "run-http":
                raise KeyError(identifier)
            return dict(
                id="run-http",
                status="complete",
                options=dict(retention_mode="preserve", source=dict(kind="file")),
                results=dict(record_id="ak:rec-3"),
            )

    app = FastAPI()
    app.include_router(
        observatory.build_router(
            {},
            lambda: Control(),
            lambda: None,
            None,
            lambda: None,
            None,
        )
    )
    client = TestClient(app)

    assert client.get("/api/owner/observatory/readiness-report/absent").status_code == 404

    body = client.get("/api/owner/observatory/readiness-report/run-http").json()
    assert body["contract"] == "centaur/readiness-report/v1"
    assert body["run_id"] == "run-http"
    # No readable store at that path, so the grant is unchecked and blocks.
    assert body["checks"]["grant"]["checked"] is False
    assert body["readiness"] == "not_ready"
