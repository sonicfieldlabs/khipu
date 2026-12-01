"""The Listening Station projection: receipts in, content-free typed events out.

Every test reads the constructed receipts in
``docs/contracts/station/fixtures/receipts.synthetic.json``. Strings containing
CANARY are content that must never reach an event.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu import station_projection as sp  # noqa: E402

FIXTURES = ROOT / "docs" / "contracts" / "station" / "fixtures"


def receipts() -> sp.Receipts:
    raw = json.loads((FIXTURES / "receipts.synthetic.json").read_text(encoding="utf-8"))
    return sp.Receipts(**{k: v for k, v in raw.items() if k != "note"})


def swarm() -> dict:
    return sp.timeline(receipts(), "swarm:swarm-synthetic")


def kinds(value: dict) -> list[str]:
    return [e["kind"] for e in value["events"]]


def by_kind(value: dict, kind: str) -> list[dict]:
    return [e for e in value["events"] if e["kind"] == kind]


def test_projection_is_deterministic_and_ids_are_unique():
    first, second = swarm(), swarm()
    assert first == second
    ids = [e["id"] for e in first["events"]]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("ev_") and len(i) == 27 for i in ids)
    assert [e["position"] for e in first["events"]] == list(range(len(ids)))


def test_no_content_reaches_an_event():
    for key in (
        "swarm:swarm-synthetic",
        "run:run-synthetic-a",
        "attention:chain-synthetic-a",
        "discovery:discovery-standalone",
    ):
        text = json.dumps(sp.timeline(receipts(), key)["events"])
        assert "CANARY" not in text, key
        assert "/Users/" not in text and "/opt/" not in text, key


def test_model_identities_are_reduced_to_their_leaf():
    account = by_kind(swarm(), "listening.account_retained")[0]
    assert account["actor"]["deployment"] == {
        "provider": "local-moss",
        "model": "MOSS-Audio-4B-Instruct",
    }
    assert account["facts"]["models"] == ["MOSS-Audio-4B-Instruct"]
    decision = by_kind(swarm(), "reasoning.decision_completed")[0]
    assert decision["actor"]["deployment"]["model"] == "small-reasoner"


def test_sound_identities_are_aliased_consistently():
    value = swarm()
    rendered = by_kind(value, "sounding.rendered")[0]
    alias = sp.sound_alias("sound_text-to-audio_CANARY_prompt_slug_in_the_identity_0001")
    assert rendered["refs"]["sound"] == alias
    nodes = {e["subject"]["id"] for e in by_kind(value, "graph.node_added")}
    assert "sound:" + alias in nodes
    edges = [e["facts"] for e in by_kind(value, "graph.edge_added")]
    assert any(
        f.get("target") == "sound:" + alias or f.get("source") == "sound:" + alias for f in edges
    )


def test_clocks_keep_their_names_and_missing_clocks_are_placed_not_invented():
    value = swarm()
    steps = [
        e for e in by_kind(value, "run.stage_completed") if e["refs"]["run"] == "run-synthetic-a"
    ]
    assert [s["facts"]["stage"] for s in steps] == [
        "source",
        "listening",
        "memory",
        "reasoning",
        "generation",
        "generation_review",
    ]
    assert steps[1]["clock"] == {"kind": "execution", "at": "2026-09-23T10:00:40+00:00"}
    account = by_kind(value, "listening.account_retained")[0]
    assert account["clock"]["kind"] == "ingestion"
    # A malformed step clock is absent, and the step is placed by its parent's clock.
    queue = next(e for e in by_kind(value, "run.stage_completed") if e["facts"]["stage"] == "queue")
    assert "clock" not in queue
    assert (
        queue["order_basis"] == "parent_clock" and queue["order_at"] == "2026-09-23T10:02:00+00:00"
    )
    reused = by_kind(value, "listening.analysis_reused")[0]
    assert "clock" not in reused and reused["order_basis"] == "parent_clock"


def test_failures_refusals_and_stops_are_emitted_as_themselves():
    value = swarm()
    failed = by_kind(value, "run.failed")[0]
    assert failed["status"] == "failed" and failed["facts"]["has_error"] is True
    assert failed["content_ref"] == {"kind": "run_error", "id": "run-synthetic-b"}
    assert by_kind(value, "signal.candidate_failed")
    assert by_kind(value, "operation.failed")
    assert any(e["status"] == "failed" for e in by_kind(value, "path.ended"))
    assert any(e["status"] == "stopped" for e in by_kind(value, "program.ended"))
    # A start event never carries the execution's final outcome.
    assert {e["status"] for e in by_kind(value, "run.admitted")} == {"admitted"}
    assert value["counts"]["failures"] == 4


def test_reuse_is_not_corroboration_and_a_generated_review_is_a_new_subject():
    value = swarm()
    reused = by_kind(value, "listening.analysis_reused")[0]
    assert reused["facts"] == {"independent_corroboration": False}
    assert reused["refs"]["producer_run"] == "run-synthetic-a"
    review = by_kind(value, "listening.generated_review")[0]
    assert review["facts"] == {"independent_corroboration": False, "new_subject": True}
    assert review["refs"]["parent_record"] == "akm_synthetic_a"


def test_program_cycles_stay_raw_and_modulation_is_its_own_family():
    value = swarm()
    steps = by_kind(value, "program.step")
    assert {(s["facts"]["cycle"], s["facts"]["step"]) for s in steps} == {(1, 1), (2, 1)}
    assert all(s["facts"]["index_convention"] == "unknown" for s in steps)
    modulation = by_kind(value, "modulation.applied")[0]
    assert modulation["family"] == "modulation"
    assert modulation["facts"]["destinations"] == ["source.seconds"]


def test_swarm_lanes_follow_agent_order_and_reach_runs():
    value = swarm()
    assert [lane["lane"] for lane in value["lanes"]] == ["listener-1", "listener-2"]
    lanes = {e["refs"]["run"]: e["actor"]["lane"] for e in by_kind(value, "run.admitted")}
    assert lanes == {
        "run-synthetic-a": "listener-1",
        "run-synthetic-c": "listener-1",
        "run-synthetic-b": "listener-2",
    }


def test_unresolved_references_become_boundaries():
    value = swarm()
    assert {(b["kind"], b["id"]) for b in value["boundaries"]} == {
        ("run", "run-synthetic-absent"),
        ("record", "akm_synthetic_missing"),
    }


def test_routing_decisions_are_named_for_read_time_disclosure():
    completed = by_kind(swarm(), "reasoning.decision_completed")[0]
    assert completed["refs"]["routing_decisions"] == ["routing-synthetic-1"]


def test_a_running_decision_is_requested_but_not_completed():
    value = sp.timeline(receipts(), "attention:chain-synthetic-a")
    requested = {e["refs"]["decision"] for e in by_kind(value, "reasoning.decision_requested")}
    completed = {e["refs"]["decision"] for e in by_kind(value, "reasoning.decision_completed")}
    assert requested == {"decision-synthetic-1", "decision-synthetic-2"}
    assert completed == {"decision-synthetic-1"}


def test_operations_join_only_through_their_exact_reference():
    value = swarm()
    operations = {
        e["subject"]["id"]
        for e in value["events"]
        if e["family"] == "processing" and e["subject"]["kind"] == "operation"
    }
    assert operations == {"op-synthetic-1", "op-synthetic-2"}


def test_live_projection_of_an_active_run_reports_its_current_stage():
    run = dict(
        receipts().runs[0],
        status="running",
        stage="generation",
        stage_started_at="2026-09-23T10:00:56+00:00",
        steps=receipts().runs[0]["steps"][:4],
    )
    events = sp.run_events(run, basis="observed_live", observed_at="2026-09-23T10:01:00+00:00")
    started = [e for e in events if e["kind"] == "run.stage_started"]
    assert started and started[0]["facts"]["stage"] == "generation"
    assert started[0]["basis"] == "observed_live" and started[0]["observed_at"]
    assert not [
        e
        for e in events
        if e["kind"].startswith("run.")
        and e["kind"] not in {"run.admitted", "run.stage_completed", "run.stage_started"}
    ]
    # The same receipt observed live and reconstructed later is the same event.
    later = sp.run_events(receipts().runs[0], basis="reconstructed_from_receipt")
    assert {e["id"] for e in events if e["kind"] == "run.stage_completed"} <= {
        e["id"] for e in later
    }


def test_the_sessions_index_lists_every_execution():
    index = sp.sessions(receipts())
    assert index["contract"] == sp.CONTRACT_SESSIONS
    assert index["counts"] == {
        "run": 3,
        "loop": 1,
        "chain": 1,
        "swarm": 1,
        "attention": 2,
        "discovery": 1,
        "session": 0,
    }
    for row in index["sessions"]:
        sp.timeline(receipts(), row["key"])


def test_unknown_sessions_and_vocabulary_are_refused():
    with pytest.raises(ValueError):
        sp.timeline(receipts(), "workspace:everything")
    with pytest.raises(KeyError):
        sp.timeline(receipts(), "loop:program-synthetic-chain")
    with pytest.raises(ValueError):
        sp.event(
            "gossip", "x", subject={}, basis="reconstructed_from_receipt", store="s", locator="l"
        )
    with pytest.raises(ValueError):
        sp.event("signal", "x", subject={}, basis="guessed", store="s", locator="l")


def test_a_malformed_row_is_a_problem_not_a_crash(tmp_path):
    db = sqlite3.connect(tmp_path / "control.sqlite3")
    db.execute("CREATE TABLE runs (id TEXT, updated TEXT, payload TEXT)")
    db.execute("INSERT INTO runs VALUES ('a', '', 'not json')")
    db.execute(
        "INSERT INTO runs VALUES ('b', '', ?)", (json.dumps({"id": "b", "status": "complete"}),)
    )
    db.commit()
    problems: list[dict] = []
    rows = sp.read_payloads(db, "runs", "runs", problems)
    assert [r["id"] for r in rows] == ["b"]
    assert problems == [{"locator": "runs[0]", "reason": "malformed receipt"}]
    assert sp.read_payloads(db, "missing", "missing", problems) == []
    assert problems[-1]["reason"].startswith("unreadable")


def test_a_receipt_that_breaks_one_family_does_not_break_the_timeline():
    value = receipts()
    value.chains[0]["decisions"] = "not a list of decisions"
    value.runs[2]["steps"] = [None, {"stage": "source", "at": "2026-09-23T10:03:01+00:00"}]
    timeline = sp.timeline(value, "swarm:swarm-synthetic")
    assert timeline["events"]


def test_the_contract_fixtures_are_current():
    result = subprocess.run(
        [sys.executable, "scripts/refresh_station_fixtures.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_a_circuits_moves_are_events_and_its_words_stay_out():
    """Circuit moves, cooled stations and released windows are additive kinds; the router's
    reasoning, its alternative reading, an error and a lease id never enter an event."""
    chain = {
        "id": "chain-circuit",
        "status": "complete",
        "created_at": "2026-11-13T17:00:00+00:00",
        "updated_at": "2026-11-13T17:05:00+00:00",
        "source": {"kind": "radio"},
        "decisions": [
            {
                "id": "chain-circuit_0",
                "fallback": {"from": "local_ecology", "to": "akouo"},
                "proposal": {
                    "candidate_id": "relisten_mode_3",
                    "arguments": {"route": {"heard_as": ["music", "signal", "CANARY heard"]}},
                },
                "prepared_context": {
                    "host_context": {"candidates": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}
                },
            },
        ],
        "moves": [
            {
                "action": "relisten",
                "status": "complete",
                "at": "2026-11-13T17:01:00+00:00",
                "record_id": "akm_b",
                "from_record_id": "akm_a",
                "decision_id": "chain-circuit_0",
                "source": {
                    "kind": "radio",
                    "ref": "locustream_1010",
                    "label": "CANARY label",
                    "route_preset": "signal",
                },
                "window_lease": {"id": "wl_CANARY", "sha256": "a" * 64},
                "circuit": {
                    "move": "relisten_same",
                    "layer": "focused",
                    "depth": 0,
                    "primary": "signal-inspection-listening",
                    "confidence": "high",
                    "decider": "akouo",
                    "reasoning": "CANARY reasoning",
                    "alternative_reading": "CANARY reading",
                },
            },
            {
                "action": "switch_source",
                "status": "complete",
                "at": "2026-11-13T17:02:00+00:00",
                "record_id": "akm_c",
                "source": {"kind": "radio", "ref": "locustream_2588"},
                "circuit": {
                    "move": "CANARY move",
                    "layer": "CANARY",
                    "confidence": "CANARY",
                    "decider": "local_ecology",
                },
            },
        ],
        "circuit": {
            "station_failures": [
                {
                    "source_key": "locustream_2588",
                    "at": "2026-11-13T17:03:00+00:00",
                    "error": "CANARY failure",
                    "cooled_until_window": 3,
                    "failures_in_a_row": 1,
                }
            ],
            "lease_receipts": [
                {
                    "id": "wl_CANARY",
                    "status": "released",
                    "deleted_at": "2026-11-13T17:02:00+00:00",
                    "reason": "CANARY reason",
                    "audio_deleted": True,
                    "record_ids": ["akm_a", "akm_b"],
                }
            ],
        },
    }
    events = sp.chain_events(chain, basis="reconstructed_from_receipt")
    text = json.dumps(events)
    assert "CANARY" not in text
    moves = [e for e in events if e["kind"] == "listening.circuit_move"]
    assert [m["facts"].get("move") for m in moves] == ["relisten_same", None], (
        "an unknown word is dropped"
    )
    first = moves[0]
    assert first["facts"] == {
        "move": "relisten_same",
        "layer": "focused",
        "depth": 0,
        "ear": "signal-inspection-listening",
        "confidence": "high",
        "station": "locustream_1010",
        "new_window": False,
        "held": True,
        "candidate": "relisten_mode_3",
        "offered": 3,
        "fallback_from": "local_ecology",
        "heard_as": ["music", "signal"],
    }
    # The router's alternative reading travels as content resolved at read time, not as a fact.
    assert first["content_ref"] == {"kind": "circuit_reading", "id": "chain-circuit", "move": 0}
    assert "content_ref" not in moves[1]
    assert (
        first["actor"]["deployment"]["provider"] == "akouo" and first["refs"]["record"] == "akm_b"
    )
    assert (
        moves[1]["facts"]["new_window"] is True
        and moves[1]["facts"]["station"] == "locustream_2588"
    )
    (cooled,) = [e for e in events if e["kind"] == "signal.station_cooled"]
    assert cooled["facts"] == {
        "station": "locustream_2588",
        "cooled_until_window": 3,
        "failures_in_a_row": 1,
    }
    (released,) = [e for e in events if e["kind"] == "listening.window_released"]
    assert released["facts"] == {"owner": "oida", "listenings": 2, "audio_deleted": True}
    assert released["refs"]["records"] == ["akm_a", "akm_b"]
    # A chain no circuit shaped gains nothing.
    plain = sp.chain_events({**chain, "circuit": None}, basis="reconstructed_from_receipt")
    assert not [
        e
        for e in plain
        if e["kind"]
        in {"listening.circuit_move", "signal.station_cooled", "listening.window_released"}
    ]


def test_a_circuits_marks_reach_the_station_map_without_their_words():
    projection = {
        "nodes": [
            {
                "id": "signal:abc",
                "kind": "signal",
                "label": "CANARY station",
                "circuit_station": True,
                "at": "2026-11-13T17:00:00Z",
            },
            {
                "id": "action:d0",
                "kind": "action",
                "label": "relisten",
                "circuit_move": "relisten_same",
                "layer": "focused",
                "ear": "signal-inspection-listening",
                "confidence": "high",
                "decider": "akouo",
                "held": True,
                "alternative_reading": "CANARY reading",
                "reason": "CANARY reason",
                "at": "2026-11-13T17:01:00Z",
            },
        ],
        "edges": [
            {
                "id": "e1",
                "source": "signal:abc",
                "target": "action:d0",
                "kind": "source_input",
                "edge_type": "source_input",
                "reason": "CANARY why",
            }
        ],
    }
    events = sp.graph_events(projection, basis="deterministic_derived", fallback_at=None)
    assert "CANARY" not in json.dumps(events)
    facts = {
        e["subject"]["id"]: e.get("facts") or {} for e in events if e["kind"] == "graph.node_added"
    }
    assert facts["signal:abc"]["circuit_station"] is True
    assert {
        k: facts["action:d0"][k] for k in ("circuit_move", "layer", "ear", "decider", "held")
    } == {
        "circuit_move": "relisten_same",
        "layer": "focused",
        "ear": "signal-inspection-listening",
        "decider": "akouo",
        "held": True,
    }


def test_a_run_names_what_set_it_by_digest_only():
    options = {
        "source": {"kind": "radio", "ref": "locustream_1010", "label": "CANARY label"},
        "circuit": {
            "enabled": True,
            "score": {
                "title": "CANARY title",
                "score_sha256": "a" * 64,
                "orientation_sha256": "b" * 64,
                "policy_sha256": "c" * 64,
            },
        },
    }
    run = {
        "id": "r1",
        "created_at": "2026-11-13T17:00:00+00:00",
        "options": options,
        "status": "complete",
    }
    (admitted,) = [
        e
        for e in sp.run_events(run, basis="reconstructed_from_receipt")
        if e["kind"] == "run.admitted"
    ]
    f = admitted["facts"]
    assert len(f["options_sha256"]) == 64 and f["score_policy_sha256"] == "c" * 64
    assert f["score_sha256"] == "a" * 64 and f["score_orientation_sha256"] == "b" * 64
    assert "CANARY" not in json.dumps(admitted)
    plain = sp.run_events(
        {**run, "options": {"source": {"kind": "library"}}}, basis="reconstructed_from_receipt"
    )
    assert "score_policy_sha256" not in plain[0]["facts"]


def test_a_moves_listening_says_what_it_took_in_numbers_only():
    """A circuit's listening carries the time it took (the whole call, Oída's own total and its
    generation), so a session read from the Station says how long each listening lasted."""
    from khipu.situated import listening_timing

    result = {
        "result": {
            "result": {
                "timings": {
                    "contract": "oida/listen-timings/v1",
                    "total_ms": 16480,
                    "stages": [
                        {"stage": "generate", "ms": 8664},
                        {"stage": "CANARY", "ms": "CANARY"},
                    ],
                }
            }
        }
    }
    assert listening_timing(result, 27.5) == {
        "elapsed_ms": 27500,
        "listen_ms": 16480,
        "generate_ms": 8664,
    }
    assert listening_timing({}, 3.2) == {"elapsed_ms": 3200}, (
        "an owner that names no timings leaves the wait alone"
    )
    assert listening_timing(
        {
            "result": {
                "timings": {"total_ms": "CANARY", "stages": [{"stage": "generate", "ms": True}]}
            }
        },
        1,
    ) == {"elapsed_ms": 1000}

    chain = {
        "id": "chain-timed",
        "status": "complete",
        "created_at": "2026-11-13T17:00:00+00:00",
        "updated_at": "2026-11-13T17:05:00+00:00",
        "source": {"kind": "radio"},
        "decisions": [],
        "moves": [
            {
                "action": "relisten",
                "status": "complete",
                "at": "2026-11-13T17:01:00+00:00",
                "record_id": "akm_b",
                "from_record_id": "akm_a",
                "source": {"kind": "radio", "route_preset": "signal"},
                "listening": {
                    "elapsed_ms": 27500,
                    "listen_ms": 16480,
                    "generate_ms": 8664,
                    "note": "CANARY",
                },
            },
            {
                "action": "switch_source",
                "status": "complete",
                "at": "2026-11-13T17:02:00+00:00",
                "record_id": "akm_c",
                "source": {"kind": "radio"},
                "listening": {"elapsed_ms": "CANARY"},
            },
            {
                "action": "switch_source",
                "status": "complete",
                "at": "2026-11-13T17:03:00+00:00",
                "record_id": "akm_d",
                "source": {"kind": "radio"},
            },
        ],
    }
    events = sp.chain_events(chain, basis="reconstructed_from_receipt")
    assert "CANARY" not in json.dumps(events)
    heard = [e for e in events if e["kind"] in {"listening.relisten", "listening.move"}]
    assert heard[0]["facts"] == {
        "action": "relisten",
        "route_preset": "signal",
        "latency_ms": 27500,
        "listen_ms": 16480,
        "generate_ms": 8664,
    }
    assert "latency_ms" not in heard[1]["facts"] and "latency_ms" not in heard[2]["facts"]
