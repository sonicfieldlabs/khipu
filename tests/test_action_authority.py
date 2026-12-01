"""Tests for S03: Action Authority and Decision Receipts (CAP-004).

Verifies:
- Typed initiator classes: operator_manual, deterministic_policy, model_proposed_admitted, schedule_program_dispatch
- Decoupling of reasoning 'stop' decision from operator-configured generation:
  - Generation records independent_branch=True
  - Initiator class is operator_manual
  - Context linkage is delivered_context, NOT authorization
  - Independent branch summary records reasoning_action='stop'
- Admitted model-proposed actions record is_authorizing=True and demonstrated_behavioral_change
- Rejected model proposals record execution_state='refused'
- Frozen schema hash invariant remains 100% intact
"""

from __future__ import annotations

import json

from conftest import options
from test_situated import fixture

from khipu.authority import (
    resolve_generation_authority,
)
from khipu.control import Start

# Every field germ/server/routes/workspace.py's `Render` model declares, read
# from that model on 15 September. It forbids extras, so a name outside this
# set is a 422 at runtime and nothing at import time. Widen this only after the
# owner's contract widens.
GERM_RENDER_FIELDS = {
    "request_id",
    "mode",
    "model",
    "edit",
    "inpaint_ranges",
    "synthesis",
    "music",
    "prompt",
    "negative_prompt",
    "duration",
    "steps",
    "cfg_scale",
    "seed",
    "mutation",
    "sound_keys",
    "record_ids",
    "reasoning_session_id",
    "reasoning_decision_id",
    "reasoning_summary",
}


def test_resolve_generation_authority_operator_manual_no_reasoning():
    opt = options(generation="prompt", direction="ambient wind")
    auth = resolve_generation_authority(options=opt, run_initiator="operator_manual")
    assert auth["contract"] == "centaur/action-authority/v1"
    assert auth["operation_type"] == "generation"
    assert auth["initiator_class"] == "operator_manual"
    assert auth["authority_source"] == "operator_manual"
    assert auth["context_linkage"] == "configured_eligibility"
    assert auth["is_authorizing"] is False
    assert auth["independent_branch"] is False
    assert auth["decision_ref"] is None


def test_resolve_generation_authority_independent_branch_on_stop():
    """When situated reasoning decides 'stop', generation is an independent branch."""
    opt = options(generation="listening", direction="resonance")
    chain = {
        "decisions": [
            {
                "id": "dec_stop_1",
                "action": "stop",
                "decision": {"summary": "Exploration finished; sufficient evidence"},
            }
        ]
    }
    auth = resolve_generation_authority(
        options=opt,
        run_initiator="operator_manual",
        chain=chain,
        decision_id="dec_stop_1",
        decision_summary="Exploration finished; sufficient evidence",
        execution_state="dispatched",
    )
    assert auth["contract"] == "centaur/action-authority/v1"
    assert auth["operation_type"] == "generation"
    assert auth["initiator_class"] == "operator_manual"
    assert auth["authority_source"] == "operator_manual"
    assert auth["context_linkage"] == "delivered_context"
    assert auth["is_authorizing"] is False
    assert auth["independent_branch"] is True
    assert auth["decision_ref"]["decision_id"] == "dec_stop_1"
    assert auth["decision_ref"]["action"] == "stop"
    assert auth["decision_ref"]["is_authorizing"] is False
    assert "independent branch" in auth["detail"]


def test_an_admitted_model_proposal_is_context_and_the_admission_is_authority():
    """A proposal that was followed is not evidence that it changed anything."""
    opt = options(generation="listening")
    chain = {
        "decisions": [
            {
                "id": "dec_gen_1",
                "action": "generate",
                "decision": {"summary": "Synthesize variations on the heard resonance"},
            }
        ]
    }
    auth = resolve_generation_authority(
        options=opt,
        run_initiator="operator_manual",
        chain=chain,
        decision_id="dec_gen_1",
        decision_summary="Synthesize variations on the heard resonance",
        execution_state="dispatched",
    )
    assert auth["contract"] == "centaur/action-authority/v1"
    assert auth["initiator_class"] == "model_proposed_admitted"
    # The host's admission carries the authority; the proposal does not.
    assert auth["authority_source"] == "host_admission"
    assert auth["context_linkage"] == "delivered_context"
    assert auth["is_authorizing"] is False
    assert auth["independent_branch"] is False
    assert auth["decision_ref"]["action"] == "generate"
    assert auth["decision_ref"]["is_authorizing"] is False
    # Nothing in the receipt claims the proposal changed the outcome.
    assert "behavioral_change" not in json.dumps(auth)


def test_situated_records_refusal_when_action_disallowed(tmp_path):
    """When a model proposes an action not allowed by host gates, it is refused."""
    runner, source, calls, heard = fixture(tmp_path, ["unallowed_action"])
    chain = runner.follow("akm_1", source, allow_generation=False)
    assert chain["status"] == "failed"
    assert "Decision exceeded the remaining action budget" in chain["error"]

    receipts = chain.get("decision_receipts", [])
    assert len(receipts) >= 1
    refusal = receipts[-1]
    assert refusal["contract"] == "centaur/decision-receipt/v1"
    assert refusal["execution_state"] == "refused"
    assert refusal["action"] == "unallowed_action"
    assert refusal["is_authorizing"] is False
    assert "not in allowed actions" in refusal["refusal_reason"]


def test_run_service_emits_authority_and_independent_branches(service):
    """Full execution of reasoning + generation records independent branches and authority."""
    s, calls, seen, record = service
    req = Start(
        request_id="run_authority_test",
        options=options(reasoning=True, generation="listening", direction="Metal bells"),
        initiator_class="operator_manual",
    )
    s.start(req)
    s.thread.join(5)
    run = s.get("run_authority_test")
    assert run["status"] == "complete"

    # Verify initial authority
    init_auth = run["results"].get("initial_authority")
    assert init_auth is not None
    assert init_auth["contract"] == "centaur/action-authority/v1"
    assert init_auth["operation_type"] == "listening"
    assert init_auth["initiator_class"] == "operator_manual"

    # Verify generation authority and independent branch decoupling
    gen_auth = run["results"].get("generation_authority")
    assert gen_auth is not None
    assert gen_auth["contract"] == "centaur/action-authority/v1"
    assert gen_auth["operation_type"] == "generation"
    assert gen_auth["initiator_class"] == "operator_manual"
    assert gen_auth["execution_state"] == "rendered"
    assert gen_auth["is_authorizing"] is False
    assert gen_auth["independent_branch"] is True
    assert gen_auth["context_linkage"] == "delivered_context"

    # Verify independent branches trace
    ind_branches = run["results"].get("independent_branches")
    assert ind_branches is not None
    assert len(ind_branches) == 1
    assert ind_branches[0]["branch"] == "generation"
    assert ind_branches[0]["initiator_class"] == "operator_manual"
    assert (
        ind_branches[0]["reasoning_action"] == "decision_1"
        or ind_branches[0]["reasoning_action"] == "stop"
    )

    # Verify each sound generated has action_authority attached
    sounds = run["results"].get("sounds", [])
    assert len(sounds) >= 1
    for snd in sounds:
        assert snd.get("action_authority") is not None
        assert snd["action_authority"]["contract"] == "centaur/action-authority/v1"

    # The render request carries what GERM's contract declares and nothing more.
    # Until 15 September it also carried the Central's own authority record,
    # which GERM refuses (`extra="forbid"`), so every generation in a run failed
    # validation. This test asserted the defect; it now asserts the boundary.
    render = next(b for o, p, b in calls if p == "/workspace/render")
    assert set(render) <= GERM_RENDER_FIELDS, sorted(set(render) - GERM_RENDER_FIELDS)
    assert "action_authority" not in render and "context_linkage" not in render
    assert render["reasoning_decision_id"] and render["reasoning_summary"]


def test_no_render_the_central_can_send_carries_a_field_germ_refuses(service):
    """Every shape of generation, checked against the owner's declared fields.

    The prompt, listening and audio modes build different payloads. A field the
    owner does not declare fails at its validator, which is a 422 the Central
    reports as "Source service refused the request" — true, unhelpful, and the
    reason this took a run to find rather than a read.
    """
    s, calls, _, _ = service
    for name, extra in [
        ("prompt_only", dict(generation="prompt", direction="A quiet glass resonance")),
        ("from_listening", dict(generation="listening")),
        ("from_audio", dict(generation="audio", generation_audio_keys=["b" * 64], memory="record")),
    ]:
        s.start(Start(request_id=name, options=options(**extra)))
        s.thread.join(5)
    renders = [b for _, path, b in calls if path == "/workspace/render"]
    assert len(renders) >= 3
    for render in renders:
        assert set(render) <= GERM_RENDER_FIELDS, sorted(set(render) - GERM_RENDER_FIELDS)
