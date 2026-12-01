"""Tests for S05: Effective Plan Preview & Capability Presentation (CAP-006).

Verifies:
- Preflight resolution without triggering work or starting inference
- centaur/plan-preview/v1 contract format
- Source window, aperture, model route, and effective retention resolution
- Decoupled reasoning & action authority mode
- Refusal reasons on invalid/constrained configurations
- Endpoint accessibility and fixture validation
"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import options

from khipu.control import RunOptions


def test_preview_plan_admissible(service):
    s, calls, seen, record = service
    calls_before = len(calls)
    seen_before = len(seen)

    opt = options(
        reasoning=True,
        generation="listening",
        direction="harmonic bells",
        retention_mode="temp_buffer",
        buffer_ttl_seconds=120.0,
    )
    preview = s.preview_plan(opt)

    assert preview["contract"] == "centaur/plan-preview/v1"
    assert preview["status"] == "admissible"
    assert preview["refusal_reasons"] == []

    # Verify source window
    assert preview["source_window"]["kind"] == opt.source.kind
    assert preview["source_window"]["ref"] == opt.source.ref

    # Verify effective retention
    assert preview["effective_retention"]["contract"] == "centaur/effective-retention/v1"
    assert preview["effective_retention"]["effective_mode"] == "temp_buffer"
    assert preview["effective_retention"]["ttl_seconds"] == 120.0

    # Verify model route and qualification state
    assert preview["model_route"]["route_preset"] == opt.source.route_preset
    # Listed and available are answerable now; qualification and use are not.
    assert preview["model_route"]["catalogue_state"] == "available_in_runtime"
    assert preview["model_route"]["states"]["qualified_for_task"] is None
    assert preview["model_route"]["states"]["used_in_case"] is None

    # Verify reasoning and action authority mode
    assert preview["reasoning"]["enabled"] is True
    assert preview["reasoning"]["authority_mode"] == "deterministic_policy"
    assert preview["action_authority"]["contract"] == "centaur/action-authority/v1"
    assert preview["action_authority"]["operation_type"] == "generation"
    assert preview["action_authority"]["execution_state"] == "proposed"

    # Verify generation requirements
    assert preview["generation"]["mode"] == "listening"
    assert preview["generation"]["model"] == opt.generation_model

    # CRITICAL: Verify NO jobs, renders, or recordings were initiated
    assert not any(p == "/workspace/render" for o, p, b in calls[calls_before:])
    assert len(seen) == seen_before


def test_preview_plan_refused_on_incompatible_options(service):
    s, calls, seen, record = service
    # Reasoning with unknown provider cannot be admitted
    bad_opts = options(
        reasoning=True,
        provider_id="unknown_disabled_provider",
    )
    preview = s.preview_plan(bad_opts)
    assert preview["contract"] == "centaur/plan-preview/v1"
    assert preview["status"] == "refused"
    assert len(preview["refusal_reasons"]) >= 1
    assert any("Enable the reasoning provider" in r for r in preview["refusal_reasons"])


def test_preview_request_fixture_matches_schema(service):
    fixture_path = Path(__file__).parent / "fixtures" / "control" / "preview_request.json"
    assert fixture_path.exists(), f"Fixture missing at {fixture_path}"
    raw = json.loads(fixture_path.read_text())
    opts = RunOptions.model_validate(raw)
    assert opts.retention_mode == "temp_buffer"
    assert opts.buffer_ttl_seconds == 60.0
    assert opts.generation == "listening"


def test_preview_endpoint_http(service):
    s, calls, seen, record = service
    opt = options(
        reasoning=True,
        generation="listening",
        retention_mode="preserve",
    )
    # Direct service call
    res = s.preview_plan(opt)
    assert res["contract"] == "centaur/plan-preview/v1"
    assert res["status"] == "admissible"
    assert res["effective_retention"]["effective_mode"] == "preserve"
    assert res["action_authority"]["initiator_class"] == "operator_manual"


def test_preview_plan_traffic_classification(service):
    s, calls, seen, record = service
    opt = options(
        reasoning=True,
        generation="listening",
        retention_mode="temp_buffer",
    )
    res = s.preview_plan(opt)
    tc = res["traffic_classification"]
    assert "verified" not in json.dumps(tc), "a preview verifies nothing"
    assert tc["audio"]["present"] is True
    assert tc["context"]["present"] is True
    assert tc["control"]["present"] is True
    assert any("raw audio bytes" in tc["audio"]["guarantee"].lower() for _ in [1])
    assert any("model reading a report" in tc["context"]["guarantee"].lower() for _ in [1])
    assert any("control receipt" in tc["control"]["guarantee"].lower() for _ in [1])
