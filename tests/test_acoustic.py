import json

from fastapi.testclient import TestClient

from khipu import acoustic
from khipu.server import create_app


def test_private_proxy_bounds_and_owner(monkeypatch, station_transport_store):
    calls = []

    def owner(origin, path, **kw):
        calls.append((origin, path, kw))
        return dict(results=[])

    monkeypatch.setattr(acoustic, "owner_request", owner)
    client = TestClient(create_app(owner_urls=dict(akousmata="http://127.0.0.1:5190")))
    assert (
        client.post(
            "/api/owner/acoustic/query",
            json={"text": "bird"},
            headers={"Origin": "https://foreign.test"},
        ).status_code
        == 403
    )
    assert calls == []
    assert client.post("/api/owner/acoustic/query", json={"text": "bird"}).status_code == 200
    assert calls[-1][1] == "/api/acoustic/query"
    assert json.loads(calls[-1][2]["data"]) == {"text": "bird"}
    assert client.post("/api/owner/acoustic/backfill", content="x" * 10001).status_code == 413
    assert client.post("/api/owner/acoustic/jobs/invalid/cancel", json={}).status_code == 400
    assert TestClient(create_app()).get("/api/owner/acoustic/status").status_code == 404


def test_discovery_keeps_acoustic_opt_in_and_fallback(tmp_path, monkeypatch):
    from khipu.discovery import DiscoveryOptions, DiscoveryService

    service = object.__new__(DiscoveryService)
    calls = []
    notes = []
    added = []
    service.admit = lambda *a: None
    service.note = lambda *a, **kw: notes.append(a[1])
    service.add = lambda run, rows, **kw: added.extend(rows)

    def call(owner, path, data=None, **kw):
        calls.append(path)
        if path == "/api/acoustic/query":
            raise RuntimeError("offline")
        return dict(items=[dict(title="sound", key="key", sound_id="sound", tags=[])])

    service.call = call
    run = dict(options=DiscoveryOptions(web=False).model_dump(), current_id=None, candidates=[])
    service.search(run, "sound")
    assert "/api/acoustic/query" not in calls
    run["options"]["acoustic"] = True
    service.search(run, "sound")
    assert "/api/acoustic/query" in calls and added
    assert any("existing discovery continues" in n for n in notes)


def test_four_limits_carry_no_number_the_record_does_not_hold():
    """A default is not a measurement. An absent register says so and stops."""
    from khipu.acoustics import resolve_four_limits

    limits = resolve_four_limits(source_dict=dict(kind="file", seconds=12.5), recorded=None)
    assert [limit["kind"] for limit in limits] == [
        "physical_capture",
        "representation",
        "analysis_model",
        "perceptual_access",
    ]
    physical, representation, model, perceptual = limits

    assert physical["status"] == "unknown"
    assert "sample_rate_hz" not in physical
    assert "not a capture bandwidth" in physical["reason"]

    # The requested twelve and a half seconds is a request, not achieved evidence.
    assert representation["status"] == "unknown"
    assert "sample_rate_hz" not in representation
    assert "duration_s" not in representation

    assert model["status"] == "unknown"
    assert "sample_rate_hz" not in model

    assert perceptual["status"] == "unaudited"


def test_four_limits_report_what_the_receipt_recorded():
    from khipu.acoustics import resolve_four_limits

    limits = resolve_four_limits(
        source_dict=dict(kind="library", seconds=10.0),
        recorded=dict(
            features=dict(sample_rate=44100, channels=2, duration_s=10.0),
            pass_provenance=[
                dict(
                    model="MOSS-Audio-4B-Instruct",
                    weights=dict(sha256="f" * 64),
                    revision=dict(value=None, basis="unknown"),
                    effective_input=dict(
                        sample_rate_hz=16000,
                        channels=1,
                        sample_count=160000,
                        duration_s=10.0,
                        encoding="mono-f32le",
                        sha256="5" * 64,
                        basis="array passed to MOSS processor; not physical capture bandwidth",
                    ),
                )
            ],
        ),
    )
    _, representation, model, _ = limits

    # The container, as decoded.
    assert representation["status"] == "recorded"
    assert representation["sample_rate_hz"] == 44100
    assert representation["nyquist_hz"] == 22050.0
    assert representation["channels"] == 2

    # The array the model actually received, which is a different thing.
    assert model["status"] == "recorded"
    assert model["sample_rate_hz"] == 16000
    assert model["nyquist_hz"] == 8000.0
    assert model["channels"] == 1
    assert model["input_sha256"] == "5" * 64
    assert model["model"] == "MOSS-Audio-4B-Instruct"
    assert model["revision"] is None and model["revision_basis"] == "unknown"
    assert "not physical capture bandwidth" in model["reason"]


def test_a_model_free_pass_says_so_rather_than_inventing_a_model_input():
    from khipu.acoustics import resolve_four_limits

    limits = resolve_four_limits(
        source_dict=dict(kind="file"),
        recorded=dict(
            features=dict(sample_rate=48000, channels=1, duration_s=4.0),
            pass_provenance=[dict(model="dsp-only")],
        ),
    )
    model = limits[2]
    assert model["status"] == "model_free"
    assert "sample_rate_hz" not in model
    assert "without a model" in model["reason"]


def test_acoustics_preview_returns_achieved_limits_and_evidence_priority(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu import acoustics

    def mock_owner(origin, path, **kwargs):
        return {"aperture_contracts": [acoustics.CONTRACT], "analysis_profiles": ["pyramid-v1"]}

    monkeypatch.setattr(acoustics, "owner_request", mock_owner)
    app = FastAPI()
    app.include_router(acoustics.build_router({"oida": "http://127.0.0.1:5191"}))
    client = TestClient(app)

    res = client.post("/api/owner/acoustics/preview", json={"mode": "centaur"})
    assert res.status_code == 200
    body = res.json()
    assert "achieved_limits" in body
    assert len(body["achieved_limits"]) == 4
    assert body["evidence_priority"]["canonical"] == [
        "numeric_array",
        "scale_coordinates",
        "sha256_hash",
    ]
    assert "waterfall_canvas" in body["evidence_priority"]["derived_views"]


def test_operation_evidence_reports_receipts_and_absences():
    """A run without receipts yields no numbers; one with them yields theirs."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu import acoustics

    runs = {
        "run-requested-only": dict(
            id="run-requested-only",
            options=dict(
                aperture=dict(mode="centaur", contract="v1"),
                source=dict(kind="file", seconds=15.0),
                generation="audio",
                generation_model="synth-additive",
                generation_synthesis=dict(partials=32, decay=0.8),
            ),
            results=dict(window=dict(seconds=15.0), record_id="ak:rec-1"),
        ),
        "run-with-receipts": dict(
            id="run-with-receipts",
            options=dict(source=dict(kind="library", seconds=10.0)),
            results=dict(
                features=dict(sample_rate=44100, channels=2, duration_s=10.0),
                pass_provenance=[
                    dict(
                        model="MOSS-Audio-4B-Instruct",
                        effective_input=dict(sample_rate_hz=16000, channels=1, sha256="a" * 64),
                    )
                ],
            ),
        ),
    }

    class Service:
        def get(self, identifier):
            return runs.get(identifier)

    app = FastAPI()
    app.include_router(acoustics.build_router({}, control_getter=lambda: Service()))
    client = TestClient(app)

    assert client.get("/api/owner/acoustics/operation/nonexistent").status_code == 404

    bare = client.get("/api/owner/acoustics/operation/run-requested-only").json()
    assert bare["contract"] == "centaur/aperture-evidence/v1"
    assert bare["requested_settings"]["aperture"]["mode"] == "centaur"
    for limit in bare["achieved_limits"]:
        assert "sample_rate_hz" not in limit, f"{limit['kind']} invented a rate"
        assert "duration_s" not in limit
    assert set(bare["unrecorded_registers"]) == {
        "physical_capture",
        "representation",
        "analysis_model",
        "perceptual_access",
    }
    # Requested synthesis is labelled as requested, with no achieved losses.
    assert bare["spectral_generation"]["status"] == "requested"
    assert bare["spectral_generation"]["synthesis"]["partials"] == 32

    evidenced = client.get("/api/owner/acoustics/operation/run-with-receipts").json()
    registers = {limit["kind"]: limit for limit in evidenced["achieved_limits"]}
    assert registers["representation"]["sample_rate_hz"] == 44100
    assert registers["analysis_model"]["sample_rate_hz"] == 16000
    assert registers["analysis_model"]["nyquist_hz"] == 8000.0
    assert registers["physical_capture"]["status"] == "unknown"
    assert "physical_capture" in evidenced["unrecorded_registers"]
    assert "numeric_array" in evidenced["evidence_priority"]["canonical"]
