"""Tests for Khipu opt-in Auditum Record (`.auditum`) export and session collections."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import struct
import sys
import wave
import zipfile
from pathlib import Path

import auditum
import jsonschema
import pytest
from akousma import AkousmataStore, new_akousma
from akousmata_app import editorial_grants
from auditum.container import load_container, locate_media_slice
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.audio_release import CONTRACT as AUDIO_RELEASE_CONTRACT  # noqa: E402
from khipu.audio_release import AudioReleases, record_release  # noqa: E402
from khipu.auditum_export import (  # noqa: E402
    AUDIO_RELEASE_REFUSAL_ATTRIBUTION,
    COLLECTION_SCHEMA,
    EXPORT_CONTRACT,
    KHIPU_PROFILE_ID,
    RESEARCH_SAMPLE_ATTRIBUTION,
    AuditumExportError,
    build_session_collection,
    export_encounter_auditum,
)
from khipu.export_safety import digest  # noqa: E402
from khipu.lineage_attestation import CONTRACT as LINEAGE_CONTRACT  # noqa: E402
from khipu.lineage_attestation import attest_generated_descendant  # noqa: E402
from khipu.server import create_app  # noqa: E402
from khipu.station_settings import CONTRACT as SETTINGS_CONTRACT  # noqa: E402

LOOPBACK = ("127.0.0.1", 50000)


def _wav_bytes(samples: int = 2400, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(struct.pack("<" + "h" * samples, *([0] * samples)))
    return buf.getvalue()


def _seed_store(
    store_dir: Path,
    *,
    asset_id: str = "seg_khipu_001",
    tags: list[str] | None = None,
    location: dict | None = None,
    extra_extensions: dict | None = None,
) -> tuple[AkousmataStore, dict, bytes, str]:
    store = AkousmataStore(store_dir)
    wav = _wav_bytes()
    wav_sha = hashlib.sha256(wav).hexdigest()
    uri = store.put_audio(wav, ext="wav")
    record = new_akousma(
        audio={
            "asset_id": asset_id,
            "uri": uri,
            "content_hash": wav_sha,
            "duration_seconds": 0.15,
            "sample_rate": 16000,
            "channels": 1,
        },
        originating_app="oida",
        source_type="recorded",
        origin="live-input",
        summary="Rain on a tin roof in a courtyard",
        tags=tags or ["rain", "courtyard"],
        location=location
        or {"lat": 6.2442, "lon": -75.5812, "label": "private-yard", "source": "gps"},
        extensions=extra_extensions or {},
    )
    record["provenance"]["consent_status"] = "owned"
    store.put(record)
    _grant(store, record)
    return store, record, wav, wav_sha


def _grant(store, record):
    return editorial_grants.grant(
        store,
        record["akousma_id"],
        reviewer_group="reviewers",
        expected_record_sha256=digest(record),
        authorized_by="owner",
        basis="reviewed",
        expires_at="2099-01-01T00:00:00Z",
    )


def _review(store, rid, projection="redacted", attestations=None, audience="editorial"):
    record = store.get(rid)
    return {
        "record_id": rid,
        "record_sha256": digest(record),
        "audience": audience,
        "projection": projection,
        "approved": True,
        "reviewer_group": "reviewers",
        "overlays_sha256": digest(store.list_overlays(rid)),
        "attestations_sha256": digest(attestations or []),
        "fields": sorted(record),
        "reviewed_profiles": ["org.sonicfieldlabs.akousma/1", KHIPU_PROFILE_ID],
        "approved_feature": [],
        "approved_external": [],
    }


def _local_review(store, rid, attestations=None):
    return {
        **_review(store, rid, "full", attestations, audience="local"),
        "owner_disclosures": True,
    }


def _layers_from_archive(archive_path: Path) -> dict[str, dict]:
    container = load_container(archive_path)
    out: dict[str, dict] = {}
    for rel, raw in container.payloads.items():
        if rel.startswith("layers/sha256/") and rel.endswith(".json"):
            out[f"sha256:{Path(rel).stem}"] = json.loads(raw.decode("utf-8"))
    return out


def test_authorized_audio_release_exports_verified_aligned_auditum(tmp_path):
    store, record, wav, wav_sha = _seed_store(tmp_path / "akousmata")
    station_dir = tmp_path / "station"
    akm_id = record["akousma_id"]
    record_release(
        station_dir,
        asset_id="seg_khipu_001",
        record_id=akm_id,
        audience="editorial",
        authorized_by="eme",
        basis="operator attestation for editorial listening review",
        source_terms="Credit field recordist",
        content_sha256=wav_sha,
        record_sha256=digest(record),
        expires_at="2099-01-01T00:00:00Z",
    )

    out_path = tmp_path / "encounter.auditum"
    try:
        result = export_encounter_auditum(
            store,
            akm_id,
            output_path=out_path,
            target_projection="redacted",
            research_registry=[],
            disclosure_review=_review(store, akm_id),
            audio_releases=AudioReleases.load(station_dir),
            audience="editorial",
            include_audio=True,
        )
    finally:
        store.close()

    assert result["contract"] == EXPORT_CONTRACT
    assert result["verified"] is True
    assert result["audio_included"] is True
    assert result["audio_refusal_reason"] is None
    assert result["projection"] == "redacted"
    assert out_path.is_file()

    report = auditum.verify(out_path, verify_signatures=False)
    assert report.ok, report.errors
    assert report.disclosure_count == 0  # owner_local GPS & audio.uri stripped on redacted export

    media = report.manifest["media"]
    assert len(media) == 1
    assert media[0]["status"] == "embedded"
    assert media[0]["sha256"] == wav_sha
    media_entry = report.manifest["entries"][media[0]["path"]]
    assert media_entry["compression"] == "stored"
    assert media_entry["aligned_64"] is True

    # Confirm zero-copy 64-byte aligned WAV slice matches exact bytes
    media_slice = locate_media_slice(out_path, wav_sha)
    assert media_slice is not None
    assert media_slice.aligned_64 is True
    assert media_slice.data_start % 64 == 0
    assert media_slice.bytes == len(wav)
    with out_path.open("rb") as fh:
        fh.seek(media_slice.data_start)
        assert fh.read(media_slice.bytes) == wav

    # Confirm Core governance media_release layer carries exact Khipu AudioRelease binding
    layers = _layers_from_archive(out_path)
    release_layers = [
        layer
        for layer in layers.values()
        if layer.get("kind") == "governance" and layer.get("subtype") == "media_release"
    ]
    assert len(release_layers) == 1
    rel_layer = release_layers[0]
    assert rel_layer["authority"] == "eme"
    assert rel_layer["media_releases"][0]["media_sha256"] == wav_sha
    assert rel_layer["media_releases"][0]["genesis_id"] == result["genesis_id"]
    assert rel_layer["media_releases"][0]["audience"] == "editorial"
    assert rel_layer["media_releases"][0]["expires_at"] == "2099-01-01T00:00:00Z"
    assert rel_layer["ext"][KHIPU_PROFILE_ID]["contract"] == AUDIO_RELEASE_CONTRACT
    assert rel_layer["ext"][KHIPU_PROFILE_ID]["source_terms"] == "Credit field recordist"


def test_missing_audio_release_on_non_local_projection_fails_closed(tmp_path):
    store, record, _, _ = _seed_store(tmp_path / "akousmata")
    akm_id = record["akousma_id"]
    out_path = tmp_path / "no-release.auditum"
    try:
        # Default behavior: omits audio cleanly with attributed refusal absence
        result = export_encounter_auditum(
            store,
            akm_id,
            output_path=out_path,
            target_projection="redacted",
            research_registry=[],
            disclosure_review=_review(store, akm_id),
            audio_releases=AudioReleases([]),
            audience="editorial",
            include_audio=True,
        )
        # Strict mode raises AuditumExportError fail-closed
        with pytest.raises(AuditumExportError, match="no audio release"):
            export_encounter_auditum(
                store,
                akm_id,
                target_projection="redacted",
                research_registry=[],
                disclosure_review=_review(store, akm_id),
                audio_releases=AudioReleases([]),
                audience="editorial",
                include_audio=True,
                require_audio_release=True,
            )
    finally:
        store.close()

    assert result["verified"] is True
    assert result["audio_included"] is False
    assert result["audio_refusal_reason"] and "no audio release" in result["audio_refusal_reason"]
    assert result["media"][0]["status"] == "withheld"
    assert result["media"][0]["absence_kind"] == "refused"
    assert result["media"][0]["attributed_to"] == "oida"

    report = auditum.verify(out_path, verify_signatures=False)
    assert report.ok, report.errors
    assert not any(p.startswith("media/") for p in report.manifest["entries"])

    layers = _layers_from_archive(out_path)
    refusal_layers = [
        layer
        for layer in layers.values()
        if layer.get("kind") == "governance" and layer.get("subtype") == "refusal"
    ]
    assert len(refusal_layers) == 1
    assert refusal_layers[0]["authority"] == AUDIO_RELEASE_REFUSAL_ATTRIBUTION
    assert refusal_layers[0]["attributed_to"] == AUDIO_RELEASE_REFUSAL_ATTRIBUTION
    assert refusal_layers[0]["absence_kind"] == "refused"
    assert refusal_layers[0]["content_included"] is False
    assert "no audio release" in refusal_layers[0]["reason"]


def test_research_sample_is_unconditionally_ephemeral_local_fail_closed(tmp_path):
    store, record, _, wav_sha = _seed_store(
        tmp_path / "akousmata",
        asset_id="seg_radio_sample",
        extra_extensions={"khipu": {"location_class": "research_sample"}},
    )
    station_dir = tmp_path / "station"
    akm_id = record["akousma_id"]
    # Even if an operator wrote an AudioRelease, research_sample audio MUST NOT be packed.
    record_release(
        station_dir,
        asset_id="seg_radio_sample",
        record_id=akm_id,
        audience="editorial",
        authorized_by="eme",
        basis="attempted release on ephemeral radio sample",
        content_sha256=wav_sha,
        record_sha256=digest(record),
        expires_at="2099-01-01T00:00:00Z",
    )

    out_path = tmp_path / "research-sample.auditum"
    try:
        result = export_encounter_auditum(
            store,
            akm_id,
            output_path=out_path,
            target_projection="full",
            audio_releases=AudioReleases.load(station_dir),
            research_sample_ids={akm_id},
            audience="local",
            trusted_local=True,
            disclosure_review=_local_review(store, akm_id),
            research_registry=[],
            include_audio=True,
        )
    finally:
        store.close()

    assert result["verified"] is True
    assert result["research_sample"] is True
    assert result["audio_included"] is False
    assert result["media"][0]["status"] == "ephemeral_local"
    assert result["media"][0]["absence_kind"] == "not_retained"
    assert result["media"][0]["attributed_to"] == "oida"

    report = auditum.verify(out_path, verify_signatures=False)
    assert report.ok, report.errors
    assert not any(p.startswith("media/") for p in report.manifest["entries"])

    layers = _layers_from_archive(out_path)
    refusal_layers = [
        layer
        for layer in layers.values()
        if layer.get("kind") == "governance" and layer.get("subtype") == "refusal"
    ]
    assert len(refusal_layers) == 1
    assert refusal_layers[0]["authority"] == RESEARCH_SAMPLE_ATTRIBUTION
    assert refusal_layers[0]["attributed_to"] == RESEARCH_SAMPLE_ATTRIBUTION
    assert refusal_layers[0]["absence_kind"] == "refused"
    assert refusal_layers[0]["content_included"] is False
    assert refusal_layers[0]["ext"][KHIPU_PROFILE_ID]["media_status"] == "ephemeral_local"


def _completed_review_run(rid, date="2025-03-01"):
    parent = "akm_01PARENT000000000000000000"
    return {
        "id": "run-khipu-42",
        "status": "complete",
        "stage": "complete",
        "created_at": f"{date}T10:00:00Z",
        "stage_started_at": f"{date}T10:15:00Z",
        "steps": [{"stage": "generation_review", "at": f"{date}T10:30:00Z"}],
        "results": {
            "record_id": parent,
            "generation_review": {
                "status": "complete",
                "record_id": rid,
                "parent_record_id": parent,
            },
        },
    }


def test_lineage_attestation_appends_additive_layer_preserving_canonical_genesis(tmp_path):
    store, record, _, _ = _seed_store(tmp_path / "akousmata")
    akm_id = record["akousma_id"]
    canonical_sha_before = store.record_sha256(akm_id)
    recorded_run = _completed_review_run(akm_id)
    attestation = attest_generated_descendant(recorded_run)
    assert attestation is not None

    plain_path = tmp_path / "plain.auditum"
    attested_path = tmp_path / "attested.auditum"
    try:
        plain = export_encounter_auditum(
            store,
            akm_id,
            output_path=plain_path,
            target_projection="redacted",
            research_registry=[],
            disclosure_review=_review(store, akm_id),
            include_audio=False,
        )
        attested = export_encounter_auditum(
            store,
            akm_id,
            output_path=attested_path,
            target_projection="redacted",
            research_registry=[],
            disclosure_review=_review(store, akm_id, attestations=[attestation.as_dict()]),
            lineage_attestations=[attestation],
            recorded_runs=[recorded_run],
            include_audio=False,
        )
        canonical_sha_after = store.record_sha256(akm_id)
    finally:
        store.close()

    # Rule 7: canonical record and encounter genesis_id stay byte-for-byte identical
    assert canonical_sha_after == canonical_sha_before
    assert attested["genesis_id"] == plain["genesis_id"]
    assert attested["lineage_attestation_count"] == 1
    assert attested["head_ids"] != plain["head_ids"]

    report = auditum.verify(attested_path, verify_signatures=False)
    assert report.ok, report.errors
    layers = _layers_from_archive(attested_path)
    att_layers = [
        layer
        for layer in layers.values()
        if layer.get("kind") == "annotation" and layer.get("annotation_type") == "attestation"
    ]
    assert len(att_layers) == 1
    att_layer = att_layers[0]
    assert att_layer["target_layer_ids"] == [plain["genesis_id"]]
    assert att_layer["relations"][0]["relation_type"] == "response_to"
    assert (
        att_layer["relations"][0]["target_logical_id"]
        == "urn:sfl:akousma:akm_01PARENT000000000000000000"
    )
    ext = att_layer["ext"][KHIPU_PROFILE_ID]
    assert ext["contract"] == LINEAGE_CONTRACT
    assert ext["supersedes_owner_record"] is False
    assert ext["basis"]["run_id"] == "run-khipu-42"


def test_build_session_collection_validates_against_collection_schema(tmp_path):
    g1 = "sha256:" + "1" * 64
    h1 = "sha256:" + "a" * 64
    g2 = "sha256:" + "2" * 64
    h2 = "sha256:" + "b" * 64
    collection = build_session_collection(
        "sess-2026-12-28-01",
        title="Morning Courtyard & Radio Weave",
        description="Two encounters connected by a recursive listening decision.",
        created_at="2026-12-28T06:30:00+00:00",
        encounter_entries=[
            {
                "genesis_id": g1,
                "head_ids": [h1],
                "akousma_id": "akm_01ENCOUNTER100000000000000",
                "role": "field-window",
                "offset_ms": 0,
                "start_utc": "2026-12-28T06:00:00+00:00",
                "duration_ms": 15000,
                "relative_path": "encounters/001.auditum",
            },
            {
                "genesis_id": g2,
                "head_ids": [h2],
                "akousma_id": "akm_01ENCOUNTER200000000000000",
                "role": "relisten",
                "offset_ms": 15000,
                "start_utc": "2026-12-28T06:00:15Z",
                "duration_ms": 15000,
                "relative_path": "encounters/002.auditum",
            },
        ],
        ties=[
            {
                "from_genesis_id": g2,
                "to_genesis_id": g1,
                "relation_type": "response_to",
                "note": "Second pass triggered by decision move",
            }
        ],
        decision_records=[
            {
                "contract": "khipu/decision-record/v1",
                "move": "relisten_same",
                "decider": "akouo",
                "chosen_id": "cand-relisten-01",
            }
        ],
    )

    assert collection["schema"] == COLLECTION_SCHEMA
    assert collection["created_at"] == "2026-12-28T06:30:00Z"
    assert len(collection["members"]) == 2
    assert collection["members"][0]["start_utc"] == "2026-12-28T06:00:00Z"
    assert collection["ext"][KHIPU_PROFILE_ID]["decision_records"][0]["move"] == "relisten_same"

    bundled = ROOT / "src" / "khipu" / "collection.schema.json"
    jsonschema.Draft202012Validator(json.loads(bundled.read_bytes())).validate(collection)
    # Compare the shipped runtime schema to its canonical source when available.
    schema_path = ROOT.parent / "auditum-record" / "schemas" / "v1" / "collection.schema.json"
    if schema_path.is_file():
        assert schema_path.read_bytes() == bundled.read_bytes()


@pytest.fixture
def auditum_station(tmp_path, monkeypatch, station_transport_store):
    workspace = tmp_path / "workspace"
    station = workspace / "station"
    feed = station / "feed"
    feed.mkdir(parents=True)
    (feed / "settings.json").write_text(
        json.dumps({"contract": SETTINGS_CONTRACT, "revision": 1, "enabled": True})
    )
    from khipu.station_feed import OwnerReads

    monkeypatch.setattr(OwnerReads, "visibility", lambda self, ids: dict.fromkeys(ids, "available"))
    monkeypatch.setattr(
        OwnerReads,
        "call",
        lambda *args, **kwargs: {
            "contract": "oida/research-samples/v1",
            "audience": "local",
            "exportable": False,
            "samples": [],
        },
    )
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(station))
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>fixture</html>")
    app = create_app(static, owner_urls={"oida": "http://127.0.0.1:5191"})
    client = TestClient(app, client=LOOPBACK)

    return station, client


def test_station_api_opt_in_auditum_export_routes(tmp_path, monkeypatch, auditum_station):
    from khipu.station_feed import OwnerReads

    station, client = auditum_station
    workspace = station.parent
    feed = station / "feed"
    store, record, _, wav_sha = _seed_store(workspace / "akousmata")
    akm_id = record["akousma_id"]
    reviews = station / "auditum-reviews"
    reviews.mkdir()
    (reviews / f"{akm_id}.editorial.redacted.json").write_text(json.dumps(_review(store, akm_id)))
    approved_local = _local_review(store, akm_id)
    store.close()

    record_release(
        station,
        asset_id="seg_khipu_001",
        record_id=akm_id,
        audience="editorial",
        authorized_by="eme",
        basis="editorial route test authorization",
        content_sha256=wav_sha,
        record_sha256=digest(record),
        expires_at="2099-01-01T00:00:00Z",
    )

    # 1. Metadata export writes verified .auditum and serves download
    resp = client.post(
        "/api/owner/station/auditum/export",
        json={
            "akousma_id": akm_id,
            "projection": "redacted",
            "audience": "editorial",
            "include_audio": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verified"] is True
    assert body["audio_included"] is True
    assert body["download_url"].startswith("/api/owner/station/auditum/")

    head = client.head(body["download_url"])
    assert head.status_code == 200
    assert head.headers["content-type"] == "application/vnd.auditum+zip"
    assert head.headers["content-length"] == str(body["archive_bytes"])

    dl = client.get(body["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"] == "application/vnd.auditum+zip"
    assert hashlib.sha256(dl.content).hexdigest() == body["archive_sha256"]

    # 2. Direct binary download returns verified .auditum archive
    bin_resp = client.post(
        "/api/owner/station/auditum/export",
        json={
            "akousma_id": akm_id,
            "projection": "redacted",
            "audience": "editorial",
            "include_audio": True,
            "format": "binary",
        },
    )
    assert bin_resp.status_code == 200
    assert bin_resp.headers["content-type"] == "application/vnd.auditum+zip"
    assert bin_resp.headers["x-auditum-genesis-id"] == body["genesis_id"]
    downloaded = tmp_path / "from-route.auditum"
    downloaded.write_bytes(bin_resp.content)
    assert auditum.verify(downloaded, verify_signatures=False).ok

    # 3. Same-origin guard, missing record 404, and path traversal 404
    assert (
        client.get(body["download_url"], headers={"sec-fetch-site": "cross-site"}).status_code
        == 403
    )
    assert client.get("/api/owner/station/auditum/..%2Fsecret.auditum").status_code == 404
    assert (
        client.post(
            "/api/owner/station/auditum/export",
            json={"akousma_id": "akm_DOES_NOT_EXIST"},
        ).status_code
        == 404
    )

    # Request fields cannot supply owner decisions or turn local operations into remote ones.
    route = "/api/owner/station/auditum/export"
    url = body["download_url"]
    assert client.post(route, json={"akousma_id": akm_id, "trusted_local": True}).status_code == 400
    local = {"akousma_id": akm_id, "audience": "local", "projection": "full"}
    review_path = reviews / f"{akm_id}.local.full.json"
    assert client.post(route, json=local).status_code == 409
    review_path.write_text("null")
    assert client.post(route, json=local).status_code == 409
    assert client.post(route, json={**local, "format": "binary"}).status_code == 409
    review_path.write_text(json.dumps(approved_local))
    local_export = client.post(route, json=local)
    assert local_export.status_code == 200
    local_url = local_export.json()["download_url"]
    assert client.head(local_url).status_code == 200
    review_path.write_text("null")
    assert client.get(local_url).status_code == client.head(local_url).status_code == 409
    assert (
        client.post(
            route, json={"akousma_id": akm_id}, headers={"sec-fetch-site": "cross-site"}
        ).status_code
        == 403
    )
    assert client.get(url, headers={"X-Khipu-Agent": "assistant"}).status_code == 403
    with monkeypatch.context() as mp:
        mp.setattr(OwnerReads, "visibility", lambda self, ids: dict.fromkeys(ids, "withheld"))
        assert client.head(url).status_code == client.get(url).status_code == 409
    with monkeypatch.context() as mp:
        mp.setattr(OwnerReads, "call", lambda *args, **kwargs: {})
        assert client.post(route, json={"akousma_id": akm_id}).status_code == 409
        assert client.head(url).status_code == 409

    target = feed / "auditums" / body["name"]
    receipt = target.with_suffix(".auditum.json")
    original_receipt = receipt.read_bytes()
    receipt.write_bytes(b"{}")
    assert client.head(url).status_code == 404
    receipt.write_bytes(original_receipt)
    target.write_bytes(b"changed")
    assert client.head(url).status_code == client.get(url).status_code == 404
    target.write_bytes(dl.content)
    assert client.head(url).status_code == 200
    # A later release revision cannot silently authorize a previously stored file.
    _release(station, record, wav_sha, revoked=True)
    assert client.head(url).status_code >= 400 and client.get(url).status_code >= 400
    with AkousmataStore(workspace / "akousmata") as reopened:
        reopened.forget(akm_id)
    assert client.head(url).status_code == 404
    # No fallback into a different env-configured workspace when this store disappears.
    alternate = tmp_path / "different"
    (workspace / "akousmata").rename(alternate)
    monkeypatch.setenv("AKOUSMATA_PATH", str(alternate))
    assert client.post(route, json={"akousma_id": akm_id}).status_code == 409
    assert not (workspace / "akousmata").exists()


def test_station_refuses_interrupted_generation_review_after_restart(auditum_station, monkeypatch):
    from types import SimpleNamespace

    from khipu import control, ecology

    station, client = auditum_station
    store, record, _, _ = _seed_store(station.parent / "akousmata")
    rid = record["akousma_id"]
    run = _completed_review_run(rid, "2026-03-01")
    att = {**attest_generated_descendant(run).as_dict(), "attested_at": "2026-03-01T10:45:00Z"}
    reviews = station / "auditum-reviews"
    reviews.mkdir()
    with store:
        (reviews / f"{rid}.editorial.redacted.json").write_text(
            json.dumps(_review(store, rid, attestations=[att]))
        )

    # Admit a valid export first, so both download methods have a real archive to recheck.
    root = station / "control"
    service = control.RunService(root, {}, lambda *a, **kw: {"result": {"akousma_id": rid}})
    monkeypatch.setattr(control, "now", lambda: "2026-03-01T10:31:00Z")
    service.save(run)
    route = "/api/owner/station/auditum/export"
    payload = {"akousma_id": rid, "include_audio": False, "lineage_attestations": [att]}
    binary = {**payload, "format": "binary"}
    response = client.post(route, json=payload)
    assert response.status_code == 200, response.text
    url = response.json()["download_url"]
    assert client.post(route, json=binary).status_code == 200
    assert client.get(url).status_code == client.head(url).status_code == 200

    # Replay the same run with a later review. Stop immediately after saving its result.
    run.update(status="running", stage="generation", steps=[])
    run["results"] = {"record_id": att["parent_record_id"], "sounds": [{"key": "generated"}]}
    monkeypatch.setattr(control, "now", lambda: "2026-03-01T11:00:00Z")
    monkeypatch.setattr(ecology, "generated_review_source", lambda *args: object())

    def interrupt(*args):
        raise InterruptedError

    monkeypatch.setattr(service, "done", interrupt)
    with pytest.raises(InterruptedError):
        ecology.review_output(service, run, None, SimpleNamespace(duration=1))
    restarted = control.RunService(root, {}, None).get(run["id"])
    assert restarted["status"] == "needs_review"
    assert restarted["stage_started_at"] == "2026-03-01T11:00:00Z"
    assert restarted["results"]["generation_review"]["status"] == "complete"
    assert restarted["steps"] == []
    assert (
        client.post(route, json=payload).status_code,
        client.post(route, json=binary).status_code,
        client.get(url).status_code,
        client.head(url).status_code,
    ) == (409, 409, 409, 409)


def test_curation_overlay_gps_and_private_fields_redacted_zero_leak(tmp_path):
    """Patched GPS and private fields in curation overlays must never leak on redacted/absent exports."""
    sentinels = (
        "PATCHED-GPS-SENTINEL",
        "6.25",
        "-75.59",
        "PRIVATE-OVERLAY-SENTINEL",
    )
    store = AkousmataStore(tmp_path / "akousmata")
    base = new_akousma(
        audio={"asset_id": "seg_overlay_privacy_001"},
        originating_app="akousmata",
        source_type="recorded",
        origin="live-input",
        summary="Base encounter with no GPS on genesis",
        tags=["courtyard"],
    )
    base["provenance"]["consent_status"] = "owned"
    akm_id = store.put(base)
    _grant(store, base)

    store.append_overlay(
        akm_id,
        kind="annotation",
        payload={
            "location_set": {"lat": 6.25, "lon": -75.59, "label": "PATCHED-GPS-SENTINEL"},
            "_private_answers": {"secret": "PRIVATE-OVERLAY-SENTINEL"},
            "public_flag": "kept-public-direct",
        },
        actor="akousmata",
        created_at="2026-12-28T03:00:00Z",
    )
    store.append_overlay(
        akm_id,
        kind="annotation",
        payload={
            "akousmata_curation": {
                "summary_set": "Curated display summary",
                "location_set": {"lat": 6.25, "lon": -75.59, "label": "PATCHED-GPS-SENTINEL"},
                "annotations_patch": {
                    "_private_answers": {"note": "PRIVATE-OVERLAY-SENTINEL"},
                    "public_note": "kept-curation-note",
                },
            }
        },
        actor="akousmata",
        created_at="2026-12-28T03:01:00Z",
    )

    full_path = tmp_path / "overlay-full.auditum"
    red_path = tmp_path / "overlay-redacted.auditum"
    abs_path = tmp_path / "overlay-absent.auditum"
    try:
        full_res = export_encounter_auditum(
            store,
            akm_id,
            output_path=full_path,
            target_projection="full",
            audience="local",
            trusted_local=True,
            disclosure_review=_local_review(store, akm_id),
            research_registry=[],
            include_audio=False,
        )
        red_res = export_encounter_auditum(
            store,
            akm_id,
            output_path=red_path,
            target_projection="redacted",
            research_registry=[],
            disclosure_review=_review(store, akm_id),
            audience="editorial",
            include_audio=False,
        )
        abs_res = export_encounter_auditum(
            store,
            akm_id,
            output_path=abs_path,
            target_projection="absent",
            research_registry=[],
            disclosure_review=_review(store, akm_id, "absent"),
            audience="editorial",
            include_audio=False,
        )
    finally:
        store.close()

    assert full_res["genesis_id"] == red_res["genesis_id"] == abs_res["genesis_id"]

    full_report = auditum.verify(full_path, verify_signatures=False)
    assert full_report.ok, full_report.errors
    assert full_report.disclosure_count >= 2
    full_container = load_container(full_path)
    for rel, raw in full_container.payloads.items():
        if not rel.startswith("disclosures/"):
            text = raw.decode("utf-8", errors="ignore")
            for sentinel in sentinels:
                assert sentinel not in text, f"Sentinel {sentinel!r} leaked into {rel} on full"

    for label, archive_path in (("redacted", red_path), ("absent", abs_path)):
        report = auditum.verify(archive_path, verify_signatures=False)
        assert report.ok, f"{label}: {report.errors}"
        assert report.disclosure_count == 0

        raw_archive_text = archive_path.read_bytes().decode("latin-1")
        for sentinel in sentinels:
            assert sentinel not in raw_archive_text, f"{sentinel!r} leaked in raw {label} bytes"

        with zipfile.ZipFile(archive_path, "r") as zf:
            for member_name in zf.namelist():
                member_text = zf.read(member_name).decode("utf-8", errors="ignore")
                for sentinel in sentinels:
                    assert sentinel not in member_text, (
                        f"{sentinel!r} leaked into {member_name} on {label}"
                    )

        layers = _layers_from_archive(archive_path)
        receipts = [
            layer
            for layer in layers.values()
            if layer.get("kind") == "governance" and layer.get("subtype") == "projection_receipt"
        ]
        assert len(receipts) == 1
        assert receipts[0]["target_projection"] == label
        assert len(receipts[0]["stripped_disclosure_ids"]) >= 2

        all_layers_text = json.dumps(layers)
        assert "kept-public-direct" in all_layers_text
        assert "kept-curation-note" in all_layers_text
        assert "Curated display summary" in all_layers_text


def test_auditum_export_uses_only_public_auditum_apis():
    source_path = ROOT / "src" / "khipu" / "auditum_export.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("auditum"):
            for alias in node.names:
                assert not alias.name.startswith("_"), f"Private auditum import: {alias.name}"
        if isinstance(node, ast.Attribute):
            assert node.attr != "__wrapped__", (
                "Must not bypass auditum transactions via __wrapped__"
            )
            if isinstance(node.value, ast.Name) and node.value.id == "auditum":
                assert not node.attr.startswith("_"), f"Private auditum attribute: {node.attr}"


def _release(station, record, wav_sha, audience="editorial", **extra):
    return record_release(
        station,
        asset_id=record["audio"]["asset_id"],
        record_id=record["akousma_id"],
        authorized_by="owner",
        audience=audience,
        basis="reviewed audio",
        content_sha256=wav_sha,
        record_sha256=digest(record),
        expires_at="2099-01-01T00:00:00Z",
        **extra,
    )


def test_exact_metadata_and_review_scope_for_each_projection(tmp_path):
    from akousmata_app import publication

    store, record, wav, wav_sha = _seed_store(tmp_path / "akousmata")
    station = tmp_path / "station"
    rid = record["akousma_id"]
    _release(station, record, wav_sha)
    with store:
        options = dict(research_registry=[], audio_releases=station)
        with pytest.raises(AuditumExportError, match="review"):
            export_encounter_auditum(store, rid, **options)
        review = _review(store, rid)
        for changed in (
            {"approved": False},
            {"fields": ["summary"]},
            {"reviewer_group": "wrong"},
            {"reviewed_profiles": []},
            {"overlays_sha256": "0" * 64},
        ):
            with pytest.raises(AuditumExportError):
                export_encounter_auditum(
                    store, rid, disclosure_review={**review, **changed}, **options
                )
        for projection in ("full", "thin"):
            with pytest.raises(AuditumExportError):
                export_encounter_auditum(
                    store,
                    rid,
                    target_projection=projection,
                    disclosure_review=_review(store, rid, projection),
                    **options,
                )
        approved = _review(store, rid, "thin")
        descriptor = {
            "id": "m0",
            "status": "external",
            "sha256": wav_sha,
            "bytes": 0,
            "mime": "audio/wav",
            "resolvers": ["cas:sha256:" + wav_sha],
            "duration_ms": 150.0,
            "sample_rate_hz": 16000,
            "channels": 1,
        }
        approved["approved_external"] = [auditum.sha256_jcs_hex(descriptor)]
        thin = export_encounter_auditum(
            store, rid, target_projection="thin", disclosure_review=approved, **options
        )
        assert not thin["audio_included"] and thin["media"] == [descriptor]
        public = {**_review(store, rid, audience="public"), "fields": ["summary"]}
        with pytest.raises(AuditumExportError):
            export_encounter_auditum(
                store, rid, audience="public", disclosure_review=public, **options
            )
        publication.grant(store, rid, ["summary"])
        result = export_encounter_auditum(
            store, rid, audience="public", disclosure_review=public, **options
        )
        assert not result["audio_included"] and wav not in result["bytes"]
        with zipfile.ZipFile(io.BytesIO(result["bytes"])) as archive:
            data = b"".join(archive.read(item) for item in archive.namelist())
            assert b"Rain on a tin roof" in data
            assert b"private-yard" not in data and b"live-input" not in data
        editorial_grants.revoke(
            store, rid, reviewer_group="reviewers", authorized_by="owner", basis="withdrawn"
        )
        with pytest.raises(AuditumExportError, match="current"):
            export_encounter_auditum(store, rid, disclosure_review=review, **options)


@pytest.mark.parametrize("match", ["record_id", "asset_id", "sha256", "overlay"])
def test_authoritative_research_restriction(tmp_path, match):
    store, record, wav, wav_sha = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    station = tmp_path / "station"
    _release(station, record, wav_sha)
    registry = [{"id": "rs_" + "1" * 24, "sha256": "f" * 64}]
    with store:
        if match == "overlay":
            store.append_overlay(
                rid,
                kind="annotation",
                payload={"akousmata_curation": {"tags_set": ["research_sample"]}},
            )
        else:
            registry[0][match] = {
                "record_id": rid,
                "asset_id": record["audio"]["asset_id"],
                "sha256": "sha256:" + wav_sha,
            }[match]
        result = export_encounter_auditum(
            store,
            rid,
            research_registry=registry,
            disclosure_review=_review(store, rid),
            audio_releases=station,
        )
        assert result["research_sample"] and result["media"][0]["status"] == "ephemeral_local"
        assert not result["audio_included"] and wav not in result["bytes"]


def test_full_local_mode_requires_ingress_and_honors_release_policy(tmp_path):
    from dataclasses import replace

    store, record, _, wav_sha = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    station = tmp_path / "station"
    options = dict(audience="local", target_projection="full", research_registry=[])
    with store:
        with pytest.raises(AuditumExportError, match="ingress"):
            export_encounter_auditum(store, rid, **options)
        options.update(
            trusted_local=True,
            require_audio_release=True,
            disclosure_review=_local_review(store, rid),
        )
        with pytest.raises(AuditumExportError, match="no audio release"):
            export_encounter_auditum(store, rid, **options)
        release = _release(station, record, wav_sha, audience="local")
        result = export_encounter_auditum(store, rid, audio_releases=station, **options)
        assert result["audio_included"]
        for changed in (
            {"revoked": True},
            {"record_id": "akm_other"},
            {"audience": "editorial"},
            {"record_sha256": "a" * 64},
            {"content_sha256": "b" * 64},
            {"authorized_at": "2020-01-01T00:00:00Z", "expires_at": "2020-02-01T00:00:00Z"},
            {"authorized_at": "2098-01-01T00:00:00Z"},
        ):
            with pytest.raises(AuditumExportError):
                export_encounter_auditum(
                    store,
                    rid,
                    audio_releases=AudioReleases([replace(release, **changed)]),
                    **options,
                )
        for registry in (None, [{}], [{"id": "rs_x", "sha256": None}]):
            with pytest.raises(AuditumExportError):
                export_encounter_auditum(
                    store, rid, audio_releases=station, **{**options, "research_registry": registry}
                )
        store.append_overlay(rid, kind="annotation", payload={"note": "file:///private/tmp/x.wav"})
        with pytest.raises(AuditumExportError, match="Local file"):
            export_encounter_auditum(store, rid, audio_releases=station, **options)


@pytest.mark.parametrize(
    "bad",
    [
        {"resolver_uri": uri}
        for uri in (
            "file:///x",
            "https://host/%z1",
            "https://a:bad/",
            "https://[::1]/",
            "https://wrong host/",
            "https://user@example.com/",
            "https://a/<x>",
        )
    ]
    + [
        {"duration_ms": float("nan")},
        {"duration_ms": float("inf")},
        {"offset_ms": float("-inf")},
        {"logical_ids": ["id", " id "]},
        {"relative_path": "x" * 1025},
    ],
)
def test_collection_rejects_invalid_values(bad):
    lid = "sha256:" + "1" * 64
    with pytest.raises(AuditumExportError):
        build_session_collection(
            "session", encounter_entries=[{"genesis_id": lid, "head_ids": [lid], **bad}]
        )


@pytest.mark.parametrize(
    "run_changes,review_changes",
    [
        ({"status": "needs_review"}, {}),
        ({"stage": "generation"}, {}),
        ({"steps": []}, {}),
        ({"steps": [{"stage": "generation_review"}]}, {}),
        ({"steps": [{"stage": "generation_review", "at": "2025-03-01T10:30:00Z"}] * 2}, {}),
        ({"stage_started_at": None}, {}),
        ({"stage_started_at": "2025-03-01T10:10:00"}, {}),
        ({"stage_started_at": "2025-03-01T09:59:59Z"}, {}),
        ({"stage_started_at": "2025-03-01T10:31:00Z"}, {}),
        ({"stage_started_at": "2025-03-01T11:00:00Z"}, {}),
        ({"updated_at": "2025-03-01T10:29:59Z"}, {}),
        ({"updated_at": "2025-03-01T10:45:01Z"}, {}),
        ({}, {"status": "pending"}),
        ({}, {"created_at": "2025-03-01T10:14:59Z"}),
        ({}, {"created_at": "2025-03-01T10:30:01Z"}),
    ],
)
def test_lineage_requires_a_complete_consistent_review(run_changes, review_changes):
    from khipu.auditum_policy import validate_attestation

    run = _completed_review_run("akm_child")
    att = {**attest_generated_descendant(run).as_dict(), "attested_at": "2025-03-01T10:45:00Z"}
    run.update(run_changes)
    run["results"]["generation_review"].update(review_changes)
    with pytest.raises(AuditumExportError, match="receipt|chronology|timestamp"):
        validate_attestation(att, [run], "akm_child")


def test_lineage_allows_queue_wait_during_review_but_generation_must_precede_it():
    from khipu.auditum_policy import validate_attestation

    run = _completed_review_run("akm_child")
    att = {**attest_generated_descendant(run).as_dict(), "attested_at": "2025-03-01T10:45:00Z"}
    run["steps"][:0] = [
        {"stage": "generation", "at": "2025-03-01T12:15:00+02:00"},
        {"stage": "queue", "at": "2025-03-01T10:20:00Z"},
    ]
    assert validate_attestation(att, [run], "akm_child") == att
    run["steps"][0]["at"] = "2025-03-01T10:15:01Z"
    with pytest.raises(AuditumExportError, match="chronology"):
        validate_attestation(att, [run], "akm_child")


def test_lineage_receipt_needs_exact_run_and_original_timestamp(tmp_path):
    store, record, _, _ = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    run = _completed_review_run(rid)
    att = attest_generated_descendant(run).as_dict()
    att["attested_at"] = "2025-03-04T12:13:14.123456+00:00"
    with store:
        options = dict(
            trusted_local=True,
            audience="local",
            target_projection="full",
            disclosure_review=_local_review(store, rid, [att]),
            research_registry=[],
            include_audio=False,
        )
        for changed in (
            {"basis": {}},
            {"basis": {**att["basis"], "locator": "elsewhere"}},
            {"relation": "other"},
            {"attested_at": None},
            {"attested_at": "2020-01-01"},
            {"parent_record_id": "akm_other"},
        ):
            with pytest.raises(AuditumExportError):
                export_encounter_auditum(
                    store,
                    rid,
                    recorded_runs=[run],
                    lineage_attestations=[{**att, **changed}],
                    **options,
                )
        with pytest.raises(AuditumExportError):
            export_encounter_auditum(store, rid, lineage_attestations=[att], **options)
        out = tmp_path / "receipt.auditum"
        export_encounter_auditum(
            store, rid, output_path=out, recorded_runs=[run], lineage_attestations=[att], **options
        )
        layer = next(
            layer
            for layer in _layers_from_archive(out).values()
            if layer.get("annotation_type") == "attestation"
        )
        assert layer["created_at"] == "2025-03-04T12:13:14.123456Z"
        assert layer["ext"][KHIPU_PROFILE_ID] == att


def test_publication_refuses_collision_and_symlinks(tmp_path):
    from khipu.auditum_policy import publish

    target = tmp_path / "archive.auditum"
    publish(target, b"kept")
    with pytest.raises(FileExistsError):
        publish(target, b"other")
    link = tmp_path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError):
        publish(link / "outside.auditum", b"refused")
    assert not (tmp_path / "outside.auditum").exists()
    assert target.read_bytes() == b"kept"


@pytest.mark.parametrize("state", ["missing", "granted", "revoked"])
def test_public_governance_is_field_scoped(tmp_path, state):
    from akousmata_app import publication

    secret = "ungranted-asset-id"
    store, record, _, sha = _seed_store(tmp_path / "akousmata", asset_id=secret)
    rid = record["akousma_id"]
    station = tmp_path / "station"
    with store:
        publication.grant(store, rid, ["summary"])
        if state != "missing":
            # A local release can repeat ungranted fields in free-text metadata.
            record_release(
                station,
                asset_id=secret,
                record_id=rid,
                audience="public",
                authorized_by="private-operator",
                basis=f"Consent for {secret}",
                source_terms="private-terms",
                content_sha256=sha,
                record_sha256=digest(record),
                expires_at="2099-01-01T00:00:00Z",
            )
        if state == "revoked":
            _release(station, record, sha, "public", revoked=True)
        review = {**_review(store, rid, audience="public"), "fields": ["summary"]}
        options = dict(
            audience="public",
            disclosure_review=review,
            research_registry=[],
            audio_releases=station,
        )
        result = export_encounter_auditum(store, rid, **options)
        assert result["audio_included"] is (state == "granted")
        with zipfile.ZipFile(io.BytesIO(result["bytes"])) as archive:
            all_entries = b"".join(archive.read(item) for item in archive.namelist())
        for value in (
            secret,
            digest(record),
            "private-operator",
            "private-terms",
            '"asset_id"',
            '"record_sha256"',
        ):
            assert value.encode() not in all_entries
            assert value not in str(result["audio_refusal_reason"])
        if state != "granted":
            with pytest.raises(AuditumExportError) as exc:
                export_encounter_auditum(store, rid, require_audio_release=True, **options)
            assert secret not in str(exc.value)
        else:
            assert sha.encode() in all_entries


def test_local_full_always_requires_an_affirmative_review(tmp_path):
    store, record, _, _ = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    with store:
        approval = _local_review(store, rid)
        opts = dict(
            audience="local",
            target_projection="full",
            trusted_local=True,
            research_registry=[],
            include_audio=False,
        )
        with pytest.raises(AuditumExportError):
            export_encounter_auditum(store, rid, **opts)
        for review in (
            None,
            {},
            {**approval, "approved": False},
            {**approval, "owner_disclosures": None},
            {**approval, "owner_disclosures": 1},
        ):
            with pytest.raises(AuditumExportError):
                export_encounter_auditum(store, rid, disclosure_review=review, **opts)
        assert export_encounter_auditum(store, rid, disclosure_review=approval, **opts)["verified"]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "bad"},
        {"id": "rs_" + "a" * 23},
        {"id": "rs_" + "A" * 24},
        {"id": "rs_" + "a" * 24 + "\n"},
        {"sha256": "0" * 63},
        {"sha256": None},
        {"asset_id": 42},
        {"record_id": " "},
        {"audience": "public"},
        {"exportable": True},
        {"contract": "other"},
    ],
)
def test_research_registry_rejects_malformed_unrelated_rows(tmp_path, bad):
    store, record, _, sha = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    with store:
        release = _release(tmp_path / "station", record, sha)
        row = {"id": "rs_" + "a" * 24, "sha256": "0" * 64, **bad}
        with pytest.raises(AuditumExportError, match="research"):
            export_encounter_auditum(
                store,
                rid,
                disclosure_review=_review(store, rid),
                research_registry=[row],
                audio_releases=AudioReleases([release]),
            )


@pytest.mark.parametrize(
    "created,reviewed,attested",
    [
        ("2026-03-01T00:00:00Z", "2026-03-01T00:00:10Z", "2025-03-04T12:13:14.123456+00:00"),
        ("2026-03-01T00:00:00Z", "2026-03-01T00:00:10Z", "2026-03-01T02:00:05+02:00"),
        (None, "2026-03-01T00:00:10Z", "2026-03-02T00:00:00Z"),
        ("2026-03-01T00:00:00", "2026-03-01T00:00:10Z", "2026-03-02T00:00:00Z"),
        ("2026-03-01T00:00:00Z", "2026-02-01T00:00:00Z", "2026-03-02T00:00:00Z"),
    ],
)
def test_lineage_cannot_predate_the_authoritative_run_or_review(
    tmp_path, created, reviewed, attested
):
    store, record, _, _ = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    run = _completed_review_run(rid)
    run.update(created_at=created, stage_started_at="2026-03-01T00:00:05Z")
    run["steps"][0]["at"] = reviewed
    att = {**attest_generated_descendant(run).as_dict(), "attested_at": attested}
    with store, pytest.raises(AuditumExportError, match="chronology|timestamp"):
        export_encounter_auditum(
            store,
            rid,
            recorded_runs=[run],
            lineage_attestations=[att],
            disclosure_review=_review(store, rid, attestations=[att]),
            research_registry=[],
            include_audio=False,
        )


def test_current_public_release_cannot_override_a_source_revocation(tmp_path):
    from akousmata_app import publication

    from khipu.auditum_station import WorkspaceSnapshot

    store, record, _, sha = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    station = tmp_path / "station"
    bundle = tmp_path / "source.auditum.d"
    with store:
        publication.grant(store, rid, ["summary"])
        review = {**_review(store, rid, audience="public"), "fields": ["summary"]}
        _release(station, record, sha, audience="public")
        store.export_record_as_auditum(
            rid, bundle, media_release_audience="public", media_release_authority="owner"
        )
        grant = store.put_auditum(bundle)
        auditum.append_layer(
            bundle,
            {
                "kind": "governance",
                "subtype": "media_release",
                "authority": "owner",
                "media_releases": [
                    {
                        "genesis_id": grant["genesis_id"],
                        "media_sha256": sha,
                        "audience": "public",
                        "authorized_by": "owner",
                        "basis": "withdrawal",
                        "revoked": True,
                    }
                ],
            },
        )
        store.put_auditum(bundle)
    with WorkspaceSnapshot(tmp_path) as snapshot:
        assert snapshot.media_revoked(rid, sha, audience="public", for_export=True)
        with pytest.raises(AuditumExportError, match="Source media authorization"):
            export_encounter_auditum(
                snapshot,
                rid,
                audience="public",
                disclosure_review=review,
                audio_releases=station,
                research_registry=[],
            )


def test_lineage_timestamp_must_match_the_review_and_export_receipt(tmp_path):
    store, record, _, _ = _seed_store(tmp_path / "akousmata")
    rid = record["akousma_id"]
    run = _completed_review_run(rid, "2026-03-01")
    review = run["results"]["generation_review"]
    review["attested_at"] = "2026-03-02T10:00:00Z"
    att = {**attest_generated_descendant(run).as_dict(), "attested_at": review["attested_at"]}
    with store:
        for when, receipt_time in (
            ("2026-03-02T10:00:01Z", "2026-03-03T00:00:00Z"),
            (review["attested_at"], "2026-03-02T09:59:59Z"),
        ):
            supplied = {**att, "attested_at": when}
            with pytest.raises(AuditumExportError, match="chronology"):
                export_encounter_auditum(
                    store,
                    rid,
                    recorded_runs=[run],
                    receipt_time=receipt_time,
                    lineage_attestations=[supplied],
                    research_registry=[],
                    disclosure_review=_review(store, rid, attestations=[supplied]),
                )
