"""A modulated loop admits steps whose options the modulation resolved."""

import time

import pytest
from conftest import options, serves_by_memory
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from khipu import modulation as mod
from khipu.discovery import DiscoveryOptions
from khipu.modulation_router import build_router
from khipu.programs import CosmicReader, Plan, ProgramService, Submit


def loop_plan(**changes):
    return Plan(
        steps=[options()],
        kind="loop",
        cycles=3,
        limits={"stop_when_stagnant": False},
        **changes,
    )


def sequencer_plan(cycles=3, **plan_changes):
    return Plan(
        steps=[options()],
        kind="loop",
        cycles=cycles,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.SequencerSource(id="seq-1", values=[0.0, 1.0], step_length_steps=1.0)],
            routes=[
                mod.Route(
                    id="r1",
                    source_id="seq-1",
                    destination="source.ref",
                    options=["b" * 64, "c" * 64],
                )
            ],
        ),
        **plan_changes,
    )


def test_modulated_loop_alternates_options_and_records_receipts(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    p.start(Submit(request_id="modulated", plan=sequencer_plan()))
    p.thread.join(5)
    result = p.get("modulated")
    assert result["status"] == "complete", result
    assert [s.ref for s in heard] == ["b" * 64, "c" * 64, "b" * 64]
    events = result["events"]
    modulation_events = [e for e in events if e["type"] == "modulation"]
    assert len(modulation_events) == 3
    for index, (event, expected) in enumerate(zip(modulation_events, heard, strict=True)):
        assert event["cycle"] == index + 1 and event["step"] == 1
        assert event["samples"][0]["source_id"] == "seq-1"
        assert event["samples"][0]["cycle"] == index
        assert event["samples"][0]["stale"] is False
        assert event["applied"] == [
            {
                "destination": "source.ref",
                "from": "a" * 64,
                "to": expected.ref,
                "routes": ["r1"],
            }
        ]
        assert event["skipped"] == [] and event["gates"] == {}
        # The event precedes its run in the log, and the child run used the resolved options.
        position = events.index(event)
        assert events[position + 1]["type"] == "run"
        run = control.get(events[position + 1]["run_id"])
        assert run["options"]["source"]["ref"] == expected.ref
        assert run["options"]["source"]["label"] == expected.label


def test_modulation_event_precedes_an_interrupted_step(service):  # noqa: F811
    control, _, heard, _ = service

    def failing(source, *, operation_id):
        raise HTTPException(503, "Listening service unavailable")

    control.listen = failing
    p = ProgramService(control)
    p.start(Submit(request_id="interrupted", plan=sequencer_plan(cycles=1)))
    p.thread.join(5)
    result = p.get("interrupted")
    assert result["status"] == "needs_review"
    modulation_events = [e for e in result["events"] if e["type"] == "modulation"]
    # The failed step still shows which options were about to run.
    assert len(modulation_events) == 1
    assert modulation_events[0]["applied"][0]["to"] == "b" * 64
    assert not heard


def test_modulated_run_resolves_options_per_step(service):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    plan = Plan(
        steps=[options(generation="listening", generation_model="medium")],
        kind="loop",
        cycles=2,
        allow_generation=True,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95)],
            routes=[mod.Route(id="r1", source_id="lfo-1", destination="generation.duration")],
        ),
    )
    p.start(Submit(request_id="duration", plan=plan))
    p.thread.join(5)
    result = p.get("duration")
    assert result["status"] == "complete", result
    events = [e for e in result["events"] if e["type"] == "modulation"]
    assert all(event["samples"][0]["value"] == pytest.approx(1.0) for event in events)
    for event in events:
        assert event["applied"] == [
            {
                "destination": "generation.duration",
                "from": 10.0,
                "to": pytest.approx(380.0),
                "routes": ["r1"],
            }
        ]
        run = control.get(
            next(
                e["run_id"]
                for e in result["events"]
                if e["type"] == "run" and e["cycle"] == event["cycle"]
            )
        )
        assert run["options"]["duration"] == pytest.approx(380.0)


def test_plan_refuses_generation_routes_without_permission():
    with pytest.raises(ValidationError, match="generation permission"):
        Plan(
            steps=[options()],
            modulation=mod.Modulation(
                enabled=True,
                sources=[mod.LFOSource(id="l")],
                routes=[mod.Route(id="r", source_id="l", destination="generation.enabled")],
            ),
        )


def test_plan_refuses_routes_on_discovery_plans():
    from khipu.discovery import DiscoveryOptions

    with pytest.raises(ValidationError, match="Discovery"):
        Plan(
            discovery=DiscoveryOptions(),
            modulation=mod.Modulation(
                enabled=True,
                sources=[mod.LFOSource(id="l")],
                routes=[mod.Route(id="r", source_id="l", destination="listening.seconds")],
            ),
        )


def test_attention_switch_redirects_a_live_chain(service):  # noqa: F811
    control, calls, heard, _ = service
    redirects = []
    control.situated.intervene = lambda chain_id, action, attention: redirects.append(
        (chain_id, action, attention)
    )
    control.situated.live = {"chain_first": {"chain": {"parent_id": "chain-redirect-0-0"}}}
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=2,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95)],
            routes=[mod.Route(id="r1", source_id="lfo-1", destination="attention.seek_contrast")],
        ),
    )
    p.start(Submit(request_id="redirect", plan=plan))
    p.thread.join(5)
    assert p.get("redirect")["status"] == "complete"
    assert len(redirects) >= 1
    chain_id, action, attention = redirects[0]
    assert chain_id == "chain_first" and action == "redirect"
    assert attention == {
        "follow_patterns": False,
        "seek_contrast": True,
        "trace_recurrence": False,
        "widen_field": False,
    }


def test_disabled_modulation_changes_nothing(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = sequencer_plan()
    plan = plan.model_copy(
        update={"modulation": plan.modulation.model_copy(update={"enabled": False})}
    )
    p.start(Submit(request_id="unmodulated", plan=plan))
    p.thread.join(5)
    result = p.get("unmodulated")
    assert result["status"] == "complete"
    assert [s.ref for s in heard] == ["a" * 64] * 3
    assert not [e for e in result["events"] if e["type"] == "modulation"]


# ---------------------------------------------------------------------------
# Router


@pytest.fixture
def router_client(service):  # noqa: F811
    control, calls, _, _ = service
    p = ProgramService(control)
    app = FastAPI()
    app.include_router(
        build_router(
            {
                "oida": "http://127.0.0.1:5190",
                "germ": "http://127.0.0.1:5191",
                "cosmoaudition": "http://127.0.0.1:5192",
            },
            lambda: control,
            lambda: p,
        )
    )
    return TestClient(app), control, calls, p


def test_catalog_contract_shapes_and_choices(router_client):
    client, control, _, _ = router_client
    value = client.get("/api/owner/modulation/catalog").json()
    assert value["contract"] == "listeningstackweb/modulation-catalog/v1"
    by_id = {entry["id"]: entry for entry in value["destinations"]}
    assert by_id["listening.seconds"]["min"] == 1
    assert by_id["listening.route_preset"]["options"] == ["basic"]
    assert by_id["listening.model_id"]["options"] == ["instruct"]
    assert by_id["generation.duration"]["requires"] == "generation"
    from khipu.source_inputs import ANALYSABLE, RADIOS

    # The router is offered only the stations whose terms do not refuse analysis.
    assert [r["id"] for r in value["choices"]["radios"]] == [r["id"] for r in ANALYSABLE]
    assert len(ANALYSABLE) < len(RADIOS)
    assert value["choices"]["cosmic_signals"] == []
    assert value["choices"]["library"] == [{"key": "b" * 64, "title": "b" * 64}]
    assert value["parameters"]["lfo"]["period_seconds"] == [0.25, 86400.0]
    assert value["parameters"]["agent"]["every_n_steps"] == [1.0, 8.0]


def test_catalog_library_titles_pass_through(router_client, monkeypatch):
    client, control, calls, _ = router_client
    real_call = control.call

    @serves_by_memory
    def call(owner, path, **kwargs):
        calls.append((owner, path))
        if owner == "germ" and path == "/workspace/library":
            return {"items": [{"key": "d" * 64, "title": "Harbour night", "sound_id": "x"}]}
        if owner == "cosmoaudition" and path == "/api/signals":
            return {
                "signals": [
                    {
                        "id": "sig-1",
                        "sourceId": "noaa_swpc_solar_wind_speed",
                        "label": "Solar wind",
                        "unit": "km/s",
                    }
                ]
            }
        return real_call(owner, path, **kwargs)

    monkeypatch.setattr(control, "call", call)
    value = client.get("/api/owner/modulation/catalog").json()
    assert value["choices"]["library"] == [{"key": "d" * 64, "title": "Harbour night"}]
    assert value["choices"]["cosmic_signals"] == [
        {"id": "noaa_swpc_solar_wind_speed", "label": "Solar wind", "unit": "km/s"}
    ]
    assert value["choices"]["cosmic_readings"] == [
        {
            "id": "sig-1",
            "label": "Solar wind",
            "unit": "km/s",
            "source": "noaa_swpc_solar_wind_speed",
        }
    ]


def test_preview_curves_and_resolved_options(router_client):
    client, control, _, _ = router_client
    payload = {
        "modulation": {
            "enabled": True,
            "sources": [{"id": "lfo-1", "type": "lfo", "waveform": "sine", "period_seconds": 60.0}],
            "routes": [{"id": "r1", "source_id": "lfo-1", "destination": "listening.seconds"}],
        },
        "plan_limits": {"allow_generation": False},
        "horizon_seconds": 60.0,
        "resolution": 5,
        "base_options": options().model_dump(),
    }
    before = len(control.events)
    value = client.post("/api/owner/modulation/preview", json=payload).json()
    assert value["contract"] == "listeningstackweb/modulation-preview/v1"
    assert len(value["sources"][0]["points"]) == 5
    assert [point["value"] for point in value["sources"][0]["points"]] == pytest.approx(
        [0.5, 1.0, 0.5, 0.0, 0.5], abs=1e-6
    )
    assert value["options"]["source"]["seconds"] == pytest.approx(30.5)
    assert value["applied"] == [
        {
            "destination": "listening.seconds",
            "from": 10.0,
            "to": pytest.approx(30.5),
            "routes": ["r1"],
        }
    ]
    assert value["skipped"] == []
    assert len(control.events) == before  # A preview admits nothing.


def test_preview_refuses_generation_routes_with_clamped_plan(router_client):
    client, control, _, _ = router_client
    payload = {
        "modulation": {
            "enabled": True,
            "sources": [
                mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95).model_dump()
            ],
            "routes": [
                mod.Route(id="r1", source_id="lfo-1", destination="generation.enabled").model_dump()
            ],
        },
        "plan_limits": {"allow_generation": False},
        "base_options": options().model_dump(),
    }
    value = client.post("/api/owner/modulation/preview", json=payload).json()
    assert value["options"]["generation"] == "off"
    assert value["skipped"] == [
        {
            "route_id": "r1",
            "destination": "generation.enabled",
            "reason": "generation is not permitted by this plan",
        }
    ]


def test_preview_rejects_oversized_or_invalid_bodies(router_client):
    client, control, calls, _ = router_client
    response = client.post(
        "/api/owner/modulation/preview",
        content=b"x" * (64 * 1024 + 1),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    response = client.post(
        "/api/owner/modulation/preview",
        json={"modulation": {"enabled": True, "sources": [{"id": "bad"}]}},
    )
    assert response.status_code == 422
    response = client.post(
        "/api/owner/modulation/preview",
        json={
            "modulation": {"enabled": True, "sources": [], "routes": []},
            "horizon_seconds": 7200.0,
        },
    )
    assert response.status_code == 422
    assert calls == []  # Nothing was admitted to an owner.


def test_preview_requires_same_origin(router_client):
    client, control, calls, _ = router_client
    response = client.post(
        "/api/owner/modulation/preview",
        json={"modulation": {"enabled": True, "sources": [], "routes": []}},
        headers={"Origin": "https://foreign.test"},
    )
    assert response.status_code == 403
    assert calls == []


def test_presets_round_trip_and_same_origin(router_client):
    client, control, _, p = router_client
    body = {
        "id": "lfo-loop",
        "name": "Slow brightness",
        "modulation": {
            "enabled": True,
            "sources": [{"id": "lfo-1", "type": "lfo", "period_seconds": 60.0}],
            "routes": [{"id": "r1", "source_id": "lfo-1", "destination": "listening.seconds"}],
        },
    }
    saved = client.post("/api/owner/modulation/presets", json=body).json()
    assert saved["name"] == "Slow brightness"
    listed = client.get("/api/owner/modulation/presets").json()
    assert [row["id"] for row in listed] == ["lfo-loop"]
    foreign = client.post(
        "/api/owner/modulation/presets", json=body, headers={"Origin": "https://foreign.test"}
    )
    assert foreign.status_code == 403
    invalid = client.post(
        "/api/owner/modulation/presets",
        json={"id": "lfo-loop", "name": "", "modulation": {"enabled": True}},
    )
    assert invalid.status_code == 422


def test_state_reports_engine_snapshots(router_client):
    client, control, calls, p = router_client
    assert client.get("/api/owner/modulation/state").json()["programs"] == {}
    engine = mod.Engine(mod.Modulation(enabled=True), program_id="stateful")
    p.engines["stateful"] = engine
    value = client.get("/api/owner/modulation/state").json()
    assert value["programs"]["stateful"]["program_id"] == "stateful"
    assert value["contract"] == "listeningstackweb/modulation-state/v1"
    p.engines.pop("stateful")


def test_monitoring_feed_carries_the_modulation_slice(service):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    assert p.modulation_state() == {}
    engine = mod.Engine(mod.Modulation(enabled=True), program_id="stateful")
    p.engines["stateful"] = engine
    try:
        assert set(p.modulation_state()) == {"stateful"}
    finally:
        p.engines.pop("stateful")


# ---------------------------------------------------------------------------
# Program gates (M2)


def loop_with_gate(destination, *, clock=None, source=None, **route_changes):
    source_spec = source or {"waveform": "saw"}
    return Plan(
        steps=[options()],
        kind="loop",
        cycles=3,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            clock=mod.Clock(**(clock or {})),
            sources=[mod.LFOSource(id="lfo-1", **source_spec)],
            routes=[
                mod.Route(id="r1", source_id="lfo-1", destination=destination, **route_changes)
            ],
        ),
    )


def test_stop_gate_ends_the_loop_with_its_reason(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = loop_with_gate("program.stop", source={"waveform": "square", "pulse_width": 0.05})
    p.start(Submit(request_id="stopped", plan=plan))
    p.thread.join(5)
    result = p.get("stopped")
    assert result["status"] == "complete", result
    assert result["stopping_reason"] == "Modulation stop condition · r1"
    assert result["run_ids"] == [] and not heard


def test_stop_gate_hold_requires_two_samples(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = loop_with_gate(
        "program.stop", source={"waveform": "square", "pulse_width": 0.05}, hold_samples=2
    )
    p.start(Submit(request_id="held", plan=plan))
    p.thread.join(5)
    result = p.get("held")
    assert result["status"] == "complete", result
    assert result["stopping_reason"] == "Modulation stop condition · r1"
    assert len(heard) == 1  # one admitted step before the hold completed
    events = [e for e in result["events"] if e["type"] == "modulation"]
    assert len(events) == 1 and events[0]["gates"] == {"program.stop": False}


def test_gate_wait_honours_pause_and_stop(service):  # noqa: F811
    control, calls, heard, _ = service
    p = ProgramService(control)
    plan = loop_with_gate("program.trigger", clock={"heartbeat_seconds": 0.25})
    p.start(Submit(request_id="waiting", plan=plan))
    identifier = "waiting"
    deadline = time.time() + 5
    waiting = None
    while time.time() < deadline:
        waiting = p.get(identifier).get("waiting_for")
        if waiting:
            break
        time.sleep(0.05)
    assert waiting and waiting.startswith("Waiting for gate · lfo-1 0.00")
    p.intervention(identifier, "pause")
    deadline = time.time() + 5
    while time.time() < deadline:
        if p.get(identifier)["status"] == "paused":
            break
        time.sleep(0.05)
    assert p.get(identifier)["status"] == "paused"
    p.intervention(identifier, "resume")
    deadline = time.time() + 5
    while time.time() < deadline:
        if p.get(identifier)["status"] == "running":
            break
        time.sleep(0.05)
    p.intervention(identifier, "stop")
    p.thread.join(5)
    result = p.get(identifier)
    assert result["status"] == "stopped", result
    assert "Operator stopped" in result["stopping_reason"]
    assert not heard and not [e for e in result["events"] if e["type"] == "modulation"]


def test_gate_wait_consumes_the_time_window(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = loop_with_gate("program.trigger", clock={"heartbeat_seconds": 0.25})
    plan = plan.model_copy(update={"limits": plan.limits.model_copy(update={"time_seconds": 10})})
    p.start(Submit(request_id="window", plan=plan))
    p.thread.join(15)
    result = p.get("window")
    assert result["status"] == "stopped", result
    assert "Time window" in result["stopping_reason"]
    assert not heard
    assert not [e for e in result["events"] if e["type"] == "modulation"]


def test_trigger_admits_after_the_gate_opens(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=1,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            clock=mod.Clock(heartbeat_seconds=0.25),
            sources=[
                mod.SequencerSource(
                    id="seq-1",
                    values=[0.0, 1.0],
                    step_length_steps=None,
                    step_length_seconds=0.5,
                )
            ],
            routes=[mod.Route(id="r1", source_id="seq-1", destination="program.trigger")],
        ),
    )
    p.start(Submit(request_id="opens", plan=plan))
    p.thread.join(5)
    result = p.get("opens")
    assert result["status"] == "complete", result
    assert len(heard) == 1
    event = next(e for e in result["events"] if e["type"] == "modulation")
    assert event["gates"] == {"program.trigger": True}
    assert event["t"] >= 0.45  # waited at the closed gate before admitting
    assert "waiting_for" not in result


def test_interval_delays_the_admission(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=1,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95)],
            routes=[
                mod.Route(
                    id="r1",
                    source_id="lfo-1",
                    destination="program.interval_seconds",
                    mode="add",
                    amount=0.0003,
                )
            ],
        ),
    )
    p.start(Submit(request_id="interval", plan=plan))
    p.thread.join(5)
    result = p.get("interval")
    assert result["status"] == "complete", result
    assert len(heard) == 1
    event = next(e for e in result["events"] if e["type"] == "modulation")
    assert event["gates"] == {"program.interval_seconds": 1.0}
    assert event["t"] >= 1.0


def test_skip_gate_records_without_an_owner_call(service):  # noqa: F811
    control, calls, heard, _ = service
    p = ProgramService(control)
    plan = loop_with_gate("program.skip_step", source={"waveform": "square", "pulse_width": 0.05})
    p.start(Submit(request_id="skipped", plan=plan))
    after_start = len(calls)  # the submit preflight reads are not admissions
    p.thread.join(5)
    result = p.get("skipped")
    assert result["status"] == "complete", result
    assert not heard
    events = [e for e in result["events"] if e["type"] == "modulation"]
    assert len(events) == 3
    assert all(e["gates"] == {"program.skip_step": True} for e in events)
    assert all(e["applied"] == [] and e["skipped"] == [] for e in events)
    assert len(calls) == after_start  # nothing was admitted to an owner


def test_cosmic_reader_caches_reads_for_ten_seconds():
    moment = {"t": 0.0}
    reads = []

    def call(owner, path):
        if path.startswith("/api/snapshot"):
            reads.append(path)
        return {"signals": [{"sourceId": "noaa_swpc_solar_wind_speed", "normalized": 0.4}]}

    reader = CosmicReader(call, clock=lambda: moment["t"])
    assert reader("noaa_swpc_solar_wind_speed", "live")["normalized"] == 0.4
    moment["t"] = 5.0
    assert reader("noaa_swpc_solar_wind_speed", "live")["normalized"] == 0.4
    assert len(reads) == 1  # cached
    moment["t"] = 10.5
    reader("noaa_swpc_solar_wind_speed", "live")
    assert len(reads) == 2  # re-read after the interval


def test_cosmic_reader_holds_the_last_observation_on_failure():
    def failing(owner, path):
        raise OSError("down")

    reader = CosmicReader(failing)
    assert reader("signal", "live") is None
    good = CosmicReader(
        lambda owner, path: {"signals": [{"sourceId": "signal", "normalized": 0.8}]}
    )
    assert good("signal", "live")["normalized"] == 0.8
    assert good("signal", "live")["normalized"] == 0.8


def test_cosmic_gate_waits_then_stops_on_operator_request(service, monkeypatch):  # noqa: F811
    control, _, heard, _ = service
    real_call = control.call

    def call(owner, path, **kwargs):
        if owner == "cosmoaudition":
            return {"signals": [{"sourceId": "noaa_swpc_solar_wind_speed", "normalized": 0.2}]}
        return real_call(owner, path, **kwargs)

    monkeypatch.setattr(control, "call", call)
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=2,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            clock=mod.Clock(heartbeat_seconds=0.25),
            sources=[
                mod.CosmicSource(
                    id="cosmo-1", signal_id="noaa_swpc_solar_wind_speed", max_age_seconds=3600.0
                )
            ],
            routes=[
                mod.Route(id="r1", source_id="cosmo-1", destination="program.trigger", gate=0.6)
            ],
        ),
    )
    p.start(Submit(request_id="cosmic", plan=plan))
    identifier = "cosmic"
    deadline = time.time() + 5
    waiting = None
    while time.time() < deadline:
        waiting = p.get(identifier).get("waiting_for")
        if waiting:
            break
        time.sleep(0.05)
    assert waiting and "cosmo-1" in waiting and "0.20" in waiting
    p.intervention(identifier, "stop")
    p.thread.join(5)
    result = p.get(identifier)
    assert result["status"] == "stopped", result
    assert not heard


def test_plan_split_of_discovery_and_step_destinations():
    from khipu.discovery import DiscoveryOptions

    with pytest.raises(ValidationError, match="Discovery destinations apply"):
        Plan(
            steps=[options()],
            modulation=mod.Modulation(
                enabled=True,
                sources=[mod.LFOSource(id="l")],
                routes=[mod.Route(id="r", source_id="l", destination="discovery.count")],
            ),
        )
    with pytest.raises(ValidationError, match="Only discovery and program destinations"):
        Plan(
            discovery=DiscoveryOptions(),
            modulation=mod.Modulation(
                enabled=True,
                sources=[mod.LFOSource(id="l")],
                routes=[mod.Route(id="r", source_id="l", destination="listening.seconds")],
            ),
        )
    assert Plan(
        discovery=DiscoveryOptions(),
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="l")],
            routes=[mod.Route(id="r", source_id="l", destination="discovery.count")],
        ),
    )


def test_apply_discovery_resolves_and_validates():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95)],
            routes=[
                mod.Route(id="r1", source_id="lfo-1", destination="discovery.count"),
                mod.Route(id="r2", source_id="lfo-1", destination="discovery.auto_listen"),
            ],
        )
    )
    samples = engine.sample(0.0, 0, 0)
    config, applied, skipped = engine.apply_discovery({"count": 5, "auto_listen": False}, samples)
    assert config["count"] == pytest.approx(20.0)
    assert config["auto_listen"] is True
    assert skipped == []
    destinations = {change["destination"] for change in applied}
    assert destinations == {"discovery.count", "discovery.auto_listen"}
    assert applied[0]["from"] == 5 and applied[0]["to"] == pytest.approx(20.0)


def test_discovery_modulation_applies_before_each_exploration(service, monkeypatch):  # noqa: F811
    import threading

    from khipu import programs as programs_module

    control, _, _, _ = service
    started = []
    fake_result = {"id": "disc-1", "status": "complete", "candidates": []}

    class FakeExploration:
        def __init__(self):
            self.thread = threading.Thread(target=lambda: None)

        def start(self, discovery_options, **kwargs):
            started.append(discovery_options)
            return {"id": "disc-1"}

        def get(self, identifier):
            return fake_result

    monkeypatch.setattr(programs_module, "DiscoveryService", lambda *a, **kw: FakeExploration())
    p = ProgramService(control)
    plan = Plan(
        discovery=DiscoveryOptions(),
        kind="loop",
        cycles=2,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95)],
            routes=[mod.Route(id="r1", source_id="lfo-1", destination="discovery.count")],
        ),
    )
    p.start(Submit(request_id="discovery-mod", plan=plan))
    p.thread.join(5)
    result = p.get("discovery-mod")
    assert result["status"] == "complete", result
    assert len(started) == 2
    assert started[0].count == 20
    events = [e for e in result["events"] if e["type"] == "modulation"]
    assert len(events) == 2
    assert events[0]["applied"] == [
        {
            "destination": "discovery.count",
            "from": 5,
            "to": pytest.approx(20.0),
            "routes": ["r1"],
        }
    ]


# ---------------------------------------------------------------------------
# Function-agent validation (M3)


def test_agent_validate_endpoint(router_client):
    client, control, _, _ = router_client
    ok = client.post(
        "/api/owner/modulation/agent/validate",
        json={"expression": 'clamp(budget.used / budget.max, 0, 1) + src("lfo-1")'},
    ).json()
    assert ok["ok"] is True
    assert ok["names"] == ["budget.max", "budget.used", "src:lfo-1"]
    bad = client.post(
        "/api/owner/modulation/agent/validate", json={"expression": "mystery + 1"}
    ).json()
    assert bad["ok"] is False and "Unknown name" in bad["error"] and bad["column"] == 0
    assert (
        client.post(
            "/api/owner/modulation/agent/validate",
            content=b"x" * 5000,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 413
    )
    assert (
        client.post("/api/owner/modulation/agent/validate", json={"expression": 5}).status_code
        == 400
    )
    assert (
        client.post(
            "/api/owner/modulation/agent/validate",
            json={"expression": "1"},
            headers={"Origin": "https://foreign.test"},
        ).status_code
        == 403
    )


# ---------------------------------------------------------------------------
# Swarm agents each carry their own engine and seeds (M3 exit)


def swarm_plans(seed):
    return Plan(
        steps=[options()],
        kind="loop",
        cycles=1,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[mod.RandomSource(id="rand-1", seed=seed)],
            routes=[mod.Route(id="r1", source_id="rand-1", destination="listening.seconds")],
        ),
    )


def start_and_settle(p, request_id, agents):
    from khipu.programs import SwarmSubmit

    swarm = p.start_swarm(SwarmSubmit(request_id=request_id, name="S", agents=agents))
    deadline = time.time() + 10
    while time.time() < deadline:
        statuses = [p.get(child)["status"] for child in swarm["agent_ids"]]
        if all(s in {"complete", "needs_review", "stopped", "failed"} for s in statuses):
            break
        time.sleep(0.05)
    return swarm


def test_swarm_agents_with_different_seeds_diverge(service):  # noqa: F811
    control, calls, heard, _ = service
    p = ProgramService(control)
    swarm = start_and_settle(p, "swarm-diverge", [swarm_plans(1), swarm_plans(2), swarm_plans(3)])
    resolved = []
    for child in swarm["agent_ids"]:
        program = p.get(child)
        assert program["status"] == "complete", program
        event = next(e for e in program["events"] if e["type"] == "modulation")
        resolved.append(event["applied"][0]["to"])
    assert len(set(resolved)) == 3  # three explicit seeds, three different windows


def test_swarm_agents_with_the_same_seeds_replay_identically(service):  # noqa: F811
    control, calls, heard, _ = service
    p = ProgramService(control)
    swarm = start_and_settle(p, "swarm-same", [swarm_plans(7), swarm_plans(7), swarm_plans(7)])
    resolved = []
    for child in swarm["agent_ids"]:
        program = p.get(child)
        assert program["status"] == "complete", program
        event = next(e for e in program["events"] if e["type"] == "modulation")
        resolved.append(event["applied"][0]["to"])
    assert len(set(resolved)) == 1  # explicit, not accidental


def test_parameter_change_appears_in_the_loop_receipt(service):  # noqa: F811
    control, calls, heard, _ = service
    p = ProgramService(control)
    plan = Plan(
        steps=[options()],
        kind="loop",
        cycles=2,
        limits={"stop_when_stagnant": False},
        modulation=mod.Modulation(
            enabled=True,
            sources=[
                mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95),
                mod.LFOSource(id="lfo-2", waveform="sine", period_seconds=60.0),
            ],
            routes=[
                mod.Route(id="r1", source_id="lfo-1", destination="modulation.lfo-2.period_seconds")
            ],
        ),
    )
    p.start(Submit(request_id="param-mod", plan=plan))
    p.thread.join(5)
    result = p.get("param-mod")
    assert result["status"] == "complete", result
    events = [e for e in result["events"] if e["type"] == "modulation"]
    assert len(events) == 2
    assert events[0]["applied"] == [
        {
            "destination": "modulation.lfo-2.period_seconds",
            "from": 60.0,
            "to": pytest.approx(86400.0, rel=1e-6),
            "routes": ["r1"],
        }
    ]
    # The override persisted: the second cycle's lfo-2 runs with the new period
    # and the unchanged override is not recorded again.
    assert "period 86400s" in events[1]["samples"][1]["basis"]
    assert events[1]["applied"] == []


def test_preview_carries_parameter_changes(router_client):
    client, control, calls, _ = router_client
    payload = {
        "modulation": {
            "enabled": True,
            "sources": [
                {"id": "lfo-1", "type": "lfo", "waveform": "square", "pulse_width": 0.95},
                {"id": "lfo-2", "type": "lfo", "waveform": "sine", "period_seconds": 60.0},
            ],
            "routes": [
                {
                    "id": "r1",
                    "source_id": "lfo-1",
                    "destination": "modulation.lfo-2.period_seconds",
                }
            ],
        },
        "plan_limits": {},
        "resolution": 4,
        "base_options": options().model_dump(),
    }
    value = client.post("/api/owner/modulation/preview", json=payload).json()
    destinations = [change["destination"] for change in value["applied"]]
    assert destinations == ["modulation.lfo-2.period_seconds"]


# ---------------------------------------------------------------------------
# The LLM modulator through the coordinator (M4)


def test_a_signal_is_read_from_its_provider_and_matched_by_its_own_id():
    """24 Sept: the snapshot refused signal ids, and a provider always answered with its first signal."""
    reads = []

    def call(owner, path):
        reads.append(path)
        if path == "/api/signals":
            return {
                "signals": [
                    {"id": "marine_wave_height", "sourceId": "open_meteo_marine"},
                    {"id": "marine_wave_period", "sourceId": "open_meteo_marine"},
                ]
            }
        return {
            "signals": [
                {"id": "marine_wave_height", "sourceId": "open_meteo_marine", "normalized": 0.2},
                {"id": "marine_wave_period", "sourceId": "open_meteo_marine", "normalized": 0.7},
            ]
        }

    reader = CosmicReader(call, clock=lambda: 0.0)
    assert reader("marine_wave_period", "live")["normalized"] == 0.7
    assert "sources=open_meteo_marine" in reads[-1]
    assert reader("open_meteo_marine", "fixture")["normalized"] == 0.2, (
        "a provider id reads as before"
    )
    assert reads.count("/api/signals") == 1, "the catalog is read once"
