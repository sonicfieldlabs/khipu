"""Tests for Khipu opt-in Auditum Record (`.auditum`) export and session collections."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import sys
import wave
from pathlib import Path

import auditum
import jsonschema
import pytest
from akousma import AkousmataStore, new_akousma
from auditum.container import load_container, locate_media_slice
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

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
        location=location or {"lat": 6.2442, "lon": -75.5812, "label": "private-yard", "source": "gps"},
        extensions=extra_extensions or {},
    )
    record["provenance"]["consent_status"] = "owned"
    store.put(record)
    return store, record, wav, wav_sha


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
    assert rel_layer["ext"][KHIPU_PROFILE_ID]["contract"] == "centaur/audio-release/v2"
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
    assert result["media"][0]["attributed_to"] == AUDIO_RELEASE_REFUSAL_ATTRIBUTION

    report = auditum.verify(out_path, verify_signatures=False)
    assert report.ok, report.errors
    assert not any(p.startswith("media/") for p in report.manifest["entries"])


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
            include_audio=True,
        )
    finally:
        store.close()

    assert result["verified"] is True
    assert result["research_sample"] is True
    assert result["audio_included"] is False
    assert result["media"][0]["status"] == "ephemeral_local"
    assert result["media"][0]["absence_kind"] == "not_retained"
    assert result["media"][0]["attributed_to"] == RESEARCH_SAMPLE_ATTRIBUTION

    report = auditum.verify(out_path, verify_signatures=False)
    assert report.ok, report.errors
    assert not any(p.startswith("media/") for p in report.manifest["entries"])


def test_lineage_attestation_appends_additive_layer_preserving_canonical_genesis(tmp_path):
    store, record, _, _ = _seed_store(tmp_path / "akousmata")
    akm_id = record["akousma_id"]
    canonical_sha_before = store.record_sha256(akm_id)
    attestation = attest_generated_descendant(
        {
            "id": "run-khipu-42",
            "results": {
                "generation_review": {
                    "record_id": akm_id,
                    "parent_record_id": "akm_01PARENT000000000000000000",
                }
            },
        }
    )
    assert attestation is not None

    plain_path = tmp_path / "plain.auditum"
    attested_path = tmp_path / "attested.auditum"
    try:
        plain = export_encounter_auditum(
            store,
            akm_id,
            output_path=plain_path,
            target_projection="redacted",
            include_audio=False,
        )
        attested = export_encounter_auditum(
            store,
            akm_id,
            output_path=attested_path,
            target_projection="redacted",
            lineage_attestations=[attestation],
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
    assert ext["contract"] == "centaur/lineage-attestation/v1"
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

    # Validate against the canonical Draft 2020-12 collection schema if present in sibling checkout
    schema_path = ROOT.parent / "auditum-record" / "schemas" / "v1" / "collection.schema.json"
    if schema_path.is_file():
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator(schema).validate(collection)


def test_station_api_opt_in_auditum_export_routes(tmp_path, monkeypatch, station_transport_store):
    workspace = tmp_path / "workspace"
    station = workspace / "station"
    feed = station / "feed"
    feed.mkdir(parents=True)
    (feed / "settings.json").write_text(
        json.dumps({"contract": SETTINGS_CONTRACT, "revision": 1, "enabled": True})
    )
    store, record, wav, wav_sha = _seed_store(workspace / "akousmata")
    akm_id = record["akousma_id"]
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

    monkeypatch.setenv("KHIPU_STATION_ROOT", str(station))
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>fixture</html>")
    app = create_app(static, owner_urls={"oida": "http://127.0.0.1:5191"})
    client = TestClient(app, client=LOOPBACK)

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
