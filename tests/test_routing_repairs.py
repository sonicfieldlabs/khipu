"""Regression evidence for the routing audit repairs; no live model calls."""

from test_situated import routing_fixture

from khipu.evidence_bundles import build_bundle
from khipu.listening import Selection
from khipu.routing_candidates import candidates, validate_decision


def test_specialist_wire_envelope_and_four_lanes():
    source = Selection(
        kind="library",
        ref="a" * 64,
        label="Fixture",
        specialist_tasks=["tag_events", "track_beats", "transcribe", "speech_quality"],
        specialist_deployments={
            "tag_events": {
                "provider_id": "oida_specialists",
                "model_id": "tag_events",
                "deployment_id": "efficientat_mn04",
            }
        },
    )
    assert source.specialist_deployments == {"tag_events": "efficientat_mn04"}


def test_code_candidates_bind_source_keys_and_optional_inquiry():
    rows = candidates(
        {
            "allowed_actions": ["stop", "continue", "relisten"],
            "choices": [{"key": "b" * 64, "title": "Sound"}],
            "available_analysis": ["speech_quality"],
        },
        {"relisten_route": "deep"},
        question="Compare rhythm",
        reasoning_enabled=True,
        retrieve_enabled=True,
    )
    by_action = {r["action"]: r for r in rows}
    assert by_action["switch_source"]["arguments"] == {"source_key": "b" * 64}
    assert by_action["analyze"]["arguments"] == {"analysis_tasks": ["speech_quality"]}
    assert by_action["reason"]["arguments"]["question"] == "Compare rhythm"


def test_both_enabled_dispatches_a_distinct_reasoning_job(tmp_path):
    runner, source, calls, heard, policy = routing_fixture(tmp_path, ["reason"])
    policy["enabled"] = True
    original = runner.call
    jobs = []

    def call(owner, path, payload=None, **kwargs):
        if path.endswith("/ask"):
            jobs.append(payload)
            return {
                "id": payload["request_id"],
                "status": "complete",
                "conversation_id": "session_fixture",
            }
        return original(owner, path, payload, **kwargs)

    runner.call = call
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    assert len(jobs) == 1 and jobs[0]["record_id"] == "akm_1"
    assert result["reasoned_records"] == ["akm_1"]
    assert not heard
    request = [payload for _, path, payload in calls if path.endswith("/routing/jobs")][-1]
    assert request["context"]["reasoning_job_ids"] == [jobs[0]["request_id"]]


def test_identical_evidence_has_identical_content_digest():
    record = {
        "akousma_id": "akm_1",
        "auditum": {},
        "listening": {
            "spectral": {
                "payload": {"claim_summary": {"measured": [{"statement": "RMS -20 dBFS"}]}}
            }
        },
    }

    def call(owner, path):
        return {"record": record}

    first = build_bundle(call, "akm_1")
    second = build_bundle(call, "akm_1")
    assert first["sha256"] == second["sha256"]
    assert first["items"][0]["text"] == "RMS -20 dBFS"


def test_relistening_candidates_offer_admitted_route_mode_and_model():
    source = Selection(
        kind="library", ref="a" * 64, label="Fixture", route_preset="basic", model_id="instruct"
    )
    rows = candidates(
        {"allowed_actions": ["relisten"], "available_analysis": []},
        {"relisten_route": "deep"},
        question="Listen again",
        source=source,
        listening_options={
            "route_presets": [
                {"id": "basic", "enabled_by_default": True},
                {"id": "deep", "enabled_by_default": True},
                {"id": "signal", "enabled_by_default": True},
            ],
            "controls": {"modes": ["environment"]},
            "models": [
                {"id": "instruct", "available": True},
                {"id": "thinking", "available": True},
            ],
        },
    )
    assert next(row for row in rows if row["id"] == "relisten_route_2")["arguments"] == {
        "route_preset": "signal"
    }
    assert next(row for row in rows if row["id"] == "relisten_mode_0")["arguments"] == {
        "route_preset": "basic",
        "listening_mode": "environment",
    }
    assert next(row for row in rows if row["id"] == "relisten_model_1")["arguments"] == {
        "route_preset": "basic",
        "model_id": "thinking",
    }


def test_host_refuses_changed_router_receipt_arguments_and_identity():
    context = {
        "run_id": "run",
        "agent_id": "one",
        "candidates": [
            {"id": "switch", "action": "switch_source", "arguments": {"source_key": "a"}}
        ],
    }
    request = {"request_id": "decide", "chain_id": "chain", "record_id": "akm", "context": context}
    decision = {
        "id": "decide",
        "chain_id": "chain",
        "record_id": "akm",
        "action": "switch_source",
        "prepared_context": {"host_context": context},
        "proposal": {
            "candidate_id": "switch",
            "action": "switch_source",
            "arguments": {"source_key": "a"},
        },
        "decision": {"next_move": {"action": "switch_source", "source_key": "a"}},
    }
    assert validate_decision(decision, request) is None
    decision["decision"]["next_move"]["source_key"] = "b"
    assert "source_key" in validate_decision(decision, request)
    decision["decision"]["next_move"]["source_key"] = "a"
    decision["prepared_context"]["host_context"] = {**context, "agent_id": "two"}
    assert "agent_id" in validate_decision(decision, request)


def test_mock_generation_catalog_cannot_claim_neural_qualification():
    from khipu.federation import _generation_rows

    rows = _generation_rows(
        {
            "generators": [
                {
                    "id": "sm-sfx",
                    "name": "Stable Audio 3 · Small SFX",
                    "provider": "stable_audio_mlx",
                    "available": True,
                    "operations": ["generate"],
                }
            ]
        },
        {"active_provider": "mock"},
    )
    assert rows[0]["qualification"] == "mock_only"
    assert "no neural checkpoint" in rows[0]["detail"]
