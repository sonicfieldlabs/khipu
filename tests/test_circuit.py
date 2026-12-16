"""Listening circuits: station rules, radio moves, declared moves and the run's memory."""

import pytest
from fastapi import HTTPException
from test_situated import decision_settings, serves_by_memory, settings

from khipu.circuit import (
    StationRules,
    circuit_context,
    circuit_step,
    generation_candidates,
    move_of,
    order_stations,
    radio_candidates,
    station_state,
)
from khipu.listening import Selection
from khipu.routing_candidates import validate_decision
from khipu.situated import SituatedRunner

STATIONS = ["somafm", "somafm_dronezone", "somafm_defcon", "station_d"]


def memory(**sources):
    windows = max([s.get("last_window", 0) for s in sources.values()] + [0])
    return {
        "current_source": next(iter(sources), None),
        "totals": {"windows": windows},
        "sources": sources,
    }


def test_rules_bound_dwell_and_name_themselves():
    rules = StationRules(enabled=True, dwell_min=2, dwell_max=3, stations=STATIONS)
    assert "dwell 2-3" in rules.describe()
    with pytest.raises(ValueError):
        StationRules(dwell_min=4, dwell_max=2)
    with pytest.raises(ValueError):
        StationRules(stations=["a", "a"])
    staying = memory(somafm={"dwell": 1, "last_window": 1})
    assert station_state(staying, "somafm", rules) | {} == {
        "dwell": 1,
        "must_move": False,
        "prefer_stay": True,
        "rule": "dwell 1 of 2-3",
    }
    assert station_state(memory(somafm={"dwell": 3, "last_window": 3}), "somafm", rules)[
        "must_move"
    ]
    assert station_state(staying, "elsewhere", rules)["dwell"] == 0


def test_patterns_order_stations_and_cooling_ones_wait():
    rules = StationRules(enabled=True, cooldown=3, stations=STATIONS)
    heard = memory(
        somafm={"dwell": 1, "last_window": 10, "windows": 4},
        somafm_dronezone={"dwell": 0, "last_window": 9, "windows": 1},
        somafm_defcon={"dwell": 0, "last_window": 2, "windows": 6},
    )
    assert order_stations(heard, STATIONS, "somafm", rules) == [
        "station_d",
        "somafm_defcon",
        "somafm_dronezone",
    ]
    robin = rules.model_copy(update={"pattern": "round_robin"})
    assert order_stations(heard, STATIONS, "somafm_dronezone", robin) == [
        "somafm_defcon",
        "station_d",
        "somafm",
    ]
    novelty = rules.model_copy(update={"pattern": "novelty"})
    assert order_stations(heard, STATIONS, "somafm", novelty)[0] == "station_d"


def test_radio_and_sounding_candidates():
    rules = StationRules(enabled=True, stations=STATIONS)
    rows = radio_candidates(
        memory(somafm={"dwell": 1, "last_window": 1}), "somafm", rules, {"somafm": "Groove"}
    )
    assert rows[0] == {
        "id": "fragment",
        "action": "switch_source",
        "description": "Hear a new window of Groove",
        "arguments": {"source_key": "somafm", "source_kind": "radio"},
    }
    assert [r["action"] for r in rows] == ["switch_source"] * 4
    assert (
        move_of(rows[0], "somafm") == "new_fragment"
        and move_of(rows[1], "somafm") == "switch_source"
    )
    catalog = {
        "generators": [
            {"id": "synth-string", "purpose": "music", "size": "cpu", "available": True},
            {
                "id": "sm-music",
                "name": "Small Music",
                "purpose": "music",
                "size": "small",
                "available": True,
                "recommended_duration": 20,
            },
            {
                "id": "sm-sfx",
                "name": "Small SFX",
                "purpose": "sfx",
                "size": "small",
                "available": False,
            },
            {"id": "medium", "purpose": "any", "size": "medium", "available": True},
        ]
    }
    sounding = generation_candidates(catalog)
    assert [c["id"] for c in sounding] == ["generate_music"]
    assert sounding[0]["arguments"] == {
        "generation_model": "sm-music",
        "generation_purpose": "music",
        "generation_seconds": 20,
    }


def test_context_and_step_records_follow_the_decision():
    rules = StationRules(enabled=True, stations=STATIONS)
    ctx = circuit_context(
        memory(somafm={"dwell": 5, "last_window": 5}),
        "somafm",
        rules,
        layer="focused",
        depth=1,
        heard_modes=["a", "a"],
        heard_listening_modes=["music"],
    )
    assert (
        ctx["must_move"]
        and ctx["heard_modes"] == ["a"]
        and ctx["frame"] is None
        and ctx["max_depth"] == 2
    )
    offered = radio_candidates(None, "somafm", rules) + [
        {"id": "stop", "action": "stop", "arguments": {}}
    ]
    decision = {
        "id": "dec_1",
        "action": "switch_source",
        "provider_id": "akouo",
        "proposal": {
            "candidate_id": "station_0",
            "arguments": {
                "source_key": offered[1]["arguments"]["source_key"],
                "source_kind": "radio",
                "layer": "general",
                "reasoning": "Dwell reached.",
                "route": {
                    "primary": "ecological-posthuman-listening",
                    "confidence": "medium",
                    "heard_as": ["soundscape"],
                    "router": "akouo-contract/router 0.13.0",
                },
            },
        },
    }
    step = circuit_step(
        decision,
        offered,
        current_key="somafm",
        from_akousma_id="akm_1",
        depth=0,
        rules=rules,
        remaining={"steps": 3},
        step_id="stp_1",
    )
    assert (
        step["move"] == "switch_source"
        and step["layer"] == "general"
        and step["decider"]["kind"] == "router"
    )
    assert (
        step["route"]["primary"] == "ecological-posthuman-listening"
        and step["reasoning"] == "Dwell reached."
    )
    from akousma.listening_circuit import listening_circuit_errors

    step["to_akousma_id"] = "akm_2"
    assert (
        listening_circuit_errors(
            {
                "contract": "earworm/listening-circuit/v1",
                "run": {"session_id": "ses_1", "source_key": "somafm"},
                "steps": [step],
            }
        )
        == []
    )


def test_candidate_bound_arguments_cannot_be_changed_by_the_decider():
    offered = [
        {
            "id": "generate_music",
            "action": "generate",
            "arguments": {"generation_model": "sm-music", "generation_purpose": "music"},
        }
    ]
    request = {
        "request_id": "r",
        "chain_id": "c",
        "record_id": "akm_1",
        "context": {"candidates": offered},
    }
    decision = {
        "id": "r",
        "chain_id": "c",
        "record_id": "akm_1",
        "action": "generate",
        "prepared_context": {"host_context": {"candidates": offered}},
        "proposal": {
            "candidate_id": "generate_music",
            "action": "generate",
            "arguments": {"generation_model": "medium", "generation_purpose": "music"},
        },
        "decision": {"next_move": {}},
    }
    assert "generation_model" in validate_decision(decision, request)
    decision["proposal"]["arguments"]["generation_model"] = "sm-music"
    assert validate_decision(decision, request) is None


def radio_world(tmp_path, actions, **circuit):
    calls, heard, puts = [], [], []
    source = Selection(
        kind="radio", ref="somafm", label="Groove", model_id="instruct", route_preset="basic"
    )

    def listen(selection, **kw):
        from khipu.listening import DECLARED_CIRCUIT

        heard.append((selection, DECLARED_CIRCUIT.get()))
        return dict(result={"akousma_id": "akm_" + str(len(heard) + 1)})

    runner = SituatedRunner({}, listen, tmp_path)
    policy = settings()
    policy.update(
        enabled=False,
        provider_id="local_structured",
        decision=decision_settings(
            provider_id=None, allowed_actions=["stop", "switch_source", "generate"]
        ),
        circuit={
            "enabled": True,
            "stations": STATIONS,
            "dwell_min": 1,
            "dwell_max": 2,
            "sounding": False,
            **circuit,
        },
    )
    sequence = list(actions)
    stored = {}

    @serves_by_memory
    def call(owner, path, payload=None, **kwargs):
        calls.append((owner, path, payload))
        if path.endswith("/config"):
            return policy
        if path == "/listening/options":
            return {
                "route_presets": [{"id": "basic", "enabled_by_default": True}],
                "controls": {"modes": []},
                "models": [],
            }
        if path == "/workspace/library":
            return {"items": []}
        if owner == "akousmata" and path.startswith("/api/runs/") and path.endswith("/memory"):
            puts.append(payload)
            stored["memory"] = payload["memory"]
            return {
                "session_id": payload["memory"]["session_id"],
                "revision": payload["memory"]["revision"],
            }
        if owner == "akousmata" and path.startswith("/api/runs/"):
            raise HTTPException(404, "run not found")
        if "/routing/inquiry/" in path:
            return {
                "record_refs": [],
                "sha256": "b" * 64,
                "web_query": "",
                "available_relations": [],
                "selected_terms": [],
            }
        if path.endswith("/routing/admit"):
            return {"status": "admitted"}
        if path.endswith("/routing/jobs"):
            wanted = sequence.pop(0) if sequence else "stop"
            candidate = next(
                (c for c in payload["context"]["candidates"] if wanted in (c["id"], c["action"])),
                None,
            )
            action = candidate["action"] if candidate else "stop"
            arguments = dict(candidate["arguments"]) if candidate else {}
            proposal_arguments = {
                **arguments,
                "layer": "general",
                "reasoning": "fixture move",
                "route": {
                    "primary": "ecological-posthuman-listening",
                    "confidence": "medium",
                    "heard_as": ["soundscape"],
                    "router": "fixture",
                },
            }
            return {
                "status": "complete",
                "id": payload["request_id"],
                "result": dict(
                    id=payload["request_id"],
                    chain_id=payload["chain_id"],
                    status="complete",
                    record_id=payload["record_id"],
                    action=action,
                    prepared_context={"host_context": payload["context"]},
                    proposal={
                        "candidate_id": candidate["id"] if candidate else None,
                        "action": action,
                        "arguments": proposal_arguments,
                    },
                    provider_id=payload["settings"].get("provider_id"),
                    basis="deterministic rubric; no model used",
                    probabilities=None,
                    decision=dict(
                        summary="fixture",
                        findings=[],
                        next_move=dict(action=action, reason="fixture", **arguments),
                    ),
                ),
            }
        raise AssertionError(f"unexpected call {owner} {path}")

    runner.call = call
    return runner, source, calls, heard, puts, policy


def test_a_radio_circuit_moves_between_stations_declares_its_moves_and_keeps_its_memory(tmp_path):
    runner, source, calls, heard, puts, policy = radio_world(tmp_path, ["fragment", "station_0"])
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    assert [h.kind for h, _ in heard] == ["radio", "radio"]
    assert heard[0][0].ref == "somafm" and heard[1][0].ref not in {"somafm"}
    moves = [declared["steps"][0] for _, declared in heard]
    assert [m["move"] for m in moves] == ["new_fragment", "switch_source"]
    assert moves[0]["from_akousma_id"] == "akm_1" and moves[0]["decider"]["provider"] == "akouo"
    routing = [p for _, path, p in calls if path.endswith("/routing/jobs")]
    assert routing[0]["settings"]["provider_id"] == "akouo", (
        "a circuit defaults to the AKOÚŌ decider"
    )
    first = routing[0]["context"]["circuit"]
    assert (
        first["source_key"] == "somafm" and first["prefer_stay"] is False and first["frame"] is None
    )
    assert routing[1]["context"]["circuit"]["must_move"], "dwell 2 reached after the new window"
    assert [p["expected_revision"] for p in puts] == [None, 1, 2]
    final = puts[-1]["memory"]
    assert final["totals"]["windows"] == 3 and final["totals"]["moves"] == {
        "new_fragment": 1,
        "switch_source": 1,
    }
    assert final["sources"]["somafm"]["visits"] == 1 and final["sources"]["somafm"]["dwell"] == 2
    assert result["circuit"]["memory"]["unsynced"] is False
    assert [m.get("circuit", {}).get("move") for m in result["moves"]] == [
        "new_fragment",
        "switch_source",
    ]


def test_without_a_circuit_the_loop_is_unchanged(tmp_path):
    runner, source, calls, heard, puts, policy = radio_world(tmp_path, [])
    policy["circuit"]["enabled"] = False
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete" and "circuit" not in result
    assert not puts and not heard
    routing = [p for _, path, p in calls if path.endswith("/routing/jobs")]
    assert "circuit" not in routing[0]["context"]


def test_a_run_may_ask_for_a_circuit():
    from khipu.control import RunOptions

    options = RunOptions.model_validate(
        {
            "source": {"kind": "radio", "label": "Groove", "ref": "somafm"},
            "circuit": {"enabled": True, "stations": STATIONS, "dwell_max": 3},
        }
    )
    assert options.circuit.enabled and options.circuit.frame is None
    with pytest.raises(ValueError):
        RunOptions.model_validate(
            {
                "source": {"kind": "radio", "label": "G", "ref": "somafm"},
                "circuit": {"dwell_min": 5, "dwell_max": 2},
            }
        )


def test_a_circuit_offers_the_modes_a_radio_account_calls_for_first():
    from khipu.circuit import circuit_options

    owner = {
        "controls": {
            "modes": [
                "agent-native-listening",
                "signal-inspection-listening",
                "corpus-listening",
                "musical-aesthetic-listening",
                "ecological-posthuman-listening",
            ]
        }
    }
    shown = circuit_options(owner)["controls"]["modes"]
    assert shown[:3] == [
        "musical-aesthetic-listening",
        "ecological-posthuman-listening",
        "signal-inspection-listening",
    ]
    assert sorted(shown) == sorted(owner["controls"]["modes"]), "nothing is added or lost"
    assert owner["controls"]["modes"][0] == "agent-native-listening", (
        "the owner's options are not changed"
    )


def test_a_live_window_with_no_retained_excerpt_is_not_offered_for_re_listening(tmp_path):
    runner, source, calls, heard, puts, policy = radio_world(tmp_path, ["station_0"])
    policy["rules"]["relisten"] = "gaps"
    original = runner.call

    def call(owner, path, payload=None, **kwargs):
        if owner == "germ" and path.startswith("/workspace/library/by-memory/"):
            return {"items": []}
        if owner == "oida" and path == "/listening/options":
            return {
                "route_presets": [
                    {"id": "basic", "enabled_by_default": True},
                    {"id": "music", "enabled_by_default": True},
                ],
                "controls": {"modes": []},
                "models": [],
            }
        return original(owner, path, payload, **kwargs)

    runner.call = call
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    routing = [p for _, path, p in calls if path.endswith("/routing/jobs")]
    assert not any(c["action"] == "relisten" for c in routing[0]["context"]["candidates"])
    assert result["circuit"]["not_offered"][0]["actions"] == ["relisten", "analyze"]


def test_a_sounding_heard_back_is_not_offered_for_re_listening_when_the_run_keeps_no_audio(
    tmp_path,
):
    """On real models (13 November 2026) a session's second loop sounded, heard the sounding
    back, and was offered a re-listening of it; the run kept no audio, so it failed."""
    runner, source, calls, heard, puts, policy = radio_world(
        tmp_path, ["generate_music", "fragment"], sounding=True
    )
    policy["rules"].update(generate=True, max_generations=1, loop=True, relisten="gaps")
    original = runner.call
    key = "c" * 64

    def call(owner, path, payload=None, **kwargs):
        if owner == "germ" and path == "/workspace/capabilities":
            return {
                "generators": [
                    {
                        "id": "sm-music",
                        "name": "Small Music",
                        "purpose": "music",
                        "size": "small",
                        "available": True,
                        "recommended_duration": 20,
                    }
                ]
            }
        if owner == "germ" and path == "/workspace/render":
            return {"jobs": [{"job_id": "job-1"}]}
        if owner == "germ" and path == "/jobs/job-1":
            return {
                "job_id": path.split("/")[-1],
                "status": "done",
                "metrics": {"execution_state": "settled", "receipt_ready": True},
            }
        if owner == "germ" and path == "/workspace/jobs/job-1/sounds":
            return {"items": [{"key": key, "title": "sounded", "kind": "generated"}]}
        if owner == "germ" and path == f"/library/audio/{key}/resolve":
            return {"sha256": "d" * 64, "duration": 20.0}
        if owner == "germ" and path.startswith("/workspace/library/by-memory/"):
            return {"items": []}
        if owner == "oida" and path == "/listening/options":
            return {
                "route_presets": [
                    {"id": "basic", "enabled_by_default": True},
                    {"id": "music", "enabled_by_default": True},
                ],
                "controls": {"modes": []},
                "models": [],
            }
        return original(owner, path, payload, **kwargs)

    runner.call = call
    result = runner.follow(
        "akm_1", source, policy=policy, retention={"effective_mode": "do_not_preserve"}
    )
    assert result["status"] == "complete", result
    routing = [p for _, path, p in calls if path.endswith("/routing/jobs")]
    after_review = routing[1]["context"]["candidates"]
    assert not any(c["action"] == "relisten" for c in after_review), (
        "nothing of the sounding's listening is kept"
    )
    assert any("keeps no audio" in n["reason"] for n in result["circuit"]["not_offered"])


@pytest.mark.parametrize("stagnation", [False, True], ids=["patience off", "patience 2"])
def test_after_listening_to_what_it_sounded_the_circuit_stays_at_its_station(tmp_path, stagnation):
    runner, source, calls, heard, puts, policy = radio_world(
        tmp_path, ["generate_music", "fragment"], sounding=True
    )
    policy["rules"].update(generate=True, max_generations=1, loop=True)
    # A circuit's moves are its progress: two decisions without a new relation do not end it.
    policy["boundaries"].update(stop_when_stagnant=stagnation, patience=2)
    original = runner.call
    key = "c" * 64

    def call(owner, path, payload=None, **kwargs):
        if owner == "germ" and path == "/workspace/capabilities":
            return {
                "generators": [
                    {
                        "id": "sm-music",
                        "name": "Small Music",
                        "purpose": "music",
                        "size": "small",
                        "available": True,
                        "recommended_duration": 20,
                    }
                ]
            }
        if owner == "germ" and path == "/workspace/render":
            return {"jobs": [{"job_id": "job-1"}]}
        if owner == "germ" and path == "/jobs/job-1":
            return {
                "job_id": path.split("/")[-1],
                "status": "done",
                "metrics": {"execution_state": "settled", "receipt_ready": True},
            }
        if owner == "germ" and path == "/workspace/jobs/job-1/sounds":
            return {"items": [{"key": key, "title": "sounded", "kind": "generated"}]}
        if owner == "germ" and path == f"/library/audio/{key}/resolve":
            return {"sha256": "d" * 64, "duration": 20.0}
        if owner == "germ" and path.startswith("/workspace/library/by-memory/"):
            return {"items": []}
        return original(owner, path, payload, **kwargs)

    runner.call = call
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    routing = [p for _, path, p in calls if path.endswith("/routing/jobs")]
    assert len(routing) >= 2
    second = routing[1]["context"]
    assert {c["id"] for c in second["candidates"] if c["action"] == "switch_source"} >= {
        "fragment",
        "station_0",
    }
    assert not any(c["id"].startswith("source_") for c in second["candidates"]), (
        "no library sound is offered"
    )
    assert second["circuit"]["source_key"] == "somafm" and second["circuit"]["depth"] == 1
    kinds = [h.kind for h, _ in heard]
    assert kinds[-1] == "radio" and heard[-1][0].ref == "somafm", "the new window is the station's"
    sound = heard[0][1]["steps"][0]
    assert (sound["move"], sound["layer"], sound["depth"]) == ("sound", "sounding", 1)


def test_two_soundings_in_one_loop_are_heard_under_two_operations(tmp_path):
    runner, source, calls, heard, puts, policy = radio_world(
        tmp_path, ["generate_music", "generate_music", "fragment"], sounding=True, max_depth=2
    )
    policy["rules"].update(generate=True, max_generations=2, loop=True)
    original, listen, operations = runner.call, runner.listen, []
    keys = iter(["c" * 64, "e" * 64])
    made = {}

    def call(owner, path, payload=None, **kwargs):
        if owner == "germ" and path == "/workspace/capabilities":
            return {
                "generators": [
                    {
                        "id": "sm-music",
                        "name": "Small Music",
                        "purpose": "music",
                        "size": "small",
                        "available": True,
                        "recommended_duration": 20,
                    }
                ]
            }
        if owner == "germ" and path == "/workspace/render":
            made["job"] = f"job-{len(made.get('jobs', [])) + 1}"
            made.setdefault("jobs", []).append(made["job"])
            return {"jobs": [{"job_id": made["job"]}]}
        if owner == "germ" and path.startswith("/jobs/job-"):
            return {
                "job_id": path.split("/")[-1],
                "status": "done",
                "metrics": {"execution_state": "settled", "receipt_ready": True},
            }
        if owner == "germ" and path.startswith("/workspace/jobs/job-") and path.endswith("/sounds"):
            return {"items": [{"key": next(keys), "title": "sounded", "kind": "generated"}]}
        if owner == "germ" and path.startswith("/library/audio/") and path.endswith("/resolve"):
            return {"sha256": "d" * 64, "duration": 20.0}
        if owner == "germ" and path.startswith("/workspace/library/by-memory/"):
            return {"items": []}
        return original(owner, path, payload, **kwargs)

    def listening(selection, **kw):
        operations.append(kw.get("operation_id"))
        return listen(selection, **kw)

    runner.call, runner.listen = call, listening
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    reviews = [o for o in operations if "-review" in o]
    assert len(reviews) == 2 and len(set(reviews)) == 2, (
        "an owner refuses an operation id it has already run"
    )
    assert reviews[0].endswith("-review"), "the first review keeps the id it always had"


def test_an_unanswered_status_read_does_not_end_the_run(tmp_path):
    runner, source, calls, heard, puts, policy = radio_world(tmp_path, ["fragment"])
    original = runner.call
    jobs, reads = {}, []

    def call(owner, path, payload=None, **kwargs):
        if path.endswith("/routing/jobs"):
            jobs[payload["request_id"]] = original(owner, path, payload, **kwargs)
            return {"status": "running", "id": payload["request_id"]}
        if "/routing/jobs/" in path and not path.endswith("/cancel"):
            reads.append(path)
            if len(reads) == 1:
                # Oída too busy to answer within the read's timeout.
                raise HTTPException(
                    503, "Source service unavailable or returned an invalid response"
                )
            return jobs[path.rsplit("/", 1)[1]]
        return original(owner, path, payload, **kwargs)

    runner.call = call
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    assert [h.ref for h, _ in heard] == ["somafm"], "the decided fragment was heard"
    assert result["decisions"][0]["scheduling"]["unanswered_status_reads"] == 1
    assert not any(path.endswith("/cancel") for _, path, _ in calls)


def test_a_circuit_that_reaches_its_operation_bound_completes_and_says_why(tmp_path):
    runner, source, calls, heard, puts, policy = radio_world(
        tmp_path, ["fragment", "station_0", "fragment"]
    )
    policy["boundaries"].update(max_operations=3, stop_when_stagnant=False)
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    assert result["stopping_reason"].startswith("Compute operation budget reached")
    assert "error" not in result or not result["error"]
    statuses = [m["status"] for m in result["moves"]]
    assert "planned" not in statuses and "running" not in statuses
    unrun = [m for m in result["moves"] if m["status"] == "not_admitted"]
    assert all(m["reason"].startswith("Compute operation budget reached") for m in unrun)
    assert len(heard) == len([m for m in result["moves"] if m["status"] == "complete"])
