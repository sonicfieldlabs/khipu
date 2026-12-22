import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu.control import RunOptions, RunService
from khipu.listening import AudioModel, Selection
from khipu.programs import Plan
from khipu.server import create_app


def _fake_cloud_model():
    return AudioModel(
        provider_id="google",
        model_id="gemini-3.5-flash-lite",
        deployment_id="audio-e7f69d0dac9fe632c7edfa92",
    )


def test_station_preflight_blocks_cosmic_with_cloud_model():
    with TemporaryDirectory() as tmp:
        service = RunService(tmp, origins={}, listen=lambda *a, **kw: None)
        sel = Selection(
            kind="cosmic",
            label="solar",
            ref="solar",
            audio_model=_fake_cloud_model(),
        )
        opts = RunOptions(source=sel)
        with pytest.raises(HTTPException) as exc:
            service.preflight(opts)
        assert exc.value.status_code == 400
        assert "Cosmic signals cannot be dispatched to cloud audio providers" in exc.value.detail


def test_station_preflight_blocks_microphone_without_permission():
    with TemporaryDirectory() as tmp:
        service = RunService(tmp, origins={}, listen=lambda *a, **kw: None)
        sel = Selection(
            kind="microphone",
            label="mic",
            ref="0",
            audio_model=_fake_cloud_model(),
        )
        opts = RunOptions(source=sel, allow_external_audio=False)
        with pytest.raises(HTTPException) as exc:
            service.preflight(opts)
        assert exc.value.status_code == 400
        assert (
            "Live microphone input requires explicit external audio permission" in exc.value.detail
        )


def test_station_preflight_checks_budget_disabled_and_exhausted():
    with TemporaryDirectory() as tmp:
        origins = {"oida": "http://127.0.0.1:5191"}
        service = RunService(tmp, origins=origins, listen=lambda *a, **kw: None)

        # 1. Budget disabled
        service.call = MagicMock(return_value={"enabled": False, "remaining_usd": 5.0})
        sel = Selection(
            kind="file",
            label="audio.wav",
            ref="/tmp/audio.wav",
            audio_model=_fake_cloud_model(),
        )
        sel.allow_external_audio = True
        from khipu.external_access import ExternalAccess

        sel.external = ExternalAccess(kind=sel.kind, ref=sel.ref, speech=True)
        opts = RunOptions(source=sel)
        with pytest.raises(HTTPException) as exc:
            service.preflight(opts)
        assert exc.value.status_code == 400
        assert "Cloud trial budget is not enabled" in exc.value.detail

        # 2. Budget exhausted
        service.call = MagicMock(return_value={"enabled": True, "remaining_usd": 0.0})
        with pytest.raises(HTTPException) as exc:
            service.preflight(opts)
        assert exc.value.status_code == 400
        assert "Cloud trial budget is exhausted" in exc.value.detail


def test_station_reasoning_forwarding_budget_and_probe(monkeypatch, station_transport_store):
    calls = []

    def mock_owner_request(origin, path, **kwargs):
        calls.append((origin, path, kwargs.get("method", "GET"), kwargs.get("data")))
        if path == "/reasoning/budget":
            if kwargs.get("method") == "PUT":
                return {"enabled": True, "total_ceiling_usd": 5.0}
            return {"enabled": False, "remaining_usd": 5.0}
        if "/probe-audio" in path:
            return {"ok": True, "status": "inference_tested"}
        return {}

    monkeypatch.setattr("khipu.reasoning.owner_request", mock_owner_request)
    client = TestClient(
        create_app(owner_urls={"oida": "http://127.0.0.1:5191"}), client=("127.0.0.1", 50000)
    )

    # GET /api/owner/reasoning/budget
    r_get = client.get("/api/owner/reasoning/budget")
    assert r_get.status_code == 200
    assert r_get.json()["enabled"] is False

    # PUT /api/owner/reasoning/budget
    r_put = client.put("/api/owner/reasoning/budget", json={"enabled": True})
    assert r_put.status_code == 200
    assert r_put.json()["enabled"] is True

    # POST /api/owner/reasoning/providers/{provider_id}/probe-audio
    r_probe = client.post(
        "/api/owner/reasoning/providers/google/probe-audio",
        json={"model_id": "gemini-3.5-flash-lite"},
    )
    assert r_probe.status_code == 200
    assert r_probe.json()["ok"] is True
    assert r_probe.json()["status"] == "inference_tested"
    probe_payload = json.loads(calls[-1][3])
    assert probe_payload["model_id"] == "gemini-3.5-flash-lite"
    assert probe_payload["operation_id"].startswith("probe_")


def test_tailnet_cannot_change_credentials_or_budget(monkeypatch, station_transport_store):
    def forbidden(*args, **kwargs):
        pytest.fail("Remote administrative request must not reach Oída")

    monkeypatch.setattr("khipu.reasoning.owner_request", forbidden)
    origin = "https://station-node.example-tailnet.ts.net"
    client = TestClient(
        create_app(
            owner_urls={"oida": "http://127.0.0.1:5191"},
            tailnet_origins=(origin,),
        )
    )
    headers = {"host": "station-node.example-tailnet.ts.net", "origin": origin}
    assert (
        client.put(
            "/api/owner/reasoning/budget", json={"enabled": True}, headers=headers
        ).status_code
        == 403
    )
    assert (
        client.put(
            "/api/owner/reasoning/providers/google/credential",
            json={"credential": "fixture-secret"},
            headers=headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            "/api/owner/reasoning/providers/google/credential", headers=headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/owner/reasoning/providers/google/probe-audio",
            json={"model_id": "gemini-3.5-flash-lite"},
            headers=headers,
        ).status_code
        == 403
    )


def test_station_preserves_frozen_schema_hashes():
    import hashlib

    root = Path(__file__).resolve().parents[1] / "docs/contracts/model-listening"
    hashes = json.loads((root / "legacy-schema-hashes.json").read_text())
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
