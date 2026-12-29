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
    summary: str = "Rain on a tin roof in a courtyard",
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
        summary=summary,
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
    assert collection["collection_kind"] == "session_weave"
    assert collection["missing_member_policy"] == "surface_absence"
    assert collection["created_at"] == "2026-12-28T06:30:00Z"
    assert len(collection["members"]) == 2
    assert all(m["status"] == "present" for m in collection["members"])
    assert collection["members"][0]["start_utc"] == "2026-12-28T06:00:00Z"
    assert [m["role"] for m in collection["moves"]] == ["listening", "listening", "decision"]
    assert collection["moves"][2]["decision_outcome"] == "relisten_same"
    assert collection["ext"][KHIPU_PROFILE_ID]["decision_records"][0]["move"] == "relisten_same"

    auditum.validate_collection(collection)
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
    for module_name in ("auditum_export.py", "auditum_collection.py", "auditum_station.py"):
        source_path = ROOT / "src" / "khipu" / module_name
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("auditum"):
                for alias in node.names:
                    assert not alias.name.startswith("_"), (
                        f"Private auditum import in {module_name}: {alias.name}"
                    )
            if isinstance(node, ast.Attribute):
                assert node.attr != "__wrapped__", (
                    f"Must not bypass auditum transactions via __wrapped__ in {module_name}"
                )
                if isinstance(node.value, ast.Name) and node.value.id == "auditum":
                    assert not node.attr.startswith("_"), (
                        f"Private auditum attribute in {module_name}: {node.attr}"
                    )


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


def test_session_weave_honest_absence_and_fail_closed_policy():
    g_present = "sha256:" + "1" * 64
    h_present = "sha256:" + "a" * 64
    g_withheld = "sha256:" + "9" * 64
    h_withheld = "sha256:" + "e" * 64
    g_forgotten = "sha256:" + "8" * 64

    entries = [
        {
            "genesis_id": g_present,
            "head_ids": [h_present],
            "akousma_id": "akm_01PRESENT000000000000000",
            "role": "field-window",
            "start_utc": "2026-12-28T07:00:00Z",
            "duration_ms": 12000,
        },
        {
            "genesis_id": g_withheld,
            "head_ids": [h_withheld],
            "akousma_id": "akm_01WITHHELD_SECRET_ID0000",
            "logical_ids": ["urn:sfl:akousma:akm_01WITHHELD_SECRET_ID0000"],
            "relative_path": "encounters/withheld.auditum",
            "resolver_uri": "https://example.org/encounters/withheld.auditum",
            "status": "withheld",
            "absence_reason": "Editorial disclosure withheld",
            "role": "relisten",
            "start_utc": "2026-12-28T07:00:15Z",
        },
        {
            "genesis_id": g_forgotten,
            "head_ids": ["sha256:" + "f" * 64],
            "akousma_id": "akm_01FORGOTTEN_SECRET_ID000",
            "status": "forgotten",
            "absence_reason": "Participant withdrew consent",
            "start_utc": "2026-12-28T07:00:30Z",
        },
        {
            "status": "unavailable",
            "start_utc": "2026-12-28T07:00:45Z",
        },
    ]

    collection = build_session_collection(
        "sess-absence-01",
        created_at="2026-12-28T07:01:00Z",
        encounter_entries=entries,
        ties=[
            {
                "from_genesis_id": g_present,
                "to_genesis_id": g_withheld,
                "from_layer_id": h_present,
                "to_layer_id": h_withheld,
                "from_time_range_ms": [1000, 2500],
                "relation_type": "followed_by",
            }
        ],
    )
    auditum.validate_collection(collection)
    assert collection["collection_kind"] == "session_weave"
    assert collection["missing_member_policy"] == "surface_absence"

    m_present, m_withheld, m_forgotten, m_unavailable = collection["members"]
    assert m_present["status"] == "present"
    assert m_present["head_ids"] == [h_present]
    assert "absence_reason" not in m_present

    assert m_withheld["status"] == "withheld"
    assert m_withheld["absence_reason"] == "Editorial disclosure withheld"
    assert m_withheld["genesis_id"] != g_withheld  # withheld digest is shielded in editorial export
    assert m_forgotten["status"] == "forgotten"
    assert m_forgotten["absence_reason"] == "Participant withdrew consent"
    assert m_unavailable["status"] == "unavailable"
    assert m_unavailable["absence_reason"]

    for absent in (m_withheld, m_forgotten, m_unavailable):
        for forbidden_key in ("head_ids", "logical_ids", "relative_path", "resolver_uri"):
            assert forbidden_key not in absent

    # Ties referencing a shielded withheld member remap cleanly and drop absent layer digests.
    tie = collection["ties"][0]
    assert tie["from_genesis_id"] == g_present
    assert tie["to_genesis_id"] == m_withheld["genesis_id"]
    assert tie["from_layer_id"] == h_present
    assert "to_layer_id" not in tie
    assert tie["from_time_range_ms"] == [1000.0, 2500.0]

    serialized = json.dumps(collection)
    for leaked in (
        g_withheld,
        h_withheld,
        "akm_01WITHHELD_SECRET_ID0000",
        "akm_01FORGOTTEN_SECRET_ID000",
        "encounters/withheld.auditum",
        "https://example.org/encounters/withheld.auditum",
    ):
        assert leaked not in serialized

    # fail_closed rejects any non-present member via auditum.validate_collection.
    with pytest.raises(AuditumExportError):
        build_session_collection(
            "sess-absence-01",
            created_at="2026-12-28T07:01:00Z",
            encounter_entries=entries,
            missing_member_policy="fail_closed",
        )


def test_session_weave_ordered_moves_and_semantic_rejections():
    g1 = "sha256:" + "1" * 64
    h1 = "sha256:" + "a" * 64
    g2 = "sha256:" + "2" * 64
    h2 = "sha256:" + "b" * 64
    g_undeclared = "sha256:" + "7" * 64

    # 1. Derived moves sort chronologically including fractional seconds (.5Z after Z)
    derived = build_session_collection(
        "sess-order-01",
        created_at="2026-12-28T08:05:00Z",
        encounter_entries=[
            {
                "genesis_id": g1,
                "head_ids": [h1],
                "akousma_id": "akm_01STEP1",
                "role": "field-window",
                "start_utc": "2026-12-28T08:00:00Z",
            },
            {
                "genesis_id": g2,
                "head_ids": [h2],
                "akousma_id": "akm_01STEP2",
                "role": "generation",
                "start_utc": "2026-12-28T08:00:01Z",
            },
        ],
        decision_records=[
            {
                "contract": "khipu/decision-record/v1",
                "id": "dec_step_1",
                "timestamp": "2026-12-28T08:00:00.5Z",
                "move": "generate",
                "outcome": {"record": "akm_01STEP2"},
                "reasoning": "Contrastive sounding after quiet courtyard window",
            }
        ],
    )
    auditum.validate_collection(derived)
    assert [(m["role"], m["timestamp"]) for m in derived["moves"]] == [
        ("listening", "2026-12-28T08:00:00Z"),
        ("decision", "2026-12-28T08:00:00.5Z"),
        ("sounding", "2026-12-28T08:00:01Z"),
    ]
    assert derived["moves"][1]["move_id"] == "dec_step_1"
    assert derived["moves"][1]["genesis_id"] == g2
    assert derived["moves"][1]["decision_outcome"] == "generate"

    # 2. Explicit moves cover all five v1.0-draft2 roles and stage aliases
    explicit = build_session_collection(
        "sess-explicit-moves",
        created_at="2026-12-28T08:10:00Z",
        encounter_entries=[
            {"genesis_id": g1, "head_ids": [h1]},
            {"genesis_id": g2, "head_ids": [h2]},
        ],
        moves=[
            {
                "move_id": "m-listen",
                "role": "listening",
                "timestamp": "2026-12-28T08:00:00Z",
                "genesis_id": g1,
                "layer_id": h1,
                "summary": "Initial listening window",
            },
            {
                "stage": "retrieval",
                "timestamp": "2026-12-28T08:00:05Z",
                "genesis_id": g1,
                "summary": "Retrieved related courtyard archive",
            },
            {
                "role": "decision",
                "timestamp": "2026-12-28T08:00:10Z",
                "genesis_id": g1,
                "decision_outcome": "generate",
            },
            {
                "stage": "generation",
                "timestamp": "2026-12-28T08:00:20Z",
                "genesis_id": g2,
                "layer_id": h2,
            },
            {
                "stage": "generation_review",
                "timestamp": "2026-12-28T08:00:30Z",
                "genesis_id": g2,
                "decision_outcome": "approved",
            },
        ],
    )
    auditum.validate_collection(explicit)
    assert [m["role"] for m in explicit["moves"]] == [
        "listening",
        "reasoning",
        "decision",
        "sounding",
        "evaluation",
    ]
    assert explicit["moves"][0]["move_id"] == "m-listen"
    assert explicit["moves"][1]["move_id"] == "move-002"

    # 3. Semantic and schema rejections enforced via validate_collection
    base_entries = [{"genesis_id": g1, "head_ids": [h1]}]
    for kwargs in (
        {"encounter_entries": [{"genesis_id": g1, "head_ids": [h1], "absence_reason": "bogus"}]},
        {"encounter_entries": [{"genesis_id": g1, "status": "forgotten", "absence_reason": "   "}]},
        {"encounter_entries": [{"genesis_id": g1, "status": "bogus", "head_ids": [h1]}]},
        {
            "encounter_entries": [
                {"genesis_id": g1, "head_ids": [h1]},
                {"genesis_id": g1, "status": "withheld"},
            ]
        },
        {
            "encounter_entries": base_entries,
            "ties": [
                {"from_genesis_id": g1, "to_genesis_id": g_undeclared, "relation_type": "follows"}
            ],
        },
        {
            "encounter_entries": base_entries,
            "ties": [
                {
                    "from_genesis_id": g1,
                    "to_genesis_id": g1,
                    "relation_type": "echo",
                    "from_time_range_ms": [2000, 1000],
                }
            ],
        },
        {
            "encounter_entries": base_entries,
            "moves": [
                {
                    "role": "listening",
                    "timestamp": "2026-12-28T08:00:00Z",
                    "genesis_id": g_undeclared,
                }
            ],
        },
        {
            "encounter_entries": base_entries,
            "moves": [{"role": "invalid_role", "timestamp": "2026-12-28T08:00:00Z"}],
        },
        {
            "encounter_entries": base_entries,
            "moves": [{"role": "listening", "timestamp": "2026-12-28T08:00:00"}],
        },
        {
            "encounter_entries": base_entries,
            "missing_member_policy": "unknown",
        },
    ):
        with pytest.raises(AuditumExportError):
            build_session_collection("sess-bad", created_at="2026-12-28T08:00:00Z", **kwargs)


def test_session_weave_public_summary_only_zero_leak():
    g_pub = "sha256:" + "1" * 64
    h_pub = "sha256:" + "a" * 64
    l_internal = "sha256:" + "c" * 64
    g_secret = "sha256:" + "9" * 64
    h_secret = "sha256:" + "d" * 64

    entries = [
        {
            "genesis_id": g_pub,
            "head_ids": [h_pub],
            "akousma_id": "akm_01PUBLIC0000000000000000",
            "logical_ids": [
                "urn:sfl:akousma:akm_01PUBLIC0000000000000000",
                "urn:internal:asset:UNGRANTED-ASSET-ID",
            ],
            "role": "field-window",
            "summary": "Rain on a tin roof",
            "start_utc": "2026-12-28T09:00:00Z",
            "duration_ms": 15000,
        },
        {
            "genesis_id": g_secret,
            "head_ids": [h_secret],
            "akousma_id": "akm_01WITHHELD_PRIVATE_ID000",
            "logical_ids": ["urn:sfl:akousma:akm_01WITHHELD_PRIVATE_ID000"],
            "relative_path": "encounters/private-yard.auditum",
            "status": "withheld",
            "absence_reason": "Withheld UNGRANTED-ASSET-ID at private-yard",
            "role": "private-yard-window",
            "start_utc": "2026-12-28T09:00:20Z",
            "duration_ms": 9999,
        },
    ]
    decisions = [
        {
            "contract": "khipu/decision-record/v1",
            "id": "dec_PRIVATE_DECISION_ID",
            "timestamp": "2026-12-28T09:00:10Z",
            "context": {
                "digest": "sha256:" + "e" * 64,
                "source_key": "folder:PRIVATE-FOLDER-KEY",
            },
            "offered": [
                {
                    "id": "near_0",
                    "move": "switch_source",
                    "label": "PRIVATE-AUDIO-FILENAME.wav",
                }
            ],
            "chosen": "near_0",
            "decider": {"kind": "router", "provider": "PRIVATE-PROVIDER"},
            "reasoning": "PRIVATE-REASONING-TEXT about UNGRANTED-ASSET-ID",
            "outcome": {
                "record": "akm_01WITHHELD_PRIVATE_ID000",
                "account_sha256": "f" * 64,
            },
        }
    ]
    ties = [
        {
            "from_genesis_id": g_pub,
            "to_genesis_id": g_secret,
            "from_layer_id": l_internal,
            "to_layer_id": h_secret,
            "from_time_range_ms": [0, 5000],
            "to_time_range_ms": [0, 3000],
            "relation_type": "follows",
            "note": "PRIVATE-TIE-NOTE mentioning UNGRANTED-ASSET-ID",
        }
    ]

    # 1. Derived moves in summary-only public export
    public_col = build_session_collection(
        "sess-public-01",
        title="Public Courtyard Session",
        description="Public summary of a courtyard weave.",
        created_at="2026-12-28T09:05:00Z",
        encounter_entries=entries,
        decision_records=decisions,
        ties=ties,
        audience="public",
        disclosed_fields=["summary"],
    )
    auditum.validate_collection(public_col)
    assert public_col["collection_kind"] == "session_weave"
    assert public_col["missing_member_policy"] == "surface_absence"
    assert public_col["description"] == "Public summary of a courtyard weave."
    assert public_col["members"][0]["logical_ids"] == [
        "urn:sfl:akousma:akm_01PUBLIC0000000000000000"
    ]
    assert "duration_ms" not in public_col["members"][0]  # audio_metadata not granted
    assert public_col["members"][1]["status"] == "withheld"
    assert set(public_col["members"][1].keys()) == {"genesis_id", "status", "absence_reason"}
    assert public_col["moves"][0]["summary"] == "Rain on a tin roof"
    assert any(
        m["role"] == "decision" and m.get("decision_outcome") == "switch_source"
        for m in public_col["moves"]
    )
    assert "decision_records" not in public_col["ext"][KHIPU_PROFILE_ID]
    assert public_col["ext"][KHIPU_PROFILE_ID]["decision_count"] == 1

    # 2. Explicit moves in summary-only public export also scrub private/ungranted fields
    public_explicit = build_session_collection(
        "sess-public-01",
        created_at="2026-12-28T09:05:00Z",
        encounter_entries=entries,
        decision_records=decisions,
        ties=ties,
        moves=[
            {
                "move_id": "dec_PRIVATE_MOVE_ID_1",
                "role": "listening",
                "timestamp": "2026-12-28T09:00:00Z",
                "genesis_id": g_pub,
                "layer_id": l_internal,
                "summary": "Rain on a tin roof",
                "private_note": "PRIVATE-EXTRA-FIELD",
            },
            {
                "move_id": "dec_PRIVATE_MOVE_ID_2",
                "role": "reasoning",
                "timestamp": "2026-12-28T09:00:05Z",
                "genesis_id": g_pub,
                "summary": "PRIVATE-REASONING-SUMMARY",
            },
            {
                "move_id": "dec_PRIVATE_MOVE_ID_3",
                "role": "decision",
                "timestamp": "2026-12-28T09:00:10Z",
                "genesis_id": g_secret,
                "layer_id": h_secret,
                "decision_outcome": "PRIVATE-CANDIDATE-FILENAME.wav",
                "summary": "PRIVATE-DECISION-SUMMARY",
            },
        ],
        audience="public",
        disclosed_fields=["summary"],
    )
    auditum.validate_collection(public_explicit)
    assert [m["move_id"] for m in public_explicit["moves"]] == [
        "move-001",
        "move-002",
        "move-003",
    ]
    assert public_explicit["moves"][0]["summary"] == "Rain on a tin roof"
    assert "layer_id" not in public_explicit["moves"][0]
    assert "summary" not in public_explicit["moves"][1]
    assert "summary" not in public_explicit["moves"][2]
    assert "decision_outcome" not in public_explicit["moves"][2]
    assert "layer_id" not in public_explicit["moves"][2]

    secrets = (
        g_secret,
        h_secret,
        l_internal,
        "UNGRANTED-ASSET-ID",
        "akm_01WITHHELD_PRIVATE_ID000",
        "private-yard",
        "dec_PRIVATE_DECISION_ID",
        "dec_PRIVATE_MOVE_ID",
        "PRIVATE-FOLDER-KEY",
        "PRIVATE-AUDIO-FILENAME.wav",
        "PRIVATE-PROVIDER",
        "PRIVATE-REASONING-TEXT",
        "PRIVATE-REASONING-SUMMARY",
        "PRIVATE-DECISION-SUMMARY",
        "PRIVATE-CANDIDATE-FILENAME.wav",
        "PRIVATE-EXTRA-FIELD",
        "PRIVATE-TIE-NOTE",
        "e" * 64,
        "f" * 64,
        "2026-12-28T09:00:20Z",
        "9999",
    )
    for doc in (public_col, public_explicit):
        dumped = json.dumps(doc)
        for secret in secrets:
            assert secret not in dumped, f"Leaked {secret!r} into public session_weave"

    # 3. Default public call (no disclosed_fields) omits summary & description fail-closed
    minimal_public = build_session_collection(
        "sess-public-min",
        description="Should not leak without summary grant",
        created_at="2026-12-28T09:05:00Z",
        encounter_entries=entries,
        audience="public",
    )
    auditum.validate_collection(minimal_public)
    assert "description" not in minimal_public
    assert all("summary" not in m for m in minimal_public["moves"])

    # 4. Ungranted projection field names fail closed in public mode
    with pytest.raises(AuditumExportError, match="disclosed_fields"):
        build_session_collection(
            "sess-public-bad",
            created_at="2026-12-28T09:05:00Z",
            encounter_entries=entries,
            audience="public",
            disclosed_fields=["asset_id"],
        )


def test_draft2_model_native_embedding_export_and_review_boundary(tmp_path):
    from akousmata_app import publication

    space = {
        "model": "laion/larger_clap_general",
        "revision": "ada0c23a36c4e8582805bb38fec3905903f18b41",
        "preprocessing_sha256": "45c177e763967b5846c3335cde454610919ebe36de26740800d7541502ca4058",
        "dimensions": 4,
        "pooling": "projected L2",
        "metric": "cosine",
    }
    store = AkousmataStore(tmp_path / "akousmata")
    record = new_akousma(
        audio={"asset_id": "seg_embed_001"},
        originating_app="oida",
        source_type="recorded",
        origin="live-input",
        summary="Courtyard rain with float32 embedding",
        tags=["rain"],
        listening={
            "clap": {
                "summary": "Steady rain broadband noise",
                "payload": {
                    "listening_mode": "signal-inspection",
                    "context_policy": "independent",
                    "embedding": {"space": space, "vector": [0.5, 0.5, 0.5, 0.5]},
                },
            }
        },
    )
    record["provenance"]["consent_status"] = "owned"
    rid = store.put(record)
    _grant(store, record)
    publication.grant(store, rid, ["summary"])

    local_out = tmp_path / "embed-local.auditum"
    editorial_unapproved = tmp_path / "embed-editorial-stripped.auditum"
    editorial_approved = tmp_path / "embed-editorial-approved.auditum"
    pub_out = tmp_path / "embed-public.auditum"
    with store:
        local_res = export_encounter_auditum(
            store,
            rid,
            output_path=local_out,
            target_projection="full",
            audience="local",
            trusted_local=True,
            disclosure_review=_local_review(store, rid),
            research_registry=[],
            include_audio=False,
        )
        assert local_res["verified"] is True
        extracted = auditum.extract_embeddings(local_out)
        assert len(extracted) == 1
        assert extracted[0].space_id == auditum.embedding_space_id(space)
        emb_sha = extracted[0].feature_ref["sha256"]

        # Editorial redacted export without approved_feature strips unapproved float32 embeddings
        ed_stripped = export_encounter_auditum(
            store,
            rid,
            output_path=editorial_unapproved,
            target_projection="redacted",
            audience="editorial",
            disclosure_review=_review(store, rid),
            research_registry=[],
            include_audio=False,
        )
        assert ed_stripped["verified"] is True
        assert auditum.extract_embeddings(editorial_unapproved) == []

        # Explicit approved_feature review retains the verified float32 embedding on editorial export
        approved_review = {**_review(store, rid), "approved_feature": [emb_sha]}
        ed_approved = export_encounter_auditum(
            store,
            rid,
            output_path=editorial_approved,
            target_projection="redacted",
            audience="editorial",
            disclosure_review=approved_review,
            research_registry=[],
            include_audio=False,
        )
        assert ed_approved["verified"] is True
        ed_extracted = auditum.extract_embeddings(editorial_approved)
        assert len(ed_extracted) == 1
        assert ed_extracted[0].space_id == auditum.embedding_space_id(space)

        # Public summary-only export contains zero float32 embedding features
        pub_review = {**_review(store, rid, audience="public"), "fields": ["summary"]}
        pub_res = export_encounter_auditum(
            store,
            rid,
            output_path=pub_out,
            target_projection="redacted",
            audience="public",
            disclosure_review=pub_review,
            research_registry=[],
            include_audio=False,
        )
        assert pub_res["verified"] is True
        assert auditum.extract_embeddings(pub_out) == []


def test_session_weave_blocks_cross_member_withheld_identity_leakage():
    g_pub = "sha256:" + "1" * 64
    h_pub = "sha256:" + "a" * 64
    g_withheld_hex = "9" * 64
    h_withheld_hex = "d" * 64
    g_withheld = f"sha256:{g_withheld_hex}"
    h_withheld = f"sha256:{h_withheld_hex}"
    akm_pub = "akm_01PUBLIC_MEMBER000000000"
    akm_withheld = "akm_01WITHHELD_MEMBER0000000"

    withheld_entry = {
        "genesis_id": g_withheld,
        "head_ids": [h_withheld],
        "akousma_id": akm_withheld,
        "logical_ids": [f"urn:sfl:akousma:{akm_withheld}"],
        "status": "withheld",
        "absence_reason": "Withheld private encounter",
    }

    # 1. Present member's logical_ids cannot retain a withheld member's Akousma URN on public export
    public_col = build_session_collection(
        "sess-cross-urn",
        created_at="2026-12-28T10:00:00Z",
        audience="public",
        disclosed_fields=["summary"],
        encounter_entries=[
            {
                "genesis_id": g_pub,
                "head_ids": [h_pub],
                "akousma_id": akm_pub,
                "logical_ids": [
                    f"urn:sfl:akousma:{akm_pub}",
                    f"urn:sfl:akousma:{akm_withheld}",
                ],
                "resolver_uri": f"cas:sha256:{g_pub.removeprefix('sha256:')}",
            },
            withheld_entry,
        ],
    )
    auditum.validate_collection(public_col)
    assert public_col["members"][0]["logical_ids"] == [f"urn:sfl:akousma:{akm_pub}"]
    assert public_col["members"][0]["resolver_uri"] == f"cas:sha256:{'1' * 64}"
    dumped = json.dumps(public_col)
    assert akm_withheld not in dumped
    assert g_withheld_hex not in dumped
    assert h_withheld_hex not in dumped

    # Present member without own akousma_id derives empty public logical_ids (never keeps foreign URN)
    no_akm_pub = build_session_collection(
        "sess-cross-urn-no-akm",
        created_at="2026-12-28T10:00:00Z",
        audience="public",
        encounter_entries=[
            {
                "genesis_id": g_pub,
                "head_ids": [h_pub],
                "logical_ids": [f"urn:sfl:akousma:{akm_withheld}"],
            },
            withheld_entry,
        ],
    )
    auditum.validate_collection(no_akm_pub)
    assert "logical_ids" not in no_akm_pub["members"][0]
    assert akm_withheld not in json.dumps(no_akm_pub)

    # 2. Cross-member protected digests/URNs in head_ids, resolver_uri, relative_path, ties, or moves fail closed
    base_pub = {"genesis_id": g_pub, "head_ids": [h_pub], "akousma_id": akm_pub}
    for bad_pub, extra_kwargs in (
        ({**base_pub, "head_ids": [h_pub, g_withheld]}, {}),
        ({**base_pub, "head_ids": [h_pub, h_withheld]}, {}),
        ({**base_pub, "resolver_uri": f"cas:sha256:{g_withheld_hex}"}, {}),
        ({**base_pub, "resolver_uri": f"cas:sha256:{h_withheld_hex}"}, {}),
        ({**base_pub, "resolver_uri": f"cas:sha256:{'5' * 64}"}, {}),
        ({**base_pub, "resolver_uri": f"https://example.org/enc/{g_withheld_hex}.auditum"}, {}),
        ({**base_pub, "resolver_uri": f"https://example.org/enc/{akm_withheld}.auditum"}, {}),
        ({**base_pub, "relative_path": f"encounters/{g_withheld_hex}.auditum"}, {}),
        ({**base_pub, "relative_path": f"encounters/{akm_withheld}.auditum"}, {}),
        (
            base_pub,
            {
                "ties": [
                    {
                        "from_genesis_id": g_pub,
                        "to_genesis_id": g_pub,
                        "from_layer_id": h_withheld,
                        "relation_type": "echo",
                    }
                ]
            },
        ),
        (
            base_pub,
            {
                "moves": [
                    {
                        "role": "listening",
                        "timestamp": "2026-12-28T10:00:00Z",
                        "genesis_id": g_pub,
                        "layer_id": h_withheld,
                    }
                ]
            },
        ),
    ):
        with pytest.raises(AuditumExportError):
            build_session_collection(
                "sess-cross-reject",
                created_at="2026-12-28T10:00:00Z",
                audience="public",
                disclosed_fields=["summary"],
                encounter_entries=[bad_pub, withheld_entry],
                **extra_kwargs,
            )


def test_session_weave_public_suppresses_reasoning_and_decision_summaries_on_derived_moves():
    g1 = "sha256:" + "1" * 64
    h1 = "sha256:" + "a" * 64
    g2 = "sha256:" + "2" * 64
    h2 = "sha256:" + "b" * 64
    g3 = "sha256:" + "3" * 64
    h3 = "sha256:" + "c" * 64

    collection = build_session_collection(
        "sess-derived-summary-scope",
        created_at="2026-12-28T10:05:00Z",
        audience="public",
        disclosed_fields=["summary"],
        encounter_entries=[
            {
                "genesis_id": g1,
                "head_ids": [h1],
                "role": "field-window",
                "start_utc": "2026-12-28T10:00:00Z",
                "summary": "Public listening summary",
            },
            {
                "genesis_id": g2,
                "head_ids": [h2],
                "role": "reasoning",
                "start_utc": "2026-12-28T10:00:10Z",
                "summary": "PRIVATE-DERIVED-REASONING-SUMMARY",
            },
            {
                "genesis_id": g3,
                "head_ids": [h3],
                "role": "decision",
                "start_utc": "2026-12-28T10:00:20Z",
                "summary": "PRIVATE-DERIVED-DECISION-SUMMARY",
            },
        ],
    )
    auditum.validate_collection(collection)
    assert [(m["role"], m.get("summary")) for m in collection["moves"]] == [
        ("listening", "Public listening summary"),
        ("reasoning", None),
        ("decision", None),
    ]
    dumped = json.dumps(collection)
    assert "Public listening summary" in dumped
    assert "PRIVATE-DERIVED-REASONING-SUMMARY" not in dumped
    assert "PRIVATE-DERIVED-DECISION-SUMMARY" not in dumped


def test_session_weave_rejects_contradictory_raw_absent_members_before_projection():
    g_dup = "sha256:" + "9" * 64
    g_pub = "sha256:" + "1" * 64
    h_pub = "sha256:" + "a" * 64

    # Duplicate public withheld entries with different absence reasons fail closed
    for conflicting_pair in (
        [
            {"genesis_id": g_dup, "status": "withheld", "absence_reason": "Reason A"},
            {"genesis_id": g_dup, "status": "withheld", "absence_reason": "Reason B"},
        ],
        [
            {"genesis_id": g_dup, "status": "withheld", "absence_reason": "Reason A"},
            {"genesis_id": g_dup, "status": "withheld"},
        ],
        [
            {"genesis_id": g_dup, "status": "withheld", "absence_reason": "Same reason"},
            {"genesis_id": g_dup, "status": "forgotten", "absence_reason": "Same reason"},
        ],
        [
            {"akousma_id": "akm_DUP01", "status": "withheld", "absence_reason": "Reason A"},
            {"akousma_id": "akm_DUP01", "status": "withheld", "absence_reason": "Reason B"},
        ],
    ):
        for audience in ("public", "editorial"):
            with pytest.raises(AuditumExportError, match="Conflicting"):
                build_session_collection(
                    "sess-conflict",
                    created_at="2026-12-28T10:00:00Z",
                    audience=audience,
                    encounter_entries=[
                        {"genesis_id": g_pub, "head_ids": [h_pub]},
                        *conflicting_pair,
                    ],
                )

    # Consistent duplicate visits with identical status and absence_reason remain valid and share one placeholder
    consistent = build_session_collection(
        "sess-consistent-dup",
        created_at="2026-12-28T10:00:00Z",
        audience="public",
        encounter_entries=[
            {"genesis_id": g_pub, "head_ids": [h_pub]},
            {"genesis_id": g_dup, "status": "withheld", "absence_reason": "Same reason"},
            {"genesis_id": g_dup, "status": "withheld", "absence_reason": "Same reason"},
        ],
    )
    auditum.validate_collection(consistent)
    assert consistent["members"][1]["genesis_id"] == consistent["members"][2]["genesis_id"]
    assert g_dup not in json.dumps(consistent)


def test_session_weave_preserves_nanoseconds_and_sorts_explicit_and_projected_moves():
    g1 = "sha256:" + "1" * 64
    h1 = "sha256:" + "a" * 64
    g2 = "sha256:" + "2" * 64
    h2 = "sha256:" + "b" * 64
    g_withheld = "sha256:" + "9" * 64

    # 1. Explicit moves sort stably by exact 9-digit nanosecond UTC instants without truncation
    explicit = build_session_collection(
        "sess-nano-explicit",
        created_at="2026-12-28T11:00:00.123456789Z",
        encounter_entries=[
            {"genesis_id": g1, "head_ids": [h1]},
            {"genesis_id": g2, "head_ids": [h2]},
        ],
        moves=[
            {
                "move_id": "m-half",
                "role": "evaluation",
                "timestamp": "2026-12-28T10:00:00.5Z",
                "genesis_id": g2,
            },
            {
                "move_id": "m-ns9",
                "role": "sounding",
                "timestamp": "2026-12-28T12:00:00.000000009+02:00",
                "genesis_id": g2,
            },
            {
                "move_id": "m-ns1-first",
                "role": "reasoning",
                "timestamp": "2026-12-28T10:00:00.000000001Z",
                "genesis_id": g1,
            },
            {
                "move_id": "m-ns1-second",
                "role": "decision",
                "timestamp": "2026-12-28T10:00:00.000000001Z",
                "genesis_id": g1,
            },
            {
                "move_id": "m-whole",
                "role": "listening",
                "timestamp": "2026-12-28T10:00:00Z",
                "genesis_id": g1,
            },
        ],
    )
    auditum.validate_collection(explicit)
    assert explicit["created_at"] == "2026-12-28T11:00:00.123456789Z"
    assert [(m["move_id"], m["timestamp"]) for m in explicit["moves"]] == [
        ("m-whole", "2026-12-28T10:00:00Z"),
        ("m-ns1-first", "2026-12-28T10:00:00.000000001Z"),
        ("m-ns1-second", "2026-12-28T10:00:00.000000001Z"),
        ("m-ns9", "2026-12-28T10:00:00.000000009Z"),
        ("m-half", "2026-12-28T10:00:00.5Z"),
    ]

    # 2. Derived moves also preserve full 9-digit nanosecond timestamps and ordering
    derived = build_session_collection(
        "sess-nano-derived",
        created_at="2026-12-28T11:00:00Z",
        encounter_entries=[
            {
                "genesis_id": g1,
                "head_ids": [h1],
                "role": "field-window",
                "start_utc": "2026-12-28T10:00:00.000000005Z",
            },
            {
                "genesis_id": g2,
                "head_ids": [h2],
                "role": "generation",
                "start_utc": "2026-12-28T10:00:00.000000002Z",
            },
        ],
        decision_records=[
            {
                "contract": "khipu/decision-record/v1",
                "id": "dec_ns3",
                "timestamp": "2026-12-28T10:00:00.000000003Z",
                "move": "continue",
            }
        ],
    )
    auditum.validate_collection(derived)
    assert [(m["role"], m["timestamp"]) for m in derived["moves"]] == [
        ("sounding", "2026-12-28T10:00:00.000000002Z"),
        ("decision", "2026-12-28T10:00:00.000000003Z"),
        ("listening", "2026-12-28T10:00:00.000000005Z"),
    ]

    # 3. Public projection re-sorts explicit moves AFTER replacing withheld move timestamps
    projected = build_session_collection(
        "sess-public-resort",
        created_at="2026-12-28T10:05:00Z",
        audience="public",
        encounter_entries=[
            {"genesis_id": g1, "head_ids": [h1]},
            {"genesis_id": g_withheld, "status": "withheld"},
            {"genesis_id": g2, "head_ids": [h2]},
        ],
        moves=[
            {"role": "listening", "timestamp": "2026-12-28T10:00:00Z", "genesis_id": g1},
            {"role": "decision", "timestamp": "2026-12-28T10:00:05Z", "genesis_id": g_withheld},
            {"role": "sounding", "timestamp": "2026-12-28T10:00:10Z", "genesis_id": g2},
        ],
    )
    auditum.validate_collection(projected)
    assert [(m["move_id"], m["role"], m["timestamp"]) for m in projected["moves"]] == [
        ("move-001", "listening", "2026-12-28T10:00:00Z"),
        ("move-002", "sounding", "2026-12-28T10:00:10Z"),
        ("move-003", "decision", "2026-12-28T10:05:00Z"),
    ]
    assert "2026-12-28T10:00:05Z" not in json.dumps(projected)


def test_session_weave_blocks_withheld_custom_urns_and_shared_locators():
    g_pub = "sha256:" + "1" * 64
    h_pub = "sha256:" + "a" * 64
    g_withheld = "sha256:" + "9" * 64
    custom_urn = "urn:example:private-encounter:42"
    custom_tag = "private-vault-token-77"
    withheld_rel = "encounters/secret-room.auditum"
    withheld_uri = "https://example.org/vault/secret-room.auditum"

    withheld_entry = {
        "genesis_id": g_withheld,
        "status": "withheld",
        "absence_reason": "Restricted vault artifact",
        "logical_ids": [custom_urn, custom_tag],
        "relative_path": withheld_rel,
        "resolver_uri": withheld_uri,
    }
    base_pub = {
        "genesis_id": g_pub,
        "head_ids": [h_pub],
        "akousma_id": "akm_01PUB_OK000000000000000",
    }

    # Each vector embedding a withheld custom URN, custom logical_id, relative_path,
    # or normalized HTTPS resolver_uri into a public export fails closed.
    for pub_override, extra_kwargs in (
        ({**base_pub, "summary": f"Heard after {custom_urn} in courtyard"}, {}),
        ({**base_pub, "summary": f"Mentioned {custom_tag} briefly"}, {}),
        ({**base_pub, "resolver_uri": f"https://example.org/lookup?ref={custom_urn}"}, {}),
        (
            {
                **base_pub,
                "resolver_uri": "https://example.org/lookup?ref=urn%3Aexample%3Aprivate-encounter%3A42",
            },
            {},
        ),
        ({**base_pub, "relative_path": withheld_rel}, {}),
        ({**base_pub, "resolver_uri": withheld_uri}, {}),
        ({**base_pub, "resolver_uri": "https://EXAMPLE.ORG:443/vault/secret-room.auditum"}, {}),
        (
            base_pub,
            {
                "moves": [
                    {
                        "role": "listening",
                        "timestamp": "2026-12-28T10:00:00Z",
                        "genesis_id": g_pub,
                        "summary": f"See {withheld_uri} for background",
                    }
                ]
            },
        ),
    ):
        with pytest.raises(AuditumExportError):
            build_session_collection(
                "sess-custom-urn-block",
                created_at="2026-12-28T10:00:00Z",
                audience="public",
                disclosed_fields=["summary"],
                encounter_entries=[pub_override, withheld_entry],
                **extra_kwargs,
            )

    # Distinct, non-withheld locators and clean summary pass cleanly with zero leaks.
    clean = build_session_collection(
        "sess-custom-urn-clean",
        created_at="2026-12-28T10:00:00Z",
        audience="public",
        disclosed_fields=["summary"],
        encounter_entries=[
            {
                **base_pub,
                "summary": "Clean public courtyard rain",
                "relative_path": "encounters/public-001.auditum",
                "resolver_uri": "https://example.org/public/001.auditum",
            },
            withheld_entry,
        ],
    )
    auditum.validate_collection(clean)
    dumped = json.dumps(clean)
    for forbidden in (custom_urn, custom_tag, withheld_rel, withheld_uri, g_withheld):
        assert forbidden not in dumped


def test_session_weave_deduplicates_identical_absent_entries_by_akousma_id_without_genesis():
    g_pub = "sha256:" + "1" * 64
    h_pub = "sha256:" + "a" * 64
    akm_absent = "akm_01ABSENT_NO_GENESIS00000"

    collection = build_session_collection(
        "sess-absent-akm-dedup",
        created_at="2026-12-28T12:00:00Z",
        audience="public",
        encounter_entries=[
            {"genesis_id": g_pub, "head_ids": [h_pub], "akousma_id": "akm_01PUB_KEEP00000000000"},
            {"akousma_id": akm_absent, "status": "withheld", "absence_reason": "Policy"},
            {"akousma_id": akm_absent, "status": "withheld", "absence_reason": "Policy"},
            {"status": "unavailable"},
            {"status": "unavailable"},
        ],
        moves=[
            {"role": "listening", "timestamp": "2026-12-28T11:59:00Z", "genesis_id": g_pub},
            {"role": "decision", "timestamp": "2026-12-28T11:59:30Z", "akousma_id": akm_absent},
        ],
    )
    auditum.validate_collection(collection)

    # Identical repeated absent entries sharing akousma_id deduplicate to ONE member,
    # while anonymous absent entries (no genesis_id, no akousma_id) keep distinct placeholders.
    assert len(collection["members"]) == 4
    m_pub, m_akm_absent, m_anon_1, m_anon_2 = collection["members"]
    assert m_pub["status"] == "present"
    assert m_akm_absent["status"] == "withheld"
    assert m_anon_1["status"] == "unavailable"
    assert m_anon_2["status"] == "unavailable"
    assert m_anon_1["genesis_id"] != m_anon_2["genesis_id"]

    # Explicit move targeting akousma_id resolves unambiguously to that single placeholder
    decision_move = next(m for m in collection["moves"] if m["role"] == "decision")
    assert decision_move["genesis_id"] == m_akm_absent["genesis_id"]
    assert akm_absent not in json.dumps(collection)

    # Placeholder is deterministic and independent of list position
    reordered = build_session_collection(
        "sess-absent-akm-dedup",
        created_at="2026-12-28T12:00:00Z",
        audience="public",
        encounter_entries=[
            {"akousma_id": akm_absent, "status": "withheld", "absence_reason": "Policy"},
            {"genesis_id": g_pub, "head_ids": [h_pub], "akousma_id": "akm_01PUB_KEEP00000000000"},
        ],
    )
    auditum.validate_collection(reordered)
    assert reordered["members"][0]["genesis_id"] == m_akm_absent["genesis_id"]

    # Conflicting status or absence_reason on the same akousma_id without genesis_id still fails closed
    for bad_second in (
        {"akousma_id": akm_absent, "status": "forgotten", "absence_reason": "Policy"},
        {"akousma_id": akm_absent, "status": "withheld", "absence_reason": "Different reason"},
    ):
        with pytest.raises(AuditumExportError, match="Conflicting"):
            build_session_collection(
                "sess-absent-akm-conflict",
                created_at="2026-12-28T12:00:00Z",
                audience="public",
                encounter_entries=[
                    {"genesis_id": g_pub, "head_ids": [h_pub]},
                    {"akousma_id": akm_absent, "status": "withheld", "absence_reason": "Policy"},
                    bad_second,
                ],
            )


def test_session_weave_unambiguous_absent_placeholders_and_contradictory_move_rejection():
    g_pub = "sha256:" + "1" * 64
    h_pub = "sha256:" + "a" * 64
    g_pub_2 = "sha256:" + "2" * 64
    h_pub_2 = "sha256:" + "b" * 64
    g_withheld = "sha256:" + "9" * 64
    akm_pub = "akm_01PUB_MOVE000000000000"
    akm_pub_2 = "akm_01PUB_MOVE200000000000"
    akm_withheld = "akm_01WITHHELD_MOVE0000000"
    akm_forgotten = "akm_01FORGOTTEN_MOVE000000"

    # 1. Distinct (session_id, akousma_id) pairs with colons must NEVER produce identical placeholders
    col_a = build_session_collection(
        "a:b",
        created_at="2026-12-28T12:00:00Z",
        audience="public",
        encounter_entries=[{"akousma_id": "c", "status": "withheld"}],
    )
    col_b = build_session_collection(
        "a",
        created_at="2026-12-28T12:00:00Z",
        audience="public",
        encounter_entries=[{"akousma_id": "b:c", "status": "withheld"}],
    )
    auditum.validate_collection(col_a)
    auditum.validate_collection(col_b)
    assert col_a["members"][0]["genesis_id"] != col_b["members"][0]["genesis_id"]

    # Index-based placeholder with colon-bearing session_id also cannot collide with akousma placeholder
    col_idx = build_session_collection(
        "sess",
        created_at="2026-12-28T12:00:00Z",
        audience="public",
        encounter_entries=[{"status": "withheld"}],
    )
    col_akm_zero = build_session_collection(
        "sess",
        created_at="2026-12-28T12:00:00Z",
        audience="public",
        encounter_entries=[{"akousma_id": "0", "status": "withheld"}],
    )
    assert col_idx["members"][0]["genesis_id"] != col_akm_zero["members"][0]["genesis_id"]

    # 2. Contradictory move pairing present genesis_id with absent/withheld/forgotten/other akousma_id fails closed
    entries = [
        {"genesis_id": g_pub, "head_ids": [h_pub], "akousma_id": akm_pub},
        {"genesis_id": g_pub_2, "head_ids": [h_pub_2], "akousma_id": akm_pub_2},
        {"genesis_id": g_withheld, "status": "withheld", "akousma_id": akm_withheld},
        {"status": "forgotten", "akousma_id": akm_forgotten},
    ]
    for bad_move in (
        {
            "role": "listening",
            "timestamp": "2026-12-28T12:00:00Z",
            "genesis_id": g_pub,
            "akousma_id": akm_withheld,
            "summary": "MUST-NOT-SURVIVE-ON-CONTRADICTORY-MOVE",
        },
        {
            "role": "listening",
            "timestamp": "2026-12-28T12:00:00Z",
            "genesis_id": g_pub,
            "akousma_id": akm_forgotten,
            "summary": "MUST-NOT-SURVIVE-ON-CONTRADICTORY-MOVE",
        },
        {
            "role": "listening",
            "timestamp": "2026-12-28T12:00:00Z",
            "genesis_id": g_withheld,
            "akousma_id": akm_pub,
            "summary": "MUST-NOT-SURVIVE-ON-CONTRADICTORY-MOVE",
        },
        {
            "role": "listening",
            "timestamp": "2026-12-28T12:00:00Z",
            "genesis_id": g_pub,
            "akousma_id": akm_pub_2,
            "summary": "Conflicting present member pair",
        },
        {
            "role": "listening",
            "timestamp": "2026-12-28T12:00:00Z",
            "genesis_id": g_pub,
            "akousma_id": "akm_01UNDECLARED000000000",
            "summary": "Undeclared akousma_id on present move",
        },
    ):
        for audience in ("public", "editorial"):
            with pytest.raises(AuditumExportError, match="conflicting|does not match"):
                build_session_collection(
                    "sess-contradictory-move",
                    created_at="2026-12-28T12:05:00Z",
                    audience=audience,
                    disclosed_fields=["summary"],
                    encounter_entries=entries,
                    moves=[bad_move],
                )

    # Consistent move specifying BOTH matching genesis_id and akousma_id succeeds (and suppresses summary if absent)
    ok = build_session_collection(
        "sess-consistent-move",
        created_at="2026-12-28T12:05:00Z",
        audience="public",
        disclosed_fields=["summary"],
        encounter_entries=entries,
        moves=[
            {
                "role": "listening",
                "timestamp": "2026-12-28T12:00:00Z",
                "genesis_id": g_pub,
                "akousma_id": akm_pub,
                "summary": "Valid present summary",
            },
            {
                "role": "listening",
                "timestamp": "2026-12-28T12:00:05Z",
                "genesis_id": g_withheld,
                "akousma_id": akm_withheld,
                "summary": "PRIVATE-WITHHELD-MOVE-SUMMARY",
            },
        ],
    )
    auditum.validate_collection(ok)
    assert ok["moves"][0]["summary"] == "Valid present summary"
    assert "summary" not in ok["moves"][1]
    assert "PRIVATE-WITHHELD-MOVE-SUMMARY" not in json.dumps(ok)

    # Contradictory decision_record pairing present genesis_id with withheld record also fails closed
    with pytest.raises(AuditumExportError, match="conflicting"):
        build_session_collection(
            "sess-contradictory-decision",
            created_at="2026-12-28T12:05:00Z",
            audience="public",
            encounter_entries=entries,
            decision_records=[
                {
                    "contract": "khipu/decision-record/v1",
                    "move": "continue",
                    "genesis_id": g_pub,
                    "outcome": {"record": akm_withheld},
                }
            ],
        )

    # Conflicting akousma_ids on the same encounter genesis_id also fails closed
    with pytest.raises(AuditumExportError, match="Conflicting"):
        build_session_collection(
            "sess-conflicting-gid-akm",
            created_at="2026-12-28T12:05:00Z",
            audience="public",
            encounter_entries=[
                {"genesis_id": g_pub, "head_ids": [h_pub], "akousma_id": akm_pub},
                {"genesis_id": g_pub, "head_ids": [h_pub], "akousma_id": akm_pub_2},
            ],
        )


def test_session_weave_validates_contradictory_decision_records_with_explicit_moves():
    g_pub_1 = "sha256:" + "1" * 64
    h_pub_1 = "sha256:" + "a" * 64
    g_pub_2 = "sha256:" + "2" * 64
    h_pub_2 = "sha256:" + "b" * 64
    g_withheld = "sha256:" + "9" * 64
    g_undeclared = "sha256:" + "7" * 64
    akm_pub_1 = "akm_01PUB_DEC1000000000000"
    akm_pub_2 = "akm_01PUB_DEC2000000000000"
    akm_withheld = "akm_01WITHHELD_DEC00000000"
    akm_forgotten = "akm_01FORGOTTEN_DEC0000000"
    akm_unavailable = "akm_01UNAVAILABLE_DEC00000"

    entries = [
        {"genesis_id": g_pub_1, "head_ids": [h_pub_1], "akousma_id": akm_pub_1},
        {"genesis_id": g_pub_2, "head_ids": [h_pub_2], "akousma_id": akm_pub_2},
        {"genesis_id": g_withheld, "status": "withheld", "akousma_id": akm_withheld},
        {"status": "forgotten", "akousma_id": akm_forgotten},
        {"status": "unavailable", "akousma_id": akm_unavailable},
    ]
    valid_explicit_moves = [
        {
            "role": "listening",
            "timestamp": "2026-12-28T12:00:00Z",
            "genesis_id": g_pub_1,
            "akousma_id": akm_pub_1,
            "summary": "Valid present listening window",
        }
    ]

    # Even when valid explicit moves are supplied, contradictory decision_records
    # MUST fail closed across both public and editorial projections.
    for bad_decision in (
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "genesis_id": g_pub_1,
            "akousma_id": akm_withheld,
        },
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "genesis_id": g_pub_1,
            "outcome": {"record": akm_forgotten},
        },
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "genesis_id": g_pub_1,
            "record_id": akm_unavailable,
        },
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "genesis_id": g_pub_1,
            "akousma_id": akm_pub_2,
        },
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "genesis_id": g_pub_1,
            "outcome": {"record": akm_pub_2},
        },
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "record_id": akm_pub_1,
            "outcome": {"record": akm_pub_2},
        },
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "genesis_id": g_undeclared,
        },
        {
            "contract": "khipu/decision-record/v1",
            "move": "continue",
            "genesis_id": g_pub_1,
            "outcome": {"record": "akm_01UNDECLARED_DEC000000"},
        },
    ):
        for audience in ("public", "editorial"):
            with pytest.raises(AuditumExportError, match="conflicting|undeclared|does not match"):
                build_session_collection(
                    "sess-mixed-contradictory-decisions",
                    created_at="2026-12-28T12:05:00Z",
                    audience=audience,
                    disclosed_fields=["summary"],
                    encounter_entries=entries,
                    moves=valid_explicit_moves,
                    decision_records=[bad_decision],
                )

    # Consistent decision_records paired with valid explicit moves still succeed cleanly
    for audience in ("public", "editorial"):
        ok = build_session_collection(
            "sess-mixed-consistent-decisions",
            created_at="2026-12-28T12:05:00Z",
            audience=audience,
            disclosed_fields=["summary"],
            encounter_entries=entries,
            moves=valid_explicit_moves,
            decision_records=[
                {
                    "contract": "khipu/decision-record/v1",
                    "move": "continue",
                    "genesis_id": g_pub_1,
                    "outcome": {"record": akm_pub_1},
                }
            ],
        )
        auditum.validate_collection(ok)


def test_draft3_cohort_versions_and_collection_schema_parity():
    from importlib.metadata import version

    from auditum._schemas import SCHEMAS

    assert version("auditum") == "0.3.0"
    assert version("akousma") == "0.13.0"
    assert version("akousmata") == "0.12.0"
    pinned = json.loads((ROOT / "src/khipu/collection.schema.json").read_text(encoding="utf-8"))
    assert pinned == SCHEMAS["collection"]


def test_public_encounter_subject_uses_granted_sanitized_summary_or_fallback(tmp_path):
    from akousmata_app import publication

    # 1. Granted summary becomes encounter.subject without leaking private fields.
    store, record, _, sha = _seed_store(
        tmp_path / "s1",
        asset_id="private_asset_777",
        location={"lat": 6.2442, "lon": -75.5812, "label": "secret-rooftop", "source": "gps"},
    )
    rid = record["akousma_id"]
    station = tmp_path / "st1"
    with store:
        publication.grant(store, rid, ["summary", "tags"])
        record_release(
            station,
            asset_id="private_asset_777",
            record_id=rid,
            audience="public",
            authorized_by="private-op",
            basis="Consent for public summary test",
            source_terms="private-terms",
            content_sha256=sha,
            record_sha256=digest(record),
            expires_at="2099-01-01T00:00:00Z",
        )
        review = {**_review(store, rid, audience="public"), "fields": ["summary"]}
        res = export_encounter_auditum(
            store,
            rid,
            audience="public",
            disclosure_review=review,
            research_registry=[],
            audio_releases=station,
        )
    archive_path = tmp_path / "public-summary.auditum"
    archive_path.write_bytes(res["bytes"])
    assert auditum.verify(archive_path, verify_signatures=False).ok
    layers = _layers_from_archive(archive_path)
    assert layers[res["genesis_id"]]["subject"] == "Rain on a tin roof in a courtyard"
    raw_all = json.dumps(layers)
    for forbidden in (
        "private_asset_777",
        "secret-rooftop",
        digest(record),
        "private-op",
        "private-terms",
    ):
        assert forbidden not in raw_all

    # 2. Ungranted summary (tags-only grant) falls back to "Public encounter".
    store2, record2, _, _ = _seed_store(tmp_path / "s2", asset_id="asset_tags_only")
    rid2 = record2["akousma_id"]
    with store2:
        publication.grant(store2, rid2, ["tags"])
        review2 = {**_review(store2, rid2, audience="public"), "fields": ["tags"]}
        res2 = export_encounter_auditum(
            store2,
            rid2,
            audience="public",
            disclosure_review=review2,
            research_registry=[],
        )
    archive2 = tmp_path / "public-tags-only.auditum"
    archive2.write_bytes(res2["bytes"])
    assert _layers_from_archive(archive2)[res2["genesis_id"]]["subject"] == "Public encounter"

    # 3. Empty/whitespace summary falls back to "Public encounter".
    store3, record3, _, _ = _seed_store(tmp_path / "s3")
    record3["summary"] = "   \n\t  "
    with store3:
        store3.put(record3)
        rid3 = record3["akousma_id"]
        publication.grant(store3, rid3, ["summary"])
        review3 = {**_review(store3, rid3, audience="public"), "fields": ["summary"]}
        res3 = export_encounter_auditum(
            store3,
            rid3,
            audience="public",
            disclosure_review=review3,
            research_registry=[],
        )
    archive3 = tmp_path / "public-empty.auditum"
    archive3.write_bytes(res3["bytes"])
    assert _layers_from_archive(archive3)[res3["genesis_id"]]["subject"] == "Public encounter"

    # 4. Summary containing ungranted asset ID or record digest falls back to "Public encounter"
    # and the ungranted asset ID must not survive anywhere in the exported archive.
    store4, record4, _, _ = _seed_store(tmp_path / "s4", asset_id="secret_asset_leak_99")
    record4["summary"] = "Captured with secret_asset_leak_99 in studio"
    record4["tags"] = ["courtyard", "secret_asset_leak_99"]
    with store4:
        store4.put(record4)
        rid4 = record4["akousma_id"]
        publication.grant(store4, rid4, ["summary", "tags"])
        review4 = {**_review(store4, rid4, audience="public"), "fields": ["summary", "tags"]}
        res4 = export_encounter_auditum(
            store4,
            rid4,
            audience="public",
            disclosure_review=review4,
            research_registry=[],
        )
    archive4 = tmp_path / "public-guarded.auditum"
    archive4.write_bytes(res4["bytes"])
    assert _layers_from_archive(archive4)[res4["genesis_id"]]["subject"] == "Public encounter"
    with zipfile.ZipFile(archive4) as zf4:
        raw_archive4 = b"".join(zf4.read(name) for name in zf4.namelist())
    assert b"secret_asset_leak_99" not in raw_archive4
    assert digest(record4).encode() not in raw_archive4
    assert b"courtyard" in raw_archive4

    # 5. Granted subject field is used when summary is not granted.
    store5 = AkousmataStore(tmp_path / "s5")
    wav5 = _wav_bytes()
    sha5 = hashlib.sha256(wav5).hexdigest()
    uri5 = store5.put_audio(wav5, ext="wav")
    record5 = new_akousma(
        audio={
            "asset_id": "asset_subj_005",
            "uri": uri5,
            "content_hash": sha5,
            "duration_seconds": 0.15,
            "sample_rate": 16000,
            "channels": 1,
        },
        originating_app="oida",
        source_type="recorded",
        origin="live-input",
        summary="Ungranted summary text",
        tags=["bells"],
    )
    record5["subject"] = "Morning bells over the plaza"
    record5["provenance"]["consent_status"] = "owned"
    with store5:
        store5.put(record5)
        rid5 = record5["akousma_id"]
        publication.grant(store5, rid5, ["subject"])
        review5 = {**_review(store5, rid5, audience="public"), "fields": ["subject"]}
        res5 = export_encounter_auditum(
            store5,
            rid5,
            audience="public",
            disclosure_review=review5,
            research_registry=[],
        )
    archive5 = tmp_path / "public-subject-field.auditum"
    archive5.write_bytes(res5["bytes"])
    assert (
        _layers_from_archive(archive5)[res5["genesis_id"]]["subject"]
        == "Morning bells over the plaza"
    )


def test_loopback_fast_path_streams_auditum_and_enforces_all_gates(
    tmp_path, monkeypatch, auditum_station
):
    from akousmata_app import publication

    from khipu.station_feed import OwnerReads

    station, client = auditum_station
    workspace = station.parent
    store, record, _, wav_sha = _seed_store(workspace / "akousmata")
    rid = record["akousma_id"]
    reviews = station / "auditum-reviews"
    reviews.mkdir()
    (reviews / f"{rid}.editorial.redacted.json").write_text(json.dumps(_review(store, rid)))
    store.close()
    record_release(
        station,
        asset_id="seg_khipu_001",
        record_id=rid,
        audience="editorial",
        authorized_by="eme",
        basis="fast path release",
        content_sha256=wav_sha,
        record_sha256=digest(record),
        expires_at="2099-01-01T00:00:00Z",
    )

    fast_url = f"/api/owner/station/auditum/records/{rid}"
    head = client.head(fast_url)
    assert head.status_code == 200, head.text
    assert head.headers["content-type"] == "application/vnd.auditum+zip"
    assert head.headers["x-auditum-verified"] == "true"
    assert head.headers["x-auditum-audience"] == "editorial"

    resp = client.get(fast_url)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/vnd.auditum+zip"
    assert hashlib.sha256(resp.content).hexdigest() == resp.headers["x-auditum-archive-sha256"]
    assert int(resp.headers["content-length"]) == len(resp.content)
    # Fast-path must NOT persist a copy or legacy ZIP.
    assert not (station / "feed" / "auditums").exists()
    out = tmp_path / "fast-path.auditum"
    out.write_bytes(resp.content)
    assert auditum.verify(out, verify_signatures=False).ok

    # Same gates as POST /export:
    assert (
        client.get(fast_url, params={"audience": "local", "projection": "full"}).status_code == 409
    )
    assert client.get(fast_url, params={"audience": "public"}).status_code == 409
    assert client.get(fast_url, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.get(fast_url, headers={"X-Khipu-Agent": "assistant"}).status_code == 403
    assert client.get("/api/owner/station/auditum/records/bad!id").status_code == 400
    assert client.get("/api/owner/station/auditum/records/akm_MISSING").status_code == 404

    with monkeypatch.context() as mp:
        mp.setattr(OwnerReads, "visibility", lambda self, ids: dict.fromkeys(ids, "withheld"))
        assert client.get(fast_url).status_code == 409

    # Public fast-path uses granted sanitized summary.
    with AkousmataStore(workspace / "akousmata") as reopened:
        publication.grant(reopened, rid, ["summary"])
        pub_review = {**_review(reopened, rid, audience="public"), "fields": ["summary"]}
        (reviews / f"{rid}.public.redacted.json").write_text(json.dumps(pub_review))
    pub_resp = client.get(fast_url, params={"audience": "public", "include_audio": "false"})
    assert pub_resp.status_code == 200, pub_resp.text
    pub_out = tmp_path / "fast-path-public.auditum"
    pub_out.write_bytes(pub_resp.content)
    pub_layers = _layers_from_archive(pub_out)
    assert (
        pub_layers[pub_resp.headers["x-auditum-genesis-id"]]["subject"]
        == "Rain on a tin roof in a courtyard"
    )

    # Removing review immediately blocks fast-path.
    (reviews / f"{rid}.editorial.redacted.json").unlink()
    assert client.get(fast_url).status_code == 409


def test_session_weave_endpoint_valid_and_fail_closed(tmp_path, monkeypatch, auditum_station):
    from akousmata_app import publication

    from khipu import control
    from khipu.station_feed import OwnerReads

    station, client = auditum_station
    workspace = station.parent
    store = AkousmataStore(workspace / "akousmata")
    wav = _wav_bytes()
    wav_sha = hashlib.sha256(wav).hexdigest()
    uri = store.put_audio(wav, ext="wav")

    def make_rec(summary: str, asset: str):
        rec = new_akousma(
            audio={
                "asset_id": asset,
                "uri": uri,
                "content_hash": wav_sha,
                "duration_seconds": 0.15,
                "sample_rate": 16000,
                "channels": 1,
            },
            originating_app="oida",
            source_type="recorded",
            origin="live-input",
            summary=summary,
            tags=["field"],
            location={"lat": 6.2, "lon": -75.5, "label": "private-yard-loc", "source": "gps"},
        )
        rec["provenance"]["consent_status"] = "owned"
        store.put(rec)
        _grant(store, rec)
        return rec

    rec_a = make_rec("Morning river sound", "asset_a_001")
    rec_b = make_rec("Evening wind in trees", "asset_b_002")
    rec_leak = make_rec("Recorded via secret_weave_asset_88 in yard", "secret_weave_asset_88")
    rec_forgotten = make_rec("Forgotten capture", "asset_f_003")
    rec_unreviewed = make_rec("Unreviewed capture", "asset_u_004")
    id_a, id_b, id_leak, id_f, id_u = (
        rec_a["akousma_id"],
        rec_b["akousma_id"],
        rec_leak["akousma_id"],
        rec_forgotten["akousma_id"],
        rec_unreviewed["akousma_id"],
    )
    reviews = station / "auditum-reviews"
    reviews.mkdir()
    for rid in (id_a, id_b, id_leak):
        (reviews / f"{rid}.editorial.redacted.json").write_text(json.dumps(_review(store, rid)))
        publication.grant(store, rid, ["summary"])
        (reviews / f"{rid}.public.redacted.json").write_text(
            json.dumps({**_review(store, rid, audience="public"), "fields": ["summary"]})
        )
    store.forget(id_f)
    store.close()

    run_svc = control.RunService(station / "control", {}, lambda *a, **kw: {})
    run_ok = {
        "id": "run_ok_01",
        "status": "complete",
        "stage": "complete",
        "created_at": "2026-03-01T10:00:00Z",
        "stage_started_at": "2026-03-01T10:01:00Z",
        "updated_at": "2026-03-01T10:02:00Z",
        "steps": [{"stage": "listening", "at": "2026-03-01T10:01:30Z"}],
        "results": {"record_id": id_b},
    }
    run_interrupted = {
        "id": "run_int_02",
        "status": "needs_review",
        "stage": "generation_review",
        "created_at": "2026-03-01T11:00:00Z",
        "stage_started_at": "2026-03-01T11:01:00Z",
        "steps": [],
        "results": {"record_id": id_a, "generation_review": {"status": "complete"}},
    }
    run_bad_chrono = {
        "id": "run_bad_03",
        "status": "complete",
        "stage": "complete",
        "created_at": "2026-03-01T12:00:00Z",
        "stage_started_at": "2026-03-01T11:59:00Z",
        "steps": [],
        "results": {"record_id": id_a},
    }
    run_conflict = {
        "id": "run_conf_04",
        "status": "complete",
        "stage": "complete",
        "created_at": "2026-03-01T13:00:00Z",
        "stage_started_at": "2026-03-01T13:01:00Z",
        "steps": [],
        "results": {"record_id": id_a, "akousma_id": id_b},
    }
    for run in (run_ok, run_interrupted, run_bad_chrono, run_conflict):
        run_svc.save(run)

    url = "/api/owner/station/auditum/session-weave"

    # 1. Valid editorial weave combining akousma_ids + completed run_id.
    resp = client.post(
        url,
        json={"session_id": "sess-weave-1", "akousma_ids": [id_a], "run_ids": ["run_ok_01"]},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["verified"] is True
    assert data["member_count"] == 2
    col = data["collection"]
    assert col["schema"] == "auditum.collection/1"
    assert col["collection_kind"] == "session_weave"
    auditum.validate_collection(col)

    # 2. format="collection" returns raw canonical JSON attachment.
    dl = client.post(
        url,
        json={
            "session_id": "sess-weave-dl",
            "akousma_ids": [id_a, id_b],
            "format": "collection",
        },
    )
    assert dl.status_code == 200, dl.text
    assert dl.headers["x-auditum-collection-schema"] == "auditum.collection/1"
    auditum.validate_collection(dl.json())

    # 3. Public weave strips private fields, scrubs ungranted asset IDs across summaries/titles/
    # descriptions, and shields absent identity under surface_absence.
    pub = client.post(
        url,
        json={
            "session_id": "sess-weave-pub",
            "title": "Walk with secret_weave_asset_88",
            "description": "Contains secret_weave_asset_88",
            "akousma_ids": [id_a, id_leak, id_f],
            "audience": "public",
            "missing_member_policy": "surface_absence",
        },
    )
    assert pub.status_code == 200, pub.text
    pub_col = pub.json()["collection"]
    auditum.validate_collection(pub_col)
    pub_text = json.dumps(pub_col)
    for forbidden in (
        id_f,
        "private-yard-loc",
        "asset_a_001",
        "asset_b_002",
        "asset_f_003",
        "secret_weave_asset_88",
        digest(rec_a),
        digest(rec_leak),
    ):
        assert forbidden not in pub_text
    assert any(m["status"] == "forgotten" for m in pub_col["members"])

    # Session ID embedding an ungranted asset ID fails closed on public audience.
    assert (
        client.post(
            url,
            json={
                "session_id": "sess-secret_weave_asset_88",
                "akousma_ids": [id_leak],
                "audience": "public",
            },
        ).status_code
        == 409
    )

    # 4. Default fail_closed rejects forgotten or missing members.
    assert client.post(url, json={"akousma_ids": [id_a, id_f]}).status_code == 409
    assert client.post(url, json={"akousma_ids": [id_a, "akm_MISSING"]}).status_code == 404

    # 5. Unauthorized, interrupted, contradictory, and forged-approval inputs ALWAYS fail closed.
    assert (
        client.post(
            url,
            json={"akousma_ids": [id_a, id_u], "missing_member_policy": "surface_absence"},
        ).status_code
        == 409
    )
    for bad_run in ("run_int_02", "run_bad_03", "run_conf_04", "run_missing"):
        assert (
            client.post(
                url,
                json={"run_ids": [bad_run], "missing_member_policy": "surface_absence"},
            ).status_code
            == 409
        )
    assert client.post(url, json={"akousma_ids": [id_a], "trusted_local": True}).status_code == 400
    assert (
        client.post(
            url, json={"akousma_ids": [id_a]}, headers={"sec-fetch-site": "cross-site"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            url, json={"akousma_ids": [id_a]}, headers={"X-Khipu-Agent": "assistant"}
        ).status_code
        == 403
    )
    with monkeypatch.context() as mp:
        mp.setattr(OwnerReads, "visibility", lambda self, ids: dict.fromkeys(ids, "withheld"))
        assert (
            client.post(
                url,
                json={"akousma_ids": [id_a], "missing_member_policy": "surface_absence"},
            ).status_code
            == 409
        )


def test_audio_only_refusal_emits_media_scoped_gate_and_control_ids(tmp_path):
    import re

    media_gates = {
        "media",
        "media_release",
        "media_export",
        "audio",
        "audio_release",
        "audio_export",
    }
    media_ctrl_re = re.compile(
        r"^(?:media|audio)(?:[._:-](?:release|export|withheld|embed|bytes|stream))?(?:[._:-][a-z0-9._-]+)?$"
    )

    # 1. Missing audio release produces a media-only refusal layer.
    store, record, _, _ = _seed_store(tmp_path / "r1")
    rid = record["akousma_id"]
    with store:
        res = export_encounter_auditum(
            store,
            rid,
            audience="editorial",
            target_projection="redacted",
            disclosure_review=_review(store, rid),
            research_registry=[],
            include_audio=True,
            require_audio_release=False,
        )
    out1 = tmp_path / "audio-refusal.auditum"
    out1.write_bytes(res["bytes"])
    assert auditum.verify(out1, verify_signatures=False).ok
    refusals = [
        layer
        for layer in _layers_from_archive(out1).values()
        if layer.get("kind") == "governance" and layer.get("subtype") == "refusal"
    ]
    assert len(refusals) == 1
    assert refusals[0]["gate"] in media_gates
    assert refusals[0]["gate"] == "media_release"
    assert refusals[0]["control_ids"] == ["media.release.withheld"]
    assert all(media_ctrl_re.fullmatch(cid) for cid in refusals[0]["control_ids"])

    # 2. Research sample refusal also carries explicit media-scoped refusal metadata.
    store2, record2, _, sha2 = _seed_store(tmp_path / "r2", asset_id="rs_audio_002")
    rid2 = record2["akousma_id"]
    with store2:
        res2 = export_encounter_auditum(
            store2,
            rid2,
            audience="editorial",
            target_projection="redacted",
            disclosure_review=_review(store2, rid2),
            research_registry=[
                {
                    "id": "rs_" + "a" * 24,
                    "contract": "oida/research-sample/v1",
                    "audience": "local",
                    "exportable": False,
                    "sha256": sha2,
                    "record_id": rid2,
                }
            ],
            include_audio=True,
        )
    out2 = tmp_path / "research-refusal.auditum"
    out2.write_bytes(res2["bytes"])
    assert auditum.verify(out2, verify_signatures=False).ok
    refusals2 = [
        layer
        for layer in _layers_from_archive(out2).values()
        if layer.get("kind") == "governance" and layer.get("subtype") == "refusal"
    ]
    assert len(refusals2) == 1
    assert refusals2[0]["gate"] == "media_release"
    assert refusals2[0]["control_ids"] == ["media.export.ephemeral_local"]
    assert all(media_ctrl_re.fullmatch(cid) for cid in refusals2[0]["control_ids"])


@pytest.fixture
def managed_handoff(tmp_path, monkeypatch, auditum_station):
    from khipu.workspace import WorkspaceRegistry

    registry = WorkspaceRegistry(tmp_path / "managed")
    registry.ensure_defaults()
    context = registry.publish_active("testing")
    station = context.paths["station"]
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(station))
    monkeypatch.setenv("AKOUSMATA_PATH", str(context.paths["akousmata"]))
    reviews = station / "auditum-reviews"
    reviews.mkdir(parents=True)
    ids = []
    for asset, summary, tags in (
        ("seg_rain", "Rain on the roof", ["rain"]),
        ("seg_wind", "Wind in the reeds", ["research_sample"]),
    ):
        store, record, _, _ = _seed_store(
            context.paths["akousmata"], asset_id=asset, summary=summary, tags=tags
        )
        with store:
            rid = record["akousma_id"]
            ids.append(rid)
            (reviews / f"{rid}.editorial.redacted.json").write_text(json.dumps(_review(store, rid)))
    app = create_app(
        tmp_path / "static",
        owner_urls={"oida": "http://127.0.0.1:5191", "germ": "http://127.0.0.1:5192"},
        workspace_context=context,
        workspace_registry=registry,
    )
    headers = {"X-Khipu-Workspace": context.id, "X-Khipu-Generation": context.generation}
    return context, TestClient(app, client=LOOPBACK, headers=headers), ids


def test_germ_handoff_uses_active_binding_and_reviewed_members(managed_handoff, monkeypatch):
    from email import policy
    from email.parser import BytesParser

    from khipu import auditum_station
    from khipu.compatibility import workspace_headers

    context, client, ids = managed_handoff
    path = "/api/owner/station/auditum/germ-handoff"
    options = {"germ_url": "http://127.0.0.1:5192/akousma/auditum/import", "akousma_ids": ids}
    expected = hashlib.sha256(
        json.dumps(
            ["germ", context.id, context.generation, str(context.paths["germ"].resolve())],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    received = []
    exports = []
    export = auditum_station.export_encounter_auditum

    def record_export(*args, **kwargs):
        result = export(*args, **kwargs)
        exports.append(result)
        return result

    def receive(**kwargs):
        received.append(kwargs)
        return 200, "{}"

    monkeypatch.setattr(auditum_station, "export_encounter_auditum", record_export)
    monkeypatch.setattr(auditum_station, "_post_loopback_germ", receive)
    for headers in (
        {"X-Khipu-Binding": "stale"},
        {"X-Khipu-Binding": ""},
        {**workspace_headers(context.id, context.generation, "stale"), "X-Khipu-Binding": expected},
        [("X-Khipu-Binding", expected), ("X-Khipu-Binding", "stale")],
    ):
        assert client.post(path, json=options, headers=headers).status_code == 409
    assert not exports and not received

    response = client.post(path, json=options)
    assert response.status_code == 200, response.text
    assert response.json()["member_count"] == 2
    assert len(received) == 1 and len(exports) == 2
    headers = received[0]["headers"]
    assert headers["X-Khipu-Binding"] == expected
    message = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode() + received[0]["payload"]
    )
    parts = list(message.iter_parts())
    assert [part.get_param("name", header="content-disposition") for part in parts] == [
        "mode",
        "file",
        "member_files",
        "member_files",
    ]
    collection = json.loads(parts[1].get_payload(decode=True))
    assert collection["missing_member_policy"] == "fail_closed"
    assert {m["genesis_id"] for m in collection["members"]} == {e["genesis_id"] for e in exports}
    assert [p.get_payload(decode=True) for p in parts[2:]] == [e["bytes"] for e in exports]
    assert not any(e["audio_included"] for e in exports)

    monkeypatch.setattr(
        auditum_station, "_GERM_UPLOAD_LIMIT", sum(len(e["bytes"]) for e in exports)
    )
    assert client.post(path, json=options).status_code == 413
    (context.paths["station"] / "auditum-reviews" / f"{ids[1]}.editorial.redacted.json").unlink()
    assert client.post(path, json=options).status_code == 409
    assert len(received) == 1


def test_germ_handoff_loopback_validation_and_delivery(tmp_path, auditum_station):
    import threading
    from email import policy as email_policy
    from email.parser import BytesParser
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    def parse_multipart(content_type: str, body: bytes) -> dict[str, dict]:
        raw_msg = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + body
        msg = BytesParser(policy=email_policy.default).parsebytes(raw_msg)
        assert msg.is_multipart(), content_type
        parts: dict[str, dict] = {}
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            assert isinstance(name, str)
            parts[name] = {
                "filename": part.get_filename(),
                "content_type": part.get_content_type(),
                "payload": part.get_payload(decode=True) or b"",
            }
        return parts

    station, client = auditum_station
    workspace = station.parent
    store, record, _, wav_sha = _seed_store(workspace / "akousmata")
    rid = record["akousma_id"]
    reviews = station / "auditum-reviews"
    reviews.mkdir()
    (reviews / f"{rid}.editorial.redacted.json").write_text(json.dumps(_review(store, rid)))
    store.close()
    record_release(
        station,
        asset_id="seg_khipu_001",
        record_id=rid,
        audience="editorial",
        authorized_by="eme",
        basis="germ handoff release",
        content_sha256=wav_sha,
        record_sha256=digest(record),
        expires_at="2099-01-01T00:00:00Z",
    )

    received: list[tuple[str, dict[str, str], bytes]] = []
    response_mode = {"status": 200, "location": ""}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            received.append((self.path, dict(self.headers.items()), body))
            self.send_response(response_mode["status"])
            if response_mode["location"]:
                self.send_header("Location", response_mode["location"])
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        handoff = "/api/owner/station/auditum/germ-handoff"
        germ_endpoint = f"http://127.0.0.1:{port}/akousma/auditum/import"
        ws_headers = {
            "X-Khipu-Workspace": "ws_testing",
            "X-Khipu-Generation": "gen_1",
            "X-Khipu-Binding": "bind_abc123",
        }
        secret_token = "germ-secret-fixture-token"

        # 1. Strict SSRF/loopback URL and mode rejection before any contact.
        for bad_url in (
            f"https://127.0.0.1:{port}/auditum",
            f"http://example.com:{port}/auditum",
            f"http://127.1:{port}/auditum",
            f"http://127.0.0.1.evil.test:{port}/auditum",
            "http://169.254.169.254:80/latest",
            f"http://user:pass@127.0.0.1:{port}/auditum",
            f"http://127.0.0.1:{port}/auditum?next=http://example.com",
            f"http://127.0.0.1:{port}/auditum#frag",
            "http://127.0.0.1/auditum",
            f"http://127.0.0.1:{port}/",
            f"http://[::ffff:127.0.0.1]:{port}/auditum",
            f"http://127.0.0.1:{port}/../secret",
            f"http://127.0.0.1:0{port}/auditum",
        ):
            r = client.post(handoff, json={"germ_url": bad_url, "akousma_id": rid})
            assert r.status_code == 400, (bad_url, r.text)
        assert (
            client.post(
                handoff, json={"germ_url": germ_endpoint, "akousma_id": rid, "mode": "invalid"}
            ).status_code
            == 400
        )
        assert (
            client.post(
                handoff,
                json={
                    "germ_url": germ_endpoint,
                    "kind": "session_weave",
                    "akousma_ids": [rid],
                    "mode": "sound",
                },
            ).status_code
            == 400
        )
        assert (
            client.post(
                handoff,
                json={
                    "germ_url": germ_endpoint,
                    "akousma_id": rid,
                    "germ_token": "bad\r\ntoken",
                },
            ).status_code
            == 400
        )
        assert received == []

        # 2. Unreviewed export fails closed before contacting GERM.
        r_unrev = client.post(
            handoff,
            json={"germ_url": germ_endpoint, "akousma_id": "akm_MISSING"},
        )
        assert r_unrev.status_code == 404
        assert received == []

        # 3. Valid encounter .auditum handoff uses GERM-compatible multipart/form-data,
        # forwards Bearer auth and X-Khipu-* workspace headers, and never echoes the token.
        ok = client.post(
            handoff,
            headers=ws_headers,
            json={
                "germ_url": germ_endpoint,
                "akousma_id": rid,
                "mode": "both",
                "germ_token": secret_token,
            },
        )
        assert ok.status_code == 200, ok.text
        assert secret_token not in ok.text
        ok_body = ok.json()
        assert ok_body["ok"] is True
        assert ok_body["kind"] == "encounter"
        assert ok_body["mode"] == "both"
        assert len(received) == 1
        sent_path, sent_headers, sent_body = received[0]
        assert sent_path == "/akousma/auditum/import"
        assert sent_headers["Content-Type"].startswith("multipart/form-data; boundary=")
        assert sent_headers["Authorization"] == f"Bearer {secret_token}"
        for k, v in ws_headers.items():
            assert sent_headers[k] == v
        parts = parse_multipart(sent_headers["Content-Type"], sent_body)
        assert set(parts) == {"mode", "file"}
        assert parts["mode"]["payload"] == b"both"
        assert parts["file"]["filename"].endswith(".auditum")
        assert parts["file"]["content_type"] == "application/vnd.auditum+zip"
        sent_bytes = parts["file"]["payload"]
        assert hashlib.sha256(sent_bytes).hexdigest() == ok_body["archive_sha256"]
        sent_file = tmp_path / "germ-received.auditum"
        sent_file.write_bytes(sent_bytes)
        assert auditum.verify(sent_file, verify_signatures=False).ok

        # 4. Valid session_weave handoff sends mode=prompt, *.auditum.collection.json, and header token.
        ok_w = client.post(
            handoff,
            headers={**ws_headers, "X-Germ-Authorization": f"Bearer {secret_token}"},
            json={
                "germ_url": germ_endpoint,
                "kind": "session_weave",
                "akousma_ids": [rid],
                "include_audio": False,
            },
        )
        assert ok_w.status_code == 200, ok_w.text
        assert secret_token not in ok_w.text
        assert ok_w.json()["kind"] == "session_weave"
        assert ok_w.json()["mode"] == "prompt"
        assert len(received) == 2
        w_headers, w_body = received[1][1], received[1][2]
        assert w_headers["Authorization"] == f"Bearer {secret_token}"
        for k, v in ws_headers.items():
            assert w_headers[k] == v
        w_parts = parse_multipart(w_headers["Content-Type"], w_body)
        assert set(w_parts) == {"mode", "file", "member_files"}
        assert w_parts["mode"]["payload"] == b"prompt"
        assert w_parts["file"]["filename"].endswith(".auditum.collection.json")
        assert w_parts["file"]["content_type"] == "application/json"
        collection = auditum.validate_collection(json.loads(w_parts["file"]["payload"]))
        assert w_parts["member_files"]["content_type"] == "application/vnd.auditum+zip"
        member_file = tmp_path / "member.auditum"
        member_file.write_bytes(w_parts["member_files"]["payload"])
        member = auditum.verify(member_file, verify_signatures=False)
        assert member.ok
        assert member.manifest["genesis_id"] == collection["members"][0]["genesis_id"]

        # 5. Redirect response from loopback receiver is refused (no SSRF bounce).
        response_mode["status"] = 302
        response_mode["location"] = "http://example.com/exfil"
        redir = client.post(
            handoff,
            json={"germ_url": germ_endpoint, "akousma_id": rid},
        )
        assert redir.status_code == 502

        # 6. Error status from GERM returns 502 cleanly.
        response_mode["status"] = 500
        response_mode["location"] = ""
        err = client.post(
            handoff,
            json={"germ_url": germ_endpoint, "akousma_id": rid},
        )
        assert err.status_code == 502
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    # 7. Closed loopback port returns clean 503 with helpful message.
    down = client.post(
        "/api/owner/station/auditum/germ-handoff",
        json={"germ_url": f"http://127.0.0.1:{port}/akousma/auditum/import", "akousma_id": rid},
    )
    assert down.status_code == 503
    assert "not reachable" in down.json()["detail"].lower()
