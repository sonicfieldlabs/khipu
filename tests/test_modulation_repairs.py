"""Regressions for the modulation repairs of the 2026-09-10 audit.

Each test names the finding it pins. The suite was green before these repairs because
it exercised the engine with shapes the production owners never send: numeric
timestamps, an explicitly supplied clock, and a stub decider. These tests use the
owners' real shapes instead.
"""

import json
import threading
import time
from contextlib import contextmanager

import pytest
from conftest import options
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from khipu import modulation as mod
from khipu.control import RunOptions, record_evidence
from khipu.discovery import DiscoveryOptions
from khipu.modulation_router import build_router
from khipu.programs import (
    CosmicReader,
    Plan,
    ProgramService,
    Submit,
    plan_summary,
)


@pytest.fixture
def modulation_client(service):  # noqa: F811
    control, _, _, _ = service
    programs = ProgramService(control)
    app = FastAPI()
    app.include_router(
        build_router({"oida": "http://127.0.0.1:5190"}, lambda: control, lambda: programs)
    )
    return TestClient(app)


def seconds_route(**changes):
    return mod.Modulation(
        enabled=True,
        sources=[mod.SequencerSource(id="seq-1", values=[0.0, 1.0], step_length_steps=1.0)],
        routes=[mod.Route(id="r1", source_id="seq-1", destination="listening.seconds", **changes)],
    )


# --- A · slew smoothing reaches the step options ----------------------------


def test_slew_smooths_between_boundaries():
    engine = mod.Engine(seconds_route(slew_seconds=60.0))
    first, _, _ = engine.apply(options(), engine.sample(0.0, 0, 0), plan={}, seconds=0.0)
    second, _, _ = engine.apply(options(), engine.sample(1.0, 0, 1), plan={}, seconds=1.0)
    # One second into a sixty-second slew the window has barely moved; without the
    # clock it jumped the full range in a single step.
    assert first.source.seconds == pytest.approx(1.0)
    assert 1.0 < second.source.seconds < 4.0


def test_loop_gives_apply_the_admission_clock(service, monkeypatch):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    seen = []
    original = mod.Engine.apply

    def apply(self, run_options, samples, plan=None, labels=None, seconds=0.0):
        seen.append(seconds)
        return original(self, run_options, samples, plan=plan, labels=labels, seconds=seconds)

    monkeypatch.setattr(mod.Engine, "apply", apply)
    p.start(
        Submit(
            request_id="slewed",
            plan=Plan(
                steps=[options()],
                kind="loop",
                cycles=2,
                limits={"stop_when_stagnant": False},
                modulation=seconds_route(slew_seconds=30.0),
            ),
        )
    )
    p.thread.join(5)
    assert p.get("slewed")["status"] == "complete"
    assert len(seen) == 2
    assert seen[1] > 0.0  # the second admission carried a later clock, so slew advances


# --- B · cosmic staleness -----------------------------------------------------


def test_iso_timestamps_age():
    from datetime import UTC, datetime, timedelta

    spec = mod.CosmicSource(id="c", signal_id="solar_wind", max_age_seconds=60.0)
    old = (datetime.now(UTC) - timedelta(hours=6)).isoformat().replace("+00:00", "Z")
    value, stale, basis = mod.cosmic_value(
        spec,
        {"normalized": 0.9, "timestamp": old, "confidence": "high"},
        now=time.time(),
        previous=0.2,
    )
    assert stale is True
    assert value == pytest.approx(0.2)  # held, because the reading is six hours old
    assert "older than 60s" in basis


def test_owner_stale_bound_tightens_the_operator_maximum():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind", max_age_seconds=3600.0)
    _, stale, basis = mod.cosmic_value(
        spec,
        {"normalized": 0.5, "timestamp": 1000.0, "staleAfterSeconds": 60, "confidence": "high"},
        now=1400.0,
    )
    assert stale is True and "older than 60s" in basis


def test_unreadable_timestamp_yields_no_false_age():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind", max_age_seconds=1.0)
    _, stale, basis = mod.cosmic_value(
        spec, {"normalized": 0.5, "timestamp": "not a time"}, now=time.time()
    )
    assert stale is False and "old" not in basis


def test_engine_ages_cosmic_readings_without_being_told_the_time():
    from datetime import UTC, datetime, timedelta

    spec = mod.CosmicSource(id="cosmo-1", signal_id="x", max_age_seconds=30.0)
    engine = mod.Engine(mod.Modulation(enabled=True, sources=[spec], routes=[]))
    old = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    sample = engine.sample(0.0, observations={"x": {"normalized": 0.4, "timestamp": old}})[0]
    assert sample["stale"] is True


def test_a_held_reading_is_never_reported_as_current():
    moment = {"t": 0.0}
    fail = {"now": False}

    def call(owner, path):
        if fail["now"]:
            raise OSError("cosmoaudition is down")
        return {"signals": [{"sourceId": "x", "normalized": 0.4}]}

    reader = CosmicReader(call, clock=lambda: moment["t"])
    assert reader("x", "live") == {"sourceId": "x", "normalized": 0.4}
    fail["now"] = True
    moment["t"] = 120.0
    held = reader("x", "live")
    assert held["normalized"] == 0.4
    assert held["_held_seconds"] == pytest.approx(120.0)
    _, stale, basis = mod.cosmic_value(mod.CosmicSource(id="c", signal_id="x"), held)
    assert stale is True and "owner unreachable" in basis


# --- C · live and fixture reads are separate --------------------------------


def test_live_and_fixture_reads_do_not_share_a_cache_entry():
    reads = []

    def call(owner, path):
        if path.startswith("/api/snapshot"):
            reads.append(path)
        return {"signals": [{"sourceId": "x", "normalized": 0.4 if "live" in path else 0.9}]}

    reader = CosmicReader(call, clock=lambda: 0.0)
    assert reader("x", "live")["normalized"] == 0.4
    assert reader("x", "fixture")["normalized"] == 0.9
    assert len(reads) == 2


# --- E · parameter routes do not compound -----------------------------------


def test_add_mode_parameter_route_offsets_the_declared_value_once():
    plan = mod.Modulation(
        enabled=True,
        sources=[
            mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95),
            mod.LFOSource(id="lfo-2", waveform="sine", period_seconds=60.0),
        ],
        routes=[
            mod.Route(
                id="r1",
                source_id="lfo-1",
                destination="modulation.lfo-2.period_seconds",
                mode="add",
                amount=0.001,
            )
        ],
    )
    engine = mod.Engine(plan)
    resolved = []
    for step in range(4):
        engine.sample(float(step), 0, step)
        resolved.append(engine._overrides["lfo-2"]["period_seconds"])
    # A constant source gives a constant offset; it used to grow every sample.
    assert len(set(resolved)) == 1
    assert resolved[0] == pytest.approx(60.0 + 0.001 * (86400.0 - 0.25), rel=1e-6)
    # Only the first sample moved the parameter, so only it is recorded.
    assert engine.last_parameter_changes == []


# --- F · original-source territory ------------------------------------------


def test_source_territory_refuses_a_signal_route():
    with pytest.raises(ValidationError, match="same source in every step"):
        Plan(
            steps=[options()],
            kind="loop",
            cycles=2,
            limits={"scope": "source"},
            modulation=mod.Modulation(
                enabled=True,
                sources=[mod.SequencerSource(id="s", values=[0.0, 1.0], step_length_steps=1.0)],
                routes=[
                    mod.Route(
                        id="r",
                        source_id="s",
                        destination="source.ref",
                        options=["a" * 64, "b" * 64],
                    )
                ],
            ),
        )


def test_stored_source_territory_plan_degrades_to_a_refusal():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="s", values=[1.0], step_length_steps=1.0)],
            routes=[
                mod.Route(
                    id="r", source_id="s", destination="source.ref", options=["b" * 64, "c" * 64]
                )
            ],
        )
    )
    samples = engine.sample(0.0, 0, 0)
    resolved, applied, skipped = engine.apply(
        options(), samples, plan={"limits": {"scope": "source"}}
    )
    assert resolved.source.ref == "a" * 64
    assert applied == []
    assert skipped[0]["reason"] == "original-source territory forbids changing the signal"


# --- G · generation permission is never assumed ------------------------------


def test_generation_is_refused_when_the_plan_says_nothing():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="s", values=[1.0], step_length_steps=1.0)],
            routes=[mod.Route(id="r", source_id="s", destination="generation.enabled")],
        )
    )
    resolved, applied, skipped = engine.apply(options(), engine.sample(0.0, 0, 0))
    assert resolved.generation == "off"
    assert applied == []
    assert skipped[0]["reason"] == "generation is not permitted by this plan"


def test_preview_and_loop_agree_about_generation(modulation_client):
    client = modulation_client
    body = {
        "modulation": {
            "enabled": True,
            "sources": [
                {"id": "s", "type": "sequencer", "values": [1.0], "step_length_steps": 1.0}
            ],
            "routes": [{"id": "r", "source_id": "s", "destination": "generation.enabled"}],
        },
        "plan_limits": {"allow_generation": False, "limits": {}},
        "base_options": options().model_dump(mode="json"),
    }
    value = client.post("/api/owner/modulation/preview", json=body).json()
    assert value["applied"] == []
    assert value["skipped"][0]["destination"] == "generation.enabled"
    assert value["options"]["generation"] == "off"


# --- H · the waiting note ----------------------------------------------------


def test_waiting_note_without_a_trigger_route_does_not_raise():
    engine = mod.Engine(seconds_route())
    assert ProgramService._waiting_note(engine, engine.sample(0.0, 0, 0)) == "Waiting for gate"


def test_waiting_note_names_the_edge_instead_of_claiming_a_comparison():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="s", values=[0.0], step_length_steps=1.0)],
            routes=[mod.Route(id="r", source_id="s", destination="program.trigger", edge="rising")],
        )
    )
    note = ProgramService._waiting_note(engine, engine.sample(0.0, 0, 0))
    assert note == "Waiting for rising edge · s 0.00 · gate 0.50"


# --- I · edges and holds -----------------------------------------------------


def gate_engine(**route):
    return mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[
                mod.SequencerSource(id="s", values=[0.0, 1.0, 1.0, 1.0, 0.0], step_length_steps=1.0)
            ],
            routes=[mod.Route(id="r", source_id="s", destination="program.trigger", **route)],
        )
    )


def test_rising_edge_still_opens_for_exactly_one_sample():
    engine = gate_engine(edge="rising")
    opened = [engine.gates(engine.sample(0.0, 0, i))["trigger"] for i in range(5)]
    assert opened == [False, True, False, False, False]


def test_edge_with_a_hold_opens_once_the_level_persists():
    engine = gate_engine(edge="rising", hold_samples=2)
    opened = [engine.gates(engine.sample(0.0, 0, i))["trigger"] for i in range(5)]
    # The edge arms at step 1 and the level holds at step 2; it used to never open.
    assert opened == [False, False, True, False, False]


def test_level_hold_is_unchanged():
    engine = gate_engine(hold_samples=2)
    opened = [engine.gates(engine.sample(0.0, 0, i))["trigger"] for i in range(5)]
    assert opened == [False, False, True, True, False]


# --- J · program gates apply to explorations too -----------------------------


def test_discovery_plans_accept_program_gates():
    plan = Plan(
        discovery=DiscoveryOptions(),
        kind="loop",
        cycles=2,
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="s", values=[0.0, 1.0], step_length_steps=1.0)],
            routes=[mod.Route(id="r", source_id="s", destination="program.trigger")],
        ),
    )
    assert plan.modulation is not None


def test_discovery_plans_still_refuse_step_destinations():
    with pytest.raises(ValidationError, match="Only discovery and program destinations"):
        Plan(
            discovery=DiscoveryOptions(),
            modulation=mod.Modulation(
                enabled=True,
                sources=[mod.LFOSource(id="l")],
                routes=[mod.Route(id="r", source_id="l", destination="listening.seconds")],
            ),
        )


def test_a_gated_exploration_stops_before_admitting_anything(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = Plan(
        discovery=DiscoveryOptions(),
        kind="loop",
        cycles=1,
        limits={"time_seconds": 10, "stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            clock=mod.Clock(heartbeat_seconds=0.25),
            sources=[mod.SequencerSource(id="s", values=[0.0], step_length_steps=1.0)],
            routes=[
                mod.Route(id="hold", source_id="s", destination="program.trigger"),
                mod.Route(
                    id="halt", source_id="s", destination="program.stop", amount=-1.0, offset=1.0
                ),
            ],
        ),
    )
    p.start(Submit(request_id="gated-discovery", plan=plan))
    p.thread.join(10)
    result = p.get("gated-discovery")
    assert result["stopping_reason"] == "Modulation stop condition · halt"
    assert not heard  # the closed gate held the exploration back


# --- K · the feedback dictionary carries real evidence ------------------------


def test_record_evidence_counts_listenings_and_absences():
    value = record_evidence(
        {
            "created_at": "2026-09-10T00:00:00+00:00",
            "auditum": {
                "listenings": [{"id": 1}, {"id": 2}],
                "honest_absences": [{"note": "no speech detected"}],
            },
        }
    )
    assert value == dict(
        listening_count=2, absence_count=1, record_created_at="2026-09-10T00:00:00+00:00"
    )


def test_last_run_evidence_reaches_the_modulator():
    evidence = ProgramService._last_run_evidence(
        {
            "created_at": "2026-09-10T00:00:00+00:00",
            "updated_at": "2026-09-10T00:00:42+00:00",
            "steps": [{"latency_ms": 1500}],
            "results": {
                "listening_count": 3,
                "absence_count": 2,
                "record_created_at": "2026-09-10T00:00:00+00:00",
            },
        }
    )
    assert evidence["last_duration_seconds"] == pytest.approx(42.0)
    assert evidence["last_listening_count"] == 3
    assert evidence["last_absences"] == 2
    assert evidence["last_record_age_seconds"] > 0
    inputs = mod.feedback(extra=evidence)
    assert inputs["last.duration_seconds"] == pytest.approx(42.0)
    assert inputs["last.absences"] == 2.0


def test_a_modulated_loop_reads_its_own_listening_count(service):  # noqa: F811
    control, _, _, record = service
    record["auditum"]["listenings"] = [{"id": 1}, {"id": 2}]
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=2,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[
                mod.AgentSource(
                    id="agent-1",
                    kind="function",
                    expression="clamp(last.listening_count / 4, 0, 1)",
                )
            ],
            routes=[mod.Route(id="r", source_id="agent-1", destination="listening.seconds")],
        ),
    )
    p.start(Submit(request_id="evidence", plan=plan))
    p.thread.join(5)
    result = p.get("evidence")
    assert result["status"] == "complete", result
    events = [e for e in result["events"] if e["type"] == "modulation"]
    # The first boundary has no previous run; the second reads the retained Auditum.
    assert events[0]["samples"][0]["value"] == pytest.approx(0.0)
    assert events[1]["samples"][0]["value"] == pytest.approx(0.5)


# --- L · options the owners cannot honour -------------------------------------


def test_start_refuses_a_route_naming_an_unavailable_model(service):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=1,
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="s", values=[0.0, 1.0], step_length_steps=1.0)],
            routes=[
                mod.Route(
                    id="r1",
                    source_id="s",
                    destination="listening.model_id",
                    options=["instruct", "thinking"],
                )
            ],
        ),
    )
    with pytest.raises(HTTPException) as refusal:
        p.start(Submit(request_id="unavailable", plan=plan))
    assert "thinking" in refusal.value.detail


def test_start_refuses_a_signal_route_naming_an_unknown_radio(service):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    radio = RunOptions(
        source=dict(kind="radio", ref="fip", label="FIP", route_preset="basic", model_id="instruct")
    )
    plan = Plan(
        steps=[radio],
        kind="loop",
        cycles=1,
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="s", values=[0.0, 1.0], step_length_steps=1.0)],
            routes=[
                mod.Route(
                    id="r1", source_id="s", destination="source.ref", options=["fip", "not-a-radio"]
                )
            ],
        ),
    )
    with pytest.raises(HTTPException) as refusal:
        p.start(Submit(request_id="unknown-radio", plan=plan))
    assert "not-a-radio" in refusal.value.detail


def test_a_disabled_rack_is_not_held_to_the_owner_catalogs(service):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=1,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=False,
            sources=[mod.SequencerSource(id="s", values=[0.0, 1.0], step_length_steps=1.0)],
            routes=[
                mod.Route(
                    id="r1",
                    source_id="s",
                    destination="listening.model_id",
                    options=["instruct", "thinking"],
                )
            ],
        ),
    )
    # A draft that will not run is not refused for naming an unavailable model.
    p.start(Submit(request_id="draft", plan=plan))
    p.thread.join(5)
    assert p.get("draft")["status"] == "complete"


def test_a_refused_preflight_falls_back_to_the_step_as_written(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    real = control.preflight
    refused = {"count": 0}

    def preflight(run_options):
        # The owners accept the plan's own signal but not the modulated one.
        if run_options.source.ref == "c" * 64:
            refused["count"] += 1
            raise HTTPException(400, "Choose a library sound")
        return real(run_options)

    control.preflight = preflight
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=1,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="s", values=[1.0], step_length_steps=1.0)],
            routes=[
                mod.Route(
                    id="r1", source_id="s", destination="source.ref", options=["b" * 64, "c" * 64]
                )
            ],
        ),
    )
    p.start(Submit(request_id="fallback", plan=plan))
    p.thread.join(5)
    result = p.get("fallback")
    assert result["status"] == "complete", result
    assert refused["count"] == 1
    assert [s.ref for s in heard] == ["a" * 64]  # the step as written
    event = next(e for e in result["events"] if e["type"] == "modulation")
    assert event["applied"] == []
    assert "refused by the owner preflight" in event["skipped"][0]["reason"]
    assert event["skipped"][0]["destination"] == "source.ref"


# --- M · seeded trajectories are not shared -----------------------------------


def test_two_engines_do_not_share_a_trajectory():
    spec = mod.RandomSource(id="rnd", distribution="walk", seed=7)
    plan = mod.Modulation(enabled=True, sources=[spec], routes=[])
    first, second = mod.Engine(plan), mod.Engine(plan)
    errors = []

    def drive(engine, out):
        try:
            for step in range(200):
                out.append(engine.sample(0.0, 0, step)[0]["value"])
        except Exception as exc:  # pragma: no cover - a race would surface here
            errors.append(exc)

    a, b = [], []
    threads = [
        threading.Thread(target=drive, args=(first, a)),
        threading.Thread(target=drive, args=(second, b)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not errors
    assert a == b  # the same plan and seed replay identically, concurrently
    assert len(set(a)) > 1


def test_run_options_still_validate_after_the_repairs():
    assert RunOptions.model_validate(options().model_dump()).source.seconds == 10.0


# ---------------------------------------------------------------------------
# The model-backed modulator was retired (2026-09-11)


def test_the_agent_kind_is_deterministic_only():
    assert mod.AgentSource(id="a", expression="0.5").kind == "function"
    for field in ("brief", "provider_id", "model_id"):
        assert field not in mod.AgentSource.model_fields


def test_a_stored_llm_source_is_refused_with_a_sentence():
    with pytest.raises(ValidationError, match="llm modulator was retired"):
        mod.Modulation(
            enabled=True,
            sources=[{"id": "llm-1", "type": "agent", "kind": "llm", "brief": "widen"}],
            routes=[],
        )


def test_the_engine_has_no_decision_path():
    assert not hasattr(mod.Engine(mod.Modulation()), "decider")
    assert not hasattr(ProgramService, "modulation_primitive")


def test_an_expression_that_cannot_be_evaluated_holds_the_fallback():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.AgentSource(id="a", expression="log(t)", fallback=0.25)],
            routes=[],
        )
    )
    sample = engine.sample(0.0, 0, 0, inputs=mod.feedback())[0]
    assert sample["value"] == pytest.approx(0.25)
    assert sample["stale"] is True and "refused" in sample["basis"]


# ---------------------------------------------------------------------------
# Phase 4 · the section reports what it actually knows


def test_catalog_names_owners_it_could_not_read(service, monkeypatch):  # noqa: F811
    control, _, _, _ = service
    real = control.call

    def call(owner, path, payload=None, **kwargs):
        if owner == "germ":
            raise HTTPException(503, "generation service unavailable")
        return real(owner, path, payload, **kwargs)

    monkeypatch.setattr(control, "call", call)
    programs = ProgramService(control)
    app = FastAPI()
    app.include_router(
        build_router(
            {"oida": "http://127.0.0.1:5190", "germ": "http://127.0.0.1:5191"},
            lambda: control,
            lambda: programs,
        )
    )
    value = TestClient(app).get("/api/owner/modulation/catalog").json()
    # germ refused and cosmoaudition was never configured: an empty option list is
    # not the same as an owner offering nothing.
    assert value["unavailable"] == ["cosmoaudition", "germ"]
    assert value["choices"]["library"] == []


def test_catalog_reports_nothing_unavailable_when_every_owner_answers(modulation_client):
    value = modulation_client.get("/api/owner/modulation/catalog").json()
    # Only oida is configured for this client, so the other two are named.
    assert "oida" not in value["unavailable"]


# ---------------------------------------------------------------------------
# Phase 5 · the coordinator does less work per poll


def test_the_live_feed_summarises_plans_instead_of_shipping_them():
    plan = Plan(
        steps=[options(), options()],
        kind="loop",
        cycles=2,
        limits={"stop_when_stagnant": False},
        modulation=seconds_route(),
    ).model_dump()
    summary = plan_summary(plan)
    # Enough to draw a status line…
    assert summary["name"] == plan["name"]
    assert summary["kind"] == "loop"
    assert len(summary["steps"]) == 2
    assert summary["limits"]["max_operations"] == plan["limits"]["max_operations"]
    assert summary["modulation"] == {"enabled": True, "sources": 1, "routes": 1}
    # …and nothing a card never draws.
    assert summary["steps"][0] == {"source": {"label": "Rain"}}
    assert "question" not in json.dumps(summary)
    assert "values" not in json.dumps(summary)


def test_a_swarm_reads_every_agent_on_one_connection(service, monkeypatch):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    # A settled swarm written directly: this is about the read path, and a running
    # agent's own saves would race the count.
    agent_ids = []
    for index in range(3):
        program = dict(
            id=f"swarm-x-{index + 1}",
            status="complete",
            plan=Plan(steps=[options()], kind="loop", cycles=1).model_dump(),
            run_ids=[],
            cycle=1,
            step=1,
            budget=None,
            stopping_reason=None,
            events=[],
        )
        p.save(program)
        agent_ids.append(program["id"])
    with p.db() as db:
        db.execute(
            "INSERT INTO swarms VALUES (?,?)",
            (
                "swarm-x",
                json.dumps(
                    dict(
                        id="swarm-x",
                        name="S",
                        created_at="2026-09-11T00:00:00+00:00",
                        request={},
                        agent_ids=agent_ids,
                    )
                ),
            ),
        )

    opened = []
    original = ProgramService.read_db

    @contextmanager
    def counting(self):
        opened.append(1)
        with original(self) as db:
            yield db

    monkeypatch.setattr(ProgramService, "read_db", counting)
    value = p.swarms(limit=10)
    assert [a["id"] for a in value[0]["agents"]] == agent_ids
    # One connection for the swarm row and all three agents, not one per agent.
    assert len(opened) == 1


def test_owner_reads_do_not_hold_the_service_lock(service):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    held = []
    real = control.preflight

    def preflight(run_options):
        # Another thread — the monitoring feed, say — must be able to take the
        # service lock while the owners are being read. The probe runs off-thread
        # because the service lock is re-entrant for whoever already holds it.
        probe = []

        def take():
            acquired = p.lock.acquire(blocking=False)
            probe.append(acquired)
            if acquired:
                p.lock.release()

        worker = threading.Thread(target=take)
        worker.start()
        worker.join(5)
        held.extend(probe)
        return real(run_options)

    control.preflight = preflight
    p.start(
        Submit(
            request_id="unlocked",
            plan=Plan(steps=[options()], kind="loop", cycles=1, limits={"max_operations": 1}),
        )
    )
    p.thread.join(5)
    assert held and all(held)


def test_modulation_presets_can_be_deleted(modulation_client):
    saved = modulation_client.post(
        "/api/owner/modulation/presets",
        json={"id": "p1", "name": "Slow drift", "modulation": seconds_route().model_dump()},
    )
    assert saved.status_code == 200
    assert [row["id"] for row in modulation_client.get("/api/owner/modulation/presets").json()] == [
        "p1"
    ]
    removed = modulation_client.post("/api/owner/modulation/presets/p1/delete")
    assert removed.status_code == 200 and removed.json()["deleted"] is True
    assert modulation_client.get("/api/owner/modulation/presets").json() == []
    assert modulation_client.post("/api/owner/modulation/presets/p1/delete").status_code == 404
    assert modulation_client.post("/api/owner/modulation/presets/../etc/delete").status_code in {
        400,
        404,
    }


def test_the_preview_says_which_steps_clock_it_used(modulation_client):
    body = {
        "modulation": seconds_route().model_dump(),
        "horizon_seconds": 60,
        "resolution": 4,
    }
    plain = modulation_client.post("/api/owner/modulation/preview", json=body).json()
    assert plain["steps_basis"] == "one step per sample"
    assert [point["steps"] for point in plain["sources"][0]["points"]] == [0, 1, 2, 3]

    windowed = modulation_client.post(
        "/api/owner/modulation/preview",
        json={**body, "base_options": options().model_dump(mode="json")},
    ).json()
    # A ten-second listening window means six steps across a minute, not four.
    assert "estimated from the listening window" in windowed["steps_basis"]
    assert windowed["sources"][0]["points"][-1]["steps"] == pytest.approx(6.0)
