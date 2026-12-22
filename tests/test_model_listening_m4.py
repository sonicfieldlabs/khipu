import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from khipu.listening import Selection
from khipu.model_contracts import ListeningSequence, admit
from khipu.programs import Plan
from khipu.server import create_app

ROOT = Path(__file__).resolve().parents[1] / "docs/contracts/model-listening"


def test_frozen_legacy_schema_hashes_remain_intact():
    hashes_path = ROOT / "legacy-schema-hashes.json"
    assert hashes_path.is_file(), "legacy-schema-hashes.json missing"
    hashes = json.loads(hashes_path.read_text("utf-8"))

    for cls in [Selection, Plan]:
        schema = cls.model_json_schema()
        definitions = schema.get("$defs", {})
        definitions.pop("AudioModel", None)
        definitions.pop("DeclaredLineage", None)
        definitions.pop("DeclaredRelation", None)
        # T1 (20 Sept 2026): the run now carries an optional decision-routing
        # selection; naming the added shape keeps the legacy hash honest.
        definitions.pop("DecisionSettings", None)
        definitions.pop("DecisionLimits", None)
        # Optional exact harness pins are outside the frozen legacy shape.
        definitions.pop("HarnessTarget", None)
        definitions.pop("ExternalAccess", None)
        # Listening circuits (30 Oct 2026): a run may carry its station rules.
        definitions.pop("StationRules", None)
        # A circuit may name the score that set it (13 Nov 2026).
        definitions.pop("ScoreRef", None)
        for node in [schema, *definitions.values()]:
            # Speech quality is the fourth opt-in lane added after M0.
            tasks = node.get("properties", {}).get("specialist_tasks")
            if tasks:
                tasks["items"]["enum"] = ["tag_events", "track_beats", "transcribe"]
                tasks["maxItems"] = 3
                node["properties"].pop("speech_task", None)
            node.get("properties", {}).pop("audio_model", None)
            for added in [
                "external",
                "harness",
                "reasoning_harness",
                "decision_harness",
                "reasoning_effort",
                "decision_effort",
                "allow_external_audio",
                "explicit_passes",
                "context_refs",
                "focus_question",
                "expected_source_sha256",
                # Added after these hashes were frozen. Naming them keeps the
                # historical shape checkable while the contract grows, which is
                # why the fields are published in the schema rather than hidden.
                "retention_mode",
                "buffer_ttl_seconds",
                "initiator_class",
                "uncertainty_output",
                # Added 15 Sept 2026 for finding P1-02: the caller may declare
                # what a listening descends from, so a generated-sound review
                # stops being joined only inside a run receipt.
                "declared_lineage",
                # T1: the decision-routing selection travels with the run.
                "decision",
                # T5: specialist deployments name a task + AudioModel.
                "specialist_deployments",
                # V04 (24 Sept 2026): limits may make the time window a deadline.
                "deadline",
                # Listening circuits (30 Oct 2026): the run's station rules.
                "circuit",
                # Pass limits (11 Nov 2026): a ceiling on new tokens and a Thinking budget.
                "max_new_tokens",
                "thinking_budget",
            ]:
                node.get("properties", {}).pop(added, None)
        computed = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
        assert computed == hashes[cls.__name__]


def test_specialist_sequence_admission_and_role_constraints():
    base_seq = dict(
        contract="centaur/listening-sequence/v1",
        excerpt=dict(
            source_ref="music-sample",
            source_sha256="1" * 64,
            sha256="2" * 64,
            start_sample=0,
            end_sample=480000,
            sample_rate=24000,
        ),
        steps=[
            dict(
                id="pass-0",
                audio_model=dict(
                    provider_id="oida_moss",
                    model_id="OpenMOSS-Team/MOSS-Music-8B-Instruct",
                    deployment_id="moss-music-dep",
                ),
                route="music_analysis",
                modality="field",
            ),
            dict(
                id="pass-1",
                audio_model=dict(
                    provider_id="stepfun",
                    model_id="stepfun-ai/Step-Audio-2-mini",
                    deployment_id="step-audio-dep",
                ),
                route="prosody_analysis",
                modality="field",
            ),
            dict(
                id="pass-2",
                audio_model=dict(
                    provider_id="groq",
                    model_id="whisper-large-v3-turbo",
                    deployment_id="groq-whisper-dep",
                ),
                route="transcription",
                modality="field",
            ),
        ],
        max_calls=4,
        max_cost_usd=5.0,
    )

    seq = ListeningSequence.model_validate(base_seq)
    deployments = {
        "moss-music-dep": dict(
            provider_id="oida_moss",
            model_id="OpenMOSS-Team/MOSS-Music-8B-Instruct",
            roles=["music_analysis", "fast_perception"],
        ),
        "step-audio-dep": dict(
            provider_id="stepfun",
            model_id="stepfun-ai/Step-Audio-2-mini",
            roles=["fast_perception", "transcription"],
        ),
        "groq-whisper-dep": dict(
            provider_id="groq",
            model_id="whisper-large-v3-turbo",
            roles=["transcription"],
        ),
    }
    routes = {
        "music_analysis": ["music_analysis"],
        "prosody_analysis": ["fast_perception"],
        "transcription": ["transcription"],
    }
    admitted = admit(seq, deployments, routes, {"field"})
    assert len(admitted.steps) == 3

    # Reject if Groq Whisper is tasked with music_analysis
    invalid_routes = dict(routes)
    invalid_routes["transcription"] = ["music_analysis"]
    with pytest.raises(ValueError):
        admit(seq, deployments, invalid_routes, {"field"})


def test_station_options_exposes_specialists_with_correct_representation(monkeypatch):
    mock_controls = {
        "route_presets": [
            {"id": "default", "enabled_by_default": True, "moss_passes": ["caption"]},
            {"id": "basic", "enabled_by_default": True, "moss_passes": ["caption"]},
            {"id": "deep", "enabled_by_default": True, "moss_passes": ["deep"]},
        ],
        "controls": {"modes": ["field"]},
        "models": [
            {
                "id": "audio-moss-music",
                "name": "MOSS-Music 8B Instruct",
                "available": False,
                "unavailable_reason": "Requires dedicated Linux/CUDA host running SGLang; unsupported on macOS MPS",
                "sample_rate_hz": 24000,
                "license": "Apache-2.0",
                "revision": "v1.0",
                "input_representation": {"sample_rate_hz": 24000, "channels": 2},
                "audio_model": {
                    "provider_id": "oida_moss",
                    "model_id": "OpenMOSS-Team/MOSS-Music-8B-Instruct",
                    "deployment_id": "audio-moss-music",
                },
            },
            {
                "id": "audio-step-mini",
                "name": "Step-Audio 2 mini",
                "available": False,
                "unavailable_reason": "stepfun provider is disabled",
                "sample_rate_hz": 16000,
                "license": "Step terms",
                "revision": "v2.0",
                "input_representation": {"sample_rate_hz": 16000, "channels": 1},
                "audio_model": {
                    "provider_id": "stepfun",
                    "model_id": "stepfun-ai/Step-Audio-2-mini",
                    "deployment_id": "audio-step-mini",
                },
            },
            {
                "id": "audio-groq-whisper",
                "name": "Whisper Large v3 Turbo (Groq)",
                "available": False,
                "unavailable_reason": "groq provider is disabled",
                "sample_rate_hz": 16000,
                "license": "OpenAI Whisper License",
                "revision": "turbo",
                "input_representation": {"sample_rate_hz": 16000, "channels": 1},
                "audio_model": {
                    "provider_id": "groq",
                    "model_id": "whisper-large-v3-turbo",
                    "deployment_id": "audio-groq-whisper",
                },
            },
        ],
    }

    def mock_request(origin, path, data=None, timeout=60, **kwargs):
        if path == "/listening/options":
            return mock_controls
        if path == "/sources/capture":
            return {"sources": []}
        if path == "/reasoning/workspace/situated/config":
            return {}
        return {}

    monkeypatch.setattr("khipu.listening.owner_request", mock_request)
    monkeypatch.setattr("khipu.situated.owner_request", mock_request)
    with TemporaryDirectory() as tmp:
        monkeypatch.setenv("AKOUSMATA_PATH", str(Path(tmp) / "akousmata"))
        app = create_app(Path(tmp), owner_urls={"oida": "http://127.0.0.1:5191"})
        client = TestClient(app)

        resp = client.get("/api/owner/listening/options")
        assert resp.status_code == 200
        data = resp.json()
        models = data["models"]
        assert len(models) == 3

        moss_music = next(m for m in models if m["id"] == "audio-moss-music")
        assert moss_music["sample_rate_hz"] == 24000
        assert moss_music["input_representation"]["channels"] == 2
        assert moss_music["available"] is False

        # Preflight execution refuses unready deployment
        post_resp = client.post(
            "/api/owner/listening/run",
            json={
                "kind": "file",
                "label": "music.wav",
                "ref": "/path/music.wav",
                "route_preset": "default",
                "seconds": 5.0,
                "audio_model": moss_music["audio_model"],
            },
        )
        assert post_resp.status_code == 400
        detail = post_resp.json()["detail"]
        assert (
            "Selected audio deployment is unavailable" in detail
            or "Choose an available audio model" in detail
        )
