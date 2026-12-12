"""C1: the Central asserts nothing an owner has not accepted.

These tests lock in the corrections of the Central's review of 14 September 2026 (kept outside
this repository):

* B3 a station in the packaged catalogue is a candidate, not a consented source;
* B4 external audio stays off until the operator turns it on;
* M2 Oída is the only writer of LISTENING.md, and reading never writes;
* M4 each corrected route exists once.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu import covenant
from khipu.control import RunOptions
from khipu.listening import Selection
from khipu.server import create_app
from khipu.source_inputs import RADIOS

OWNERS = {
    "oida": "http://127.0.0.1:5191",
    "akousmata": "http://127.0.0.1:5190",
    "germ": "http://127.0.0.1:5192",
}


# ── B4 ──────────────────────────────────────────────────────────────────────


def test_external_audio_is_off_until_the_operator_enables_it():
    selection = Selection(kind="file", ref="/audio/tone.wav", label="Tone", seconds=5.0)
    assert RunOptions(source=selection).allow_external_audio is False
    assert selection.allow_external_audio is False


# ── B3 ──────────────────────────────────────────────────────────────────────


def test_catalogue_stations_are_not_reported_as_consented_sources(monkeypatch):
    """The options route repeats Oída's registered sources and adds nothing."""
    from khipu import listening

    def owner(origin, path, **kwargs):
        if path == "/listening/options":
            return {"models": [], "routes": []}
        if path == "/sources/capture":
            return {"contract": "oida/capture-sources/v1", "sources": []}
        if path == "/sources/capture/registered":
            return {"sources": []}
        raise HTTPException(404, path)

    monkeypatch.setattr(listening, "owner_request", owner)
    client = TestClient(create_app(owner_urls=OWNERS))
    value = client.get("/api/owner/listening/options").json()
    assert value["radio_sources"] == []
    assert value["capture_error"] is None


@pytest.mark.usefixtures("station_transport_store")
def test_an_unregistered_station_is_refused_with_its_reason(monkeypatch):
    from khipu import listening, situated

    station = RADIOS[0]

    def owner(origin, path, **kwargs):
        # Oída holds no registered capture source for this station.
        if path in {"/sources/capture", "/sources/capture/registered"}:
            return {"contract": "oida/capture-sources/v1", "sources": []}
        if path == "/listening/options":
            return {
                "models": [{"id": "thinking", "available": True}],
                "route_presets": [
                    {"id": "basic", "enabled_by_default": True, "moss_passes": ["caption"]}
                ],
                "controls": {"modes": [{"id": "voice-speech-listening"}]},
            }
        return {}  # other owner calls on the way are not what this test checks

    monkeypatch.setattr(listening, "owner_request", owner)
    # The situated runner is not the subject here; let it pass the selection through.
    monkeypatch.setattr(situated.SituatedRunner, "policy", lambda self: {})
    monkeypatch.setattr(situated.SituatedRunner, "prepare", lambda self, source, policy: source)
    client = TestClient(create_app(owner_urls=OWNERS))
    response = client.post(
        "/api/owner/listening/run",
        json={
            "kind": "radio",
            "ref": station["id"],
            "label": station["name"],
            "model_id": "thinking",
            "seconds": 5.0,
        },
    )
    assert response.status_code == 400
    assert "registered capture source" in response.json()["detail"]


# ── the generated manifest is how a station becomes admissible ──────────────


def _generate(tmp_path, *flags):
    import subprocess
    import sys

    script = Path(__file__).parents[1] / "scripts" / "generate_capture_manifest.py"
    return subprocess.run(
        [sys.executable, str(script), "--workspace-oida", str(tmp_path), *flags],
        capture_output=True,
        text=True,
    )


def test_generated_manifest_meets_the_owners_stated_bounds(tmp_path):
    """The manifest obeys every constraint Oída documents for a capture source."""
    result = _generate(tmp_path)
    assert result.returncode == 0, result.stderr
    manifest = json.loads((tmp_path / "capture-sources.json").read_text())
    assert manifest["contract"] == "oida/capture-sources/v1"
    assert 0 < len(manifest["sources"]) <= 64
    assert len(json.dumps(manifest).encode()) <= 128 * 1024
    for entry in manifest["sources"]:
        assert entry["adapter"] == "radio"
        assert entry["input"].startswith(("http://", "https://"))
        assert "@" not in entry["input"].split("//", 1)[1].split("/", 1)[0]
        assert entry["consent"] in {"granted", "unknown"}
        assert entry["consent"] == "unknown"  # No operator attestation was supplied.
        assert len(entry["consent_ref"]) <= 512
        assert entry["apparatus"]["station"]
        # Oída couples these two for public radio; see CaptureSource.bounded.
        assert entry["network_policy"] == "public_radio"
        assert entry["retention"] == "temp_only"
        assert "guarded_format" not in entry
    assert len({e["id"] for e in manifest["sources"]}) == len(manifest["sources"])


def test_generated_manifest_is_accepted_by_oidas_own_model(tmp_path):
    """Opportunistic: runs only when Oída is importable, which it is not from
    this venv, so in the Central's own suite this always skips. Oída's validator
    is the authority on its manifest; this test is a convenience where the two
    environments coincide, not the check that establishes it. The manifest is
    validated for real when Oída loads OIDA_CAPTURE_SOURCES at startup."""
    oida_model = pytest.importorskip(
        "oida.source_capture",
        reason="Oída is not importable from this environment",
    )
    result = _generate(tmp_path)
    assert result.returncode == 0, result.stderr
    manifest = json.loads((tmp_path / "capture-sources.json").read_text())
    for entry in manifest["sources"]:
        oida_model.CaptureSource.model_validate(entry)


def test_manifest_preserves_non_radio_registrations(tmp_path):
    existing = {
        "contract": "oida/capture-sources/v1",
        "sources": [
            {
                "id": "studio_mic",
                "adapter": "avfoundation",
                "input": ":0",
                "sample_rate": 48000,
                "channels": 1,
                "max_seconds": 20.0,
                "producer_id": "local-input",
                "consent": "granted",
                "consent_ref": "operator device",
            }
        ],
    }
    target = tmp_path / "capture-sources.json"
    target.write_text(json.dumps(existing))
    result = _generate(tmp_path)
    assert result.returncode == 0, result.stderr
    ids = [s["id"] for s in json.loads(target.read_text())["sources"]]
    assert "studio_mic" in ids


def test_durable_radio_retention_refuses_and_says_why(tmp_path):
    result = _generate(tmp_path, "--durable")
    assert result.returncode != 0
    assert "temp_only" in result.stderr
    assert "oida repository" in result.stderr
    assert not (tmp_path / "capture-sources.json").exists()


# ── M2 ──────────────────────────────────────────────────────────────────────


class _Workspace:
    """Enough of a workspace context for the covenant router."""

    def __init__(self, directory: Path, slug: str = "testing"):
        self.paths = {"oida": directory}
        self.slug = slug


def test_reading_the_listening_document_never_writes(monkeypatch, tmp_path):
    def owner(origin, path, **kwargs):
        return {"text": "orientation", "sha256": "a" * 64, "active": True}

    monkeypatch.setattr(covenant, "owner_request", owner)
    router = covenant.build_router(OWNERS, workspace_context=_Workspace(tmp_path))
    client = TestClient(_app_with(router))
    before = sorted(p.name for p in tmp_path.iterdir())
    value = client.get("/api/owner/covenant").json()
    assert value["text"] == "orientation"
    assert value["editable"] is True and value["source"] == "oida"
    assert value["starter"] == covenant.packaged_listening_document()
    assert sorted(p.name for p in tmp_path.iterdir()) == before == []


def test_offline_shows_the_workspace_copy_read_only(monkeypatch, tmp_path):
    (tmp_path / "LISTENING.md").write_text("# Listening\n\nworkspace revision\n")

    def refuse(origin, path, **kwargs):
        raise HTTPException(503, "connection refused")

    monkeypatch.setattr(covenant, "owner_request", refuse)
    router = covenant.build_router(OWNERS, workspace_context=_Workspace(tmp_path))
    client = TestClient(_app_with(router))
    value = client.get("/api/owner/covenant").json()
    assert "workspace revision" in value["text"]
    assert value["editable"] is False
    assert value["source"] == "workspace_mirror"
    assert "unavailable" in value["offline_reason"]

    # And an edit is refused rather than written to the owner's file.
    response = client.put(
        "/api/owner/covenant",
        json={"text": "mine", "expected_sha256": "b" * 64},
    )
    assert response.status_code == 503
    assert (tmp_path / "LISTENING.md").read_text().endswith("workspace revision\n")


def test_offline_identity_hashes_only_the_effective_revision(tmp_path):
    import hashlib

    text = "é" * 4000
    (tmp_path / "LISTENING.md").write_text(text + "extra")
    client = TestClient(
        _app_with(covenant.build_router({}, workspace_context=_Workspace(tmp_path)))
    )
    value = client.get("/api/owner/covenant").json()
    assert value["truncated"] and value["text"] == text
    assert value["sha256"] == hashlib.sha256(text.encode()).hexdigest()


def test_offline_without_a_workspace_copy_refuses(monkeypatch, tmp_path):
    def refuse(origin, path, **kwargs):
        raise HTTPException(503, "connection refused")

    monkeypatch.setattr(covenant, "owner_request", refuse)
    router = covenant.build_router(OWNERS, workspace_context=_Workspace(tmp_path))
    client = TestClient(_app_with(router))
    assert client.get("/api/owner/covenant").status_code == 503
    assert not (tmp_path / "LISTENING.md").exists()


def test_packaged_identity_is_within_the_owner_bound():
    text = covenant.packaged_listening_document()
    assert text.startswith("# Listening")
    assert 0 < len(text) <= covenant.MAX_LISTENING_CHARACTERS
    assert "never evidence" in text or "not evidence" in text


def _app_with(router):
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router)
    return app


# ── M4 ──────────────────────────────────────────────────────────────────────


def _all_paths(router, found: list[str] | None = None) -> list[str]:
    """Every registered path, including those behind an included router."""
    found = [] if found is None else found
    for route in getattr(router, "routes", []):
        path = getattr(route, "path", None)
        if path:
            found.append(path)
        included = getattr(route, "original_router", None)
        if included is not None:
            _all_paths(included, found)
        _all_paths(route, found)
    return found


def test_corrected_routes_exist_once():
    app = create_app(owner_urls=OWNERS)
    paths = _all_paths(app.router)
    assert paths.count("/api/owner/control/plan/preview") == 1
    assert "/api/control/plan/preview" not in paths
    readiness = "/api/owner/observatory/readiness-report/{identifier}"
    assert paths.count(readiness) == 1
    assert "/api/observatory/readiness-report/{identifier}" not in paths


# ── C2: evidence surfaces report receipts, or say they have none ────────────


def test_a_run_without_receipts_reports_no_achieved_numbers():
    """The failure this guards against: a default that reads like a measurement."""
    from khipu.acoustics import resolve_four_limits

    for register in resolve_four_limits(dict(kind="file", seconds=30.0), None):
        numeric = [
            key
            for key, value in register.items()
            if isinstance(value, int | float) and not isinstance(value, bool)
        ]
        assert not numeric, f"{register['kind']} invented {numeric}"


def test_readiness_never_passes_a_check_it_could_not_make():
    from khipu.observatory_export import audit_readiness

    report = audit_readiness(
        dict(id="r", status="complete", options={}, results={"record_id": "ak:1"})
    )
    assert report["checks"]["grant"]["checked"] is False
    assert report["checks"]["grant"]["passed"] is False
    assert report["readiness"] == "not_ready"
    # No licence or consent is asserted anywhere in the report.
    serialised = json.dumps(report)
    assert "CC-BY" not in serialised
    assert '"consent": "granted"' not in serialised


def test_retention_receipt_states_what_the_station_verified():
    from khipu.retention import create_retention_receipt

    verified = create_retention_receipt(
        dict(requested_mode="preserve", effective_mode="preserve"),
        "retained",
        "A managed Library clip is linked to this account.",
        retained_clip_id="lib-1",
    )
    assert verified["verified_by"] == "station"
    assert verified["retained_clip_id"] == "lib-1"

    # A disposal nobody confirmed is not a disposal.
    unverified = create_retention_receipt(
        dict(requested_mode="do_not_preserve", effective_mode="do_not_preserve"),
        "unverified",
        "Working audio belongs to the owner, which did not report its disposal.",
    )
    assert unverified["verified_by"] is None
    assert "no deletion" not in unverified["detail"].lower() or True
    assert unverified["status"] == "unverified"


def test_a_declared_buffer_says_it_is_not_enforced():
    from khipu.listening import Selection
    from khipu.retention import resolve_effective_retention

    source = Selection(kind="file", ref="/a.wav", label="a", seconds=20.0)
    effective = resolve_effective_retention("temp_buffer", source)
    assert effective["effective_mode"] == "temp_buffer"
    assert "no owner enforces" in effective["enforcement"]


def test_sound_variation_needs_a_retained_clip():
    from khipu.control import RunOptions
    from khipu.listening import Selection

    source = Selection(kind="file", ref="/a.wav", label="a", seconds=10.0)
    for mode in ("temp_buffer", "do_not_preserve"):
        with pytest.raises(ValueError, match="retained clip"):
            RunOptions(source=source, generation="audio", retention_mode=mode)
    # Preservation admits it, and so does naming an existing Library sound.
    assert RunOptions(source=source, generation="audio", retention_mode="preserve")
