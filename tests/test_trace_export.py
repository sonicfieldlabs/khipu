"""Finding P0-03: the complete trace publication-case v1 never carried.

v1 held what Akousmata holds — accounts, claims, assets. It could show that
several accounts of a sound existed, but not that a reasoner stopped and a
separately authorised branch ran anyway, which is the argument the paper makes.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.trace_export import (  # noqa: E402
    CONTRACT,
    TraceSources,
    _match,
    build_trace,
)

RECORD = "akm_source_1"
REVIEW = "akm_review_1"

ANSWER_RUN = {
    "id": "run-answer-1",
    "status": "complete",
    "stage": "generation_review",
    "initiator_class": "operator_manual",
    "created_at": "2026-09-15T17:03:34+00:00",
    "updated_at": "2026-09-15T17:04:45+00:00",
    "steps": [
        {"stage": "source", "at": "2026-09-15T17:03:34+00:00", "detail": "coastal dawn"},
        {"stage": "listening", "at": "2026-09-15T17:04:24+00:00", "detail": "complete"},
        {"stage": "reasoning", "at": "2026-09-15T17:04:24+00:00", "detail": "decision saved"},
        {"stage": "generation", "at": "2026-09-15T17:04:26+00:00", "detail": "sound saved"},
        {"stage": "generation_review", "at": "2026-09-15T17:04:45+00:00", "detail": "reviewed"},
    ],
    "results": {
        "record_id": RECORD,
        "listening_operation_id": "control-op-1",
        "reasoning_decision_id": "chain-1_0",
        "reasoning_chain": {
            "id": "chain-1",
            "status": "complete",
            "created_at": "2026-09-15T17:04:24+00:00",
        },
        "reasoning_answer": "Listening retained.",
        "reasoner": {"provider_id": "local_structured"},
        "generation_authority": {
            "operation_type": "generation",
            "initiator_class": "operator_manual",
            "authority_source": "operator_manual",
            "execution_state": "rendered",
            "independent_branch": True,
            "is_authorizing": False,
        },
        "independent_branches": [
            {
                "branch": "generation",
                "reasoning_action": "stop",
                "authority_source": "operator_manual",
            }
        ],
        "generation_jobs": [
            {"job_id": "job-1", "status": "queued", "provider": "stable_audio_mlx"}
        ],
        "sounds": [
            {"key": "snd-1", "sound_id": "sound-1", "created_at": "2026-09-15T17:04:26+00:00"}
        ],
        "generation_review": {
            "parent_record_id": RECORD,
            "record_id": REVIEW,
            "independent_corroboration": False,
            "limitation": "Review describes a generated sound.",
        },
    },
}

FAILED_RUN = {
    "id": "run-failed-1",
    "status": "failed",
    "stage": "reasoning",
    "error": "owner call rejected an argument",
    "created_at": "2026-09-15T16:49:33+00:00",
    "steps": [{"stage": "source", "at": "2026-09-15T16:49:33+00:00"}],
    "results": {"record_id": RECORD},
}

# A later run that quotes the record inside its reasoning chain but did not write it.
MENTIONING_RUN = {
    "id": "run-later-1",
    "status": "complete",
    "created_at": "2026-09-15T18:00:00+00:00",
    "steps": [],
    "results": {"record_id": "akm_other", "reasoning_chain": {"context": [RECORD]}},
}


class _Sources(TraceSources):
    """Stand in for frozen stores without touching sqlite."""

    def __init__(self, runs, programs=(), swarms=()):
        super().__init__()
        self._data = {
            ("runs", "runs"): list(runs),
            ("programs", "programs"): list(programs),
            ("programs", "swarms"): list(swarms),
        }

    def rows(self, store, table):
        return self._data.get((store, table), [])


def _trace(runs, ids=frozenset({RECORD, REVIEW})):
    return build_trace(_Sources(runs), set(ids), case_id="answer")


def _owner_sources(runs, receipt):
    sources = _Sources(runs)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE snapshots(kind TEXT,subject TEXT,payload TEXT)")
    db.execute(
        "INSERT INTO snapshots VALUES (?,?,?)", ("operation", "control-op-1", json.dumps(receipt))
    )
    sources.connections["oida"] = db
    return sources


OWNER_RECEIPT = {
    "contract": "oida/operation-receipt/v1",
    "id": "control-op-1",
    "status": "complete",
    "akousma_id": RECORD,
    "event_id": "event-one",
    "updated_at": "2026-09-15T17:04:24+00:00",
}


def relistened_run(*, explicit=False):
    run = copy.deepcopy(ANSWER_RUN)
    run["results"]["record_id"] = "akm_final"
    run["results"]["reasoning_chain"] = {
        "id": "chain-bound",
        "contract": "listening-swarm/reasoning-chain/v1",
        "parent_id": run["id"],
        "record_ids": [RECORD, "akm_final"],
        "record_id": "akm_final",
    }
    if explicit:
        run["results"]["listening_record_id"] = RECORD
    return run


@pytest.mark.parametrize("explicit", [False, True])
def test_relistening_initial_owner_never_produces_final_account(explicit):
    run = relistened_run(explicit=explicit)
    sources = _owner_sources([run], OWNER_RECEIPT)
    try:
        trace = build_trace(sources, {RECORD, "akm_final"}, case_id="relisten")
    finally:
        sources.connections["oida"].close()
    production = [e for e in trace["edges"] if e["relation"] == "listening_produced_account"]
    assert [(e["from"], e["to"]) for e in production] == [("control-op-1", RECORD)]
    assert _match(run, {RECORD})["relation_to_case"] == "produced"
    assert _match(run, {"akm_final"})["relation_to_case"] == "produced"


@pytest.mark.parametrize(
    "change",
    [
        {"parent_id": "foreign-run"},
        {"record_ids": []},
        {"record_ids": [None]},
        {"record_id": "unrelated"},
    ],
)
def test_historical_initial_identity_requires_bound_chain(change):
    run = relistened_run()
    run["results"]["reasoning_chain"].update(change)
    with pytest.raises(ValueError, match="initial listening chain"):
        _trace([run])


def test_explicit_initial_and_bound_chain_conflict_refuses():
    run = relistened_run(explicit=True)
    run["results"]["listening_record_id"] = "different"
    with pytest.raises(ValueError, match="chain disagree"):
        _trace([run])


def test_reused_initial_does_not_reclassify_new_final_account_as_reuse():
    run = relistened_run()
    run["results"]["analysis_receipt"] = {"reused": True, "operation_id": "control-op-1"}
    assert _match(run, {RECORD})["relation_to_case"] == "reused_analysis"
    assert _match(run, {"akm_final"})["relation_to_case"] == "produced"


def move_run():
    run = relistened_run()
    run["results"]["reasoning_chain"]["moves"] = [
        {
            "action": "relisten",
            "status": "complete",
            "from_record_id": RECORD,
            "record_id": "akm_final",
        }
    ]
    return run


def test_relistening_native_operation_joins_only_through_exact_owner_receipts():
    run = move_run()
    sources = _owner_sources([run], OWNER_RECEIPT)
    receipt = {
        **OWNER_RECEIPT,
        "id": "native-second-op",
        "akousma_id": "akm_final",
        "event_id": "second-event",
    }
    reference = {
        "akousma_id": "akm_final",
        "operation_id": "native-second-op",
        "event_id": "second-event",
    }
    for kind, subject, payload in [
        ("operation", receipt["id"], receipt),
        ("record_reference", "akm_final", reference),
    ]:
        sources.connections["oida"].execute(
            "INSERT INTO snapshots VALUES (?,?,?)", (kind, subject, json.dumps(payload))
        )
    try:
        trace = build_trace(sources, {RECORD, "akm_final", REVIEW}, case_id="relisten")
    finally:
        sources.connections["oida"].close()
    assert {o["operation_id"] for o in trace["operations"] if o["kind"] == "owner_operation"} == {
        "control-op-1",
        "native-second-op",
    }
    edge = next(e for e in trace["edges"] if e["from"] == "native-second-op")
    assert edge["to"] == "akm_final"
    assert edge["basis"]["locator"].endswith("reasoning_chain.moves[0].record_id")
    assert edge["basis"]["origin"] == "deterministic_derived"


def test_missing_relistening_owner_is_explicit_not_synthesized_from_chain_id():
    trace = _trace([move_run()], {RECORD, "akm_final"})
    assert any(o["kind"] == "relistening" for o in trace["operations"])
    assert not any(o["kind"] == "owner_operation" for o in trace["operations"])
    assert trace["completeness"]["unavailable_stores"]["relistening:run-answer-1#relisten0"]
    assert not any(
        e["relation"] == "listening_produced_account" and e["to"] == "akm_final"
        for e in trace["edges"]
    )


@pytest.mark.parametrize(
    "change", [{"akousma_id": "foreign"}, {"event_id": "foreign"}, {"status": "failed"}]
)
def test_relistening_owner_conflicts_refuse(change):
    sources = _owner_sources([move_run()], OWNER_RECEIPT)
    receipt = {
        **OWNER_RECEIPT,
        "id": "second",
        "akousma_id": "akm_final",
        "event_id": "second-event",
        **change,
    }
    for kind, subject, payload in [
        ("operation", "second", receipt),
        (
            "record_reference",
            "akm_final",
            {"akousma_id": "akm_final", "operation_id": "second", "event_id": "second-event"},
        ),
    ]:
        sources.connections["oida"].execute(
            "INSERT INTO snapshots VALUES (?,?,?)", (kind, subject, json.dumps(payload))
        )
    try:
        with pytest.raises(ValueError, match="operation disagree"):
            build_trace(sources, {RECORD, "akm_final"}, case_id="relisten")
    finally:
        sources.connections["oida"].close()


@pytest.mark.parametrize(
    "change", [{"record_id": None}, {"record_id": RECORD}, {"from_record_id": "outside"}]
)
def test_malformed_relistening_move_refuses(change):
    run = move_run()
    run["results"]["reasoning_chain"]["moves"][0].update(change)
    with pytest.raises(ValueError):
        _trace([run])


def test_intermediate_relistening_account_selects_its_run():
    run = move_run()
    chain = run["results"]["reasoning_chain"]
    chain["record_ids"].insert(1, "intermediate")
    chain["moves"].insert(
        0,
        {
            "action": "relisten",
            "status": "complete",
            "from_record_id": RECORD,
            "record_id": "intermediate",
        },
    )
    match = _match(run, {"intermediate"})
    assert match["relation_to_case"] == "produced"
    assert match["producing_fields"] == ["results.reasoning_chain.moves[0].record_id"]


def test_native_owner_receipt_resolves_operation_without_aliasing_stage():
    sources = _owner_sources([ANSWER_RUN], OWNER_RECEIPT)
    try:
        trace = build_trace(sources, {RECORD, REVIEW}, case_id="owner")
    finally:
        sources.connections["oida"].close()
    native = next(op for op in trace["operations"] if op["operation_id"] == "control-op-1")
    assert native["owner_receipt"] == OWNER_RECEIPT
    assert native["owner"] == "oida"
    assert native["evidence"]["locator"] == "oida.snapshots[operation:control-op-1]"
    assert any(op["operation_id"] == "run-answer-1#step1" for op in trace["operations"])
    assert not trace["completeness"]["reference_checks"]["unresolved_edge_endpoints"]


@pytest.mark.parametrize(
    "field,value", [("id", "other"), ("contract", "unknown"), ("akousma_id", "another-record")]
)
def test_owner_receipt_disagreement_refuses_export(field, value):
    sources = _owner_sources([ANSWER_RUN], {**OWNER_RECEIPT, field: value})
    try:
        with pytest.raises(ValueError):
            build_trace(sources, {RECORD}, case_id="owner")
    finally:
        sources.connections["oida"].close()


def test_shared_analysis_uses_producer_receipt_not_unexecuted_consumer_id():
    consumer = copy.deepcopy(ANSWER_RUN)
    consumer["id"] = "consumer"
    consumer["results"]["listening_operation_id"] = "allocated-but-not-executed"
    consumer["results"]["analysis_receipt"] = {
        "reused": True,
        "operation_id": "control-op-1",
        "producer_run_id": ANSWER_RUN["id"],
    }
    sources = _owner_sources([ANSWER_RUN, consumer], OWNER_RECEIPT)
    try:
        trace = build_trace(sources, {RECORD, REVIEW}, case_id="shared")
    finally:
        sources.connections["oida"].close()
    assert sum(op["operation_id"] == "control-op-1" for op in trace["operations"]) == 1
    assert all(edge["from"] != "allocated-but-not-executed" for edge in trace["edges"])
    assert any(
        edge["basis"]["locator"] == "runs[consumer].results.analysis_receipt.operation_id"
        for edge in trace["edges"]
    )


# ── the six stages and the argument they carry ─────────────────────────────


def test_the_trace_declares_v2_and_carries_the_run_stages():
    trace = _trace([ANSWER_RUN])
    assert trace["contract"] == CONTRACT
    assert [op["kind"] for op in trace["operations"]] == [
        "source",
        "listening",
        "reasoning",
        "generation",
        "generation_review",
    ]
    for op in trace["operations"]:
        assert op["evidence"]["locator"].startswith("runs[run-answer-1].steps[")


def test_the_generated_descendant_join_is_exported_and_attributed():
    """Finding P1-02. Akousmata's lineage table is empty, so this edge exists
    only in the run receipt — and must say so rather than pose as owner lineage."""
    trace = _trace([ANSWER_RUN])
    edge = next(e for e in trace["edges"] if e["relation"] == "generated_descendant_review")

    assert edge["from"] == RECORD and edge["to"] == REVIEW
    assert edge["basis"]["locator"] == "runs[run-answer-1].results.generation_review"
    assert edge["basis"]["origin"] == "imported"
    assert edge["independent_corroboration"] is False
    assert "lineage table carries no edge" in edge["basis"]["note"]
    assert "owner_lineage_edges" in trace["not_carried"]


def test_a_stop_and_a_separately_authorised_branch_are_both_visible():
    """The paper's claim: a reasoner's stop does not prohibit an independently
    authorised branch. Both halves must be in the export, apart."""
    trace = _trace([ANSWER_RUN])
    kinds = {d["kind"] for d in trace["decisions"]}
    assert {"reasoning_decision", "authority", "independent_branch"} <= kinds

    branch = next(d for d in trace["decisions"] if d["kind"] == "independent_branch")
    assert branch["reasoning_action"] == "stop"
    assert branch["authority_source"] == "operator_manual"

    authority = next(
        d
        for d in trace["decisions"]
        if d["kind"] == "authority" and d["authority_role"] == "generation_authority"
    )
    assert authority["independent_branch"] is True
    assert authority["is_authorizing"] is False, (
        "a rendered branch is not thereby an authorising one"
    )

    edge = next(e for e in trace["edges"] if e["relation"] == "ran_under_separate_authority")
    assert "A stop is not a prohibition" in edge["basis"]["note"]


def test_jobs_and_outputs_travel_with_their_provider():
    trace = _trace([ANSWER_RUN])
    kinds = {j["kind"] for j in trace["jobs_and_outputs"]}
    assert kinds == {"generation_job", "generated_output"}


def test_phase10_native_revision_and_authority_endpoints_are_resolvable():
    from khipu.export_safety import digest

    trace = _trace([ANSWER_RUN])
    assert trace["runs"][0]["source_sha256"] == digest(ANSWER_RUN)
    identities = {
        d.get("authority_id") or d.get("branch_id") or d.get("decision_id")
        for d in trace["decisions"]
    }
    assert "run-answer-1#generation_authority" in identities
    assert "run-answer-1#branch0" in identities
    unresolved = trace["completeness"]["reference_checks"]["unresolved_edge_endpoints"]
    assert not any(r["identity"] in identities for r in unresolved)


def test_phase10_program_plan_events_and_nested_role_survive():
    program = {
        "id": "program-1",
        "parent_id": ANSWER_RUN["id"],
        "swarm_id": "swarm-1",
        "plan": {"role": "critic", "cycle_limit": 2},
        "events": [{"cycle": 1, "status": "stopped"}],
    }
    trace = build_trace(
        _Sources([ANSWER_RUN], [program], [{"id": "swarm-1"}]), {RECORD, REVIEW}, case_id="answer"
    )
    projected = trace["programs"][0]
    assert projected["role"] == "critic"
    assert projected["plan"] == program["plan"]
    assert projected["events"] == program["events"]
    assert len(projected["source_sha256"]) == 64


# ── selection: co-occurrence is not membership ─────────────────────────────


@pytest.mark.parametrize(
    "membership",
    [
        {"run_ids": [ANSWER_RUN["id"]]},
        {"events": [{"type": "run", "run_id": ANSWER_RUN["id"], "cycle": 1}]},
    ],
)
def test_scheduler_native_membership_selects_program_without_parent(membership):
    program = {"id": "native-program", "plan": {"role": "field"}, **membership}
    trace = build_trace(_Sources([ANSWER_RUN], [program]), {RECORD}, case_id="native")
    assert [p["program_id"] for p in trace["programs"]] == ["native-program"]


def test_swarm_closure_retains_recordless_failure_and_missing_members():
    failed = {
        "id": "no-record-run",
        "status": "failed",
        "error": "bounded fixture failure",
        "steps": [{"stage": "source"}],
        "results": {},
    }
    programs = [
        {"id": "field", "swarm_id": "ensemble", "run_ids": [ANSWER_RUN["id"]]},
        {"id": "critic", "swarm_id": "ensemble", "run_ids": [failed["id"], "unavailable-run"]},
        {"id": "unrelated", "run_ids": ["different-run"]},
    ]
    swarm = {"id": "ensemble", "agent_ids": ["field", "critic", "unavailable-program"]}
    trace = build_trace(
        _Sources([ANSWER_RUN, failed], programs, [swarm]), {RECORD}, case_id="native"
    )
    assert {p["program_id"] for p in trace["programs"]} == {"field", "critic"}
    row = next(r for r in trace["runs"] if r["run_id"] == failed["id"])
    assert row["relation_to_case"]["relation_to_case"] == "program_member"
    assert any(f["run_id"] == failed["id"] for f in trace["failures"])
    assert any(op["run_id"] == failed["id"] for op in trace["operations"])
    checks = trace["completeness"]["reference_checks"]
    assert checks["missing_program_run_ids"] == ["unavailable-run"]
    assert checks["missing_swarm_program_ids"] == ["unavailable-program"]
    assert trace["completeness"]["status"] == "partial"
    assert trace["completeness"]["runs_program_members"] == 1
    assert trace["completeness"]["runs_mentioning_only"] == 0
    assert trace["programs"][1]["run_ids"] == programs[1]["run_ids"]
    assert trace["swarms"][0]["agent_ids"] == swarm["agent_ids"]


def test_record_id_substring_is_not_a_native_reference():
    assert _match({"results": {"record_id": RECORD + "0"}}, {RECORD}) is None
    assert _match({"results": {"record_id": "prose mentioning " + RECORD}}, {RECORD}) is None
    assert (
        _match({"results": {"reasoning_chain": {"context": [RECORD]}}}, {RECORD})[
            "relation_to_case"
        ]
        == "mentions_only"
    )


def test_a_context_run_with_explicit_membership_retains_its_failure():
    failure = {**MENTIONING_RUN, "status": "failed", "error": "member failure"}
    program = {"id": "program", "run_ids": [ANSWER_RUN["id"], failure["id"]]}
    trace = build_trace(_Sources([ANSWER_RUN, failure], [program]), {RECORD}, case_id="native")
    assert any(row["run_id"] == failure["id"] for row in trace["failures"])
    member = next(row for row in trace["runs"] if row["run_id"] == failure["id"])
    assert member["relation_to_case"]["mentioning_fields"] == ["results.reasoning_chain"]
    assert member["relation_to_case"]["producing_fields"] == []


@pytest.mark.parametrize(
    "membership",
    [{"run_ids": "run"}, {"run_ids": [None]}, {"events": {}}, {"events": [{"run_id": 3}]}],
)
def test_malformed_scheduler_membership_refuses_instead_of_selecting(membership):
    with pytest.raises(ValueError, match="Malformed native membership"):
        build_trace(
            _Sources([ANSWER_RUN], [{"id": "program", **membership}]), {RECORD}, case_id="native"
        )


def test_duplicate_native_program_ids_cannot_overwrite_membership():
    with pytest.raises(ValueError, match="Duplicate native identity"):
        build_trace(_Sources([ANSWER_RUN], [{"id": "p"}, {"id": "p"}]), {RECORD}, case_id="native")


def test_a_run_that_only_mentions_a_record_is_labelled_not_claimed():
    """The over-match this classification exists to stop: one record pulled in
    three runs, each looking equally like 'the run for this case'."""
    trace = _trace([ANSWER_RUN, MENTIONING_RUN])
    by_id = {r["run_id"]: r for r in trace["runs"]}

    assert by_id["run-answer-1"]["relation_to_case"]["relation_to_case"] == "produced"
    later = by_id["run-later-1"]["relation_to_case"]
    assert later["relation_to_case"] == "mentions_only"
    assert later["mentioning_fields"], "the matching field must be named"
    assert "did not write it" in later["note"]

    assert trace["completeness"]["runs_producing"] == 1
    assert trace["completeness"]["runs_mentioning_only"] == 1


def test_a_mentioning_run_contributes_no_operations_to_this_case():
    trace = _trace([ANSWER_RUN, MENTIONING_RUN])
    assert all(op["run_id"] == "run-answer-1" for op in trace["operations"])


def test_the_producing_field_is_named_so_selection_can_be_contested():
    match = _match(ANSWER_RUN, {RECORD, REVIEW})
    assert match["relation_to_case"] == "produced"
    assert "results.record_id" in match["producing_fields"]
    assert "results.generation_review.record_id" in match["producing_fields"]
    assert "results.generation_review.parent_record_id" in match["mentioning_fields"]


def test_review_parent_is_context_not_a_record_produced_by_the_review_run():
    run = copy.deepcopy(ANSWER_RUN)
    run["results"].pop("record_id")
    parent_match = _match(run, {RECORD})
    assert parent_match["relation_to_case"] == "mentions_only"
    assert parent_match["producing_fields"] == []
    assert "results.generation_review.parent_record_id" in parent_match["mentioning_fields"]
    review_match = _match(run, {REVIEW})
    assert review_match["relation_to_case"] == "produced"
    assert review_match["producing_fields"] == ["results.generation_review.record_id"]


def test_retention_and_nested_review_metadata_do_not_claim_record_production():
    for results in (
        {"retention_receipt": {"detail": RECORD}},
        {"generation_review": {"metadata": {"record_id": RECORD}, "record_id": "another"}},
        {"generation_review": {"record_id": [RECORD], "parent_record_id": RECORD}},
    ):
        match = _match({"results": results}, {RECORD})
        assert match["relation_to_case"] == "mentions_only"
        assert match["producing_fields"] == []


def test_parent_only_review_run_does_not_inflate_production_or_materialize_stages():
    later = copy.deepcopy(ANSWER_RUN)
    later["id"] = "later-review"
    later["results"].pop("record_id")
    trace = build_trace(_Sources([ANSWER_RUN, later]), {RECORD}, case_id="parent-context")
    assert trace["completeness"]["runs_producing"] == 1
    assert trace["completeness"]["runs_mentioning_only"] == 1
    assert all(operation.get("run_id") != "later-review" for operation in trace["operations"])


def test_no_records_selects_nothing():
    assert _match(ANSWER_RUN, set()) is None


def test_reused_account_is_not_produced_but_its_consumer_trace_remains_visible():
    consumer = copy.deepcopy(ANSWER_RUN)
    consumer["id"] = "consumer"
    consumer["results"].pop("generation_review")
    consumer["results"]["analysis_receipt"] = {
        "reused": True,
        "operation_id": "control-op-1",
        "producer_run_id": ANSWER_RUN["id"],
    }
    match = _match(consumer, {RECORD})
    assert match["relation_to_case"] == "reused_analysis"
    assert match["producing_fields"] == []
    assert match["reusing_fields"] == ["results.record_id"]
    trace = build_trace(_Sources([ANSWER_RUN, consumer]), {RECORD}, case_id="reuse")
    assert trace["completeness"]["runs_producing"] == 1
    assert trace["completeness"]["runs_reusing_analysis"] == 1
    assert any(op.get("run_id") == "consumer" for op in trace["operations"])


def test_reused_source_and_new_review_have_separate_result_classifications():
    run = copy.deepcopy(ANSWER_RUN)
    run["results"]["analysis_receipt"] = {"reused": True, "operation_id": "producer-op"}
    match = _match(run, {RECORD, REVIEW})
    assert match["relation_to_case"] == "produced"
    assert match["producing_fields"] == ["results.generation_review.record_id"]
    assert match["reusing_fields"] == ["results.record_id"]
    assert _match(run, {RECORD})["relation_to_case"] == "reused_analysis"
    assert _match(run, {REVIEW})["reusing_fields"] == []


@pytest.mark.parametrize("sharing", [{"reused": "true"}, {"reused": 1}, [], "shared"])
def test_malformed_reuse_receipt_cannot_default_to_production(sharing):
    with pytest.raises(ValueError, match="Malformed analysis reuse receipt"):
        _match({"results": {"record_id": RECORD, "analysis_receipt": sharing}}, {RECORD})


# ── failures stay visible (P2-05) ──────────────────────────────────────────


def test_a_failed_run_is_exported_with_its_stage_and_error():
    trace = _trace([FAILED_RUN], ids={RECORD})
    failure = next(f for f in trace["failures"] if f["run_id"] == "run-failed-1")
    assert failure["status"] == "failed"
    assert failure["stage_reached"] == "reasoning"
    assert "rejected an argument" in failure["error"]
    assert "look cleaner than it was" in failure["note"]


def test_another_runs_failure_is_not_attributed_to_this_case():
    failing_mention = {**MENTIONING_RUN, "status": "failed", "error": "unrelated"}
    trace = _trace([ANSWER_RUN, failing_mention])
    assert [f["run_id"] for f in trace["failures"]] == [], (
        "a run that merely mentions this record did not fail *for* this case"
    )
    # But it is still visible, with its relationship stated.
    assert any(r["run_id"] == "run-later-1" for r in trace["runs"])


# ── clocks and unavailability ──────────────────────────────────────────────


def test_clocks_keep_their_own_names():
    trace = _trace([ANSWER_RUN])
    for op in trace["operations"]:
        for clock in op["clocks"]:
            assert clock["kind"] == "execution"
            assert clock["note"], "a clock without a note says nothing about its source"


def test_an_unavailable_store_is_reported_rather_than_silently_empty():
    sources = _Sources([ANSWER_RUN])
    sources.unavailable["situated"] = "no store at chains.sqlite3"
    trace = build_trace(sources, {RECORD, REVIEW}, case_id="answer")
    assert trace["completeness"]["unavailable_stores"]["situated"]


def test_an_unknown_field_origin_is_refused():
    from khipu.trace_export import _origin

    assert _origin(1, "imported", "b")["origin"] == "imported"
    with pytest.raises(ValueError, match="unknown field origin"):
        _origin(1, "probably", "b")
