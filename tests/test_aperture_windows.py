import json

import pytest
from conftest import options
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu import acoustics, listening
from khipu import modulation as mod
from khipu.acoustics import CONTRACT, Aperture
from khipu.control import RunOptions
from khipu.discovery import DiscoveryOptions, window_request
from khipu.listening import Selection
from khipu.operations import Limits
from khipu.programs import Plan, ProgramService, Submit, role_policy
from khipu.situated import source_identity
from khipu.windows import WindowMode, effective_seconds


def test_preview_is_only_a_capability_read_and_rejects_bad_inputs(monkeypatch):
    calls = []

    def owner(origin, path, **kwargs):
        calls.append((path, kwargs))
        return {"aperture_contracts": [CONTRACT], "analysis_profiles": ["pyramid-v1"]}

    monkeypatch.setattr(acoustics, "owner_request", owner)
    app = FastAPI()
    app.include_router(acoustics.build_router({"oida": "http://127.0.0.1:5191"}))
    client = TestClient(app)
    response = client.post("/api/owner/acoustics/preview", json={"mode": "beyond"})
    assert response.status_code == 200
    body = response.json()
    assert body["provisional"] and body["snapshot"]["captured_at"]
    assert body["admission"]["status"] == "supported"
    assert all(limit["status"] == "undetermined" for limit in body["limits"])
    assert calls == [("/sources/agent-native/capabilities", {})]
    for value in (
        {"mode": "ultrasonic"},
        {"mode": "centaur", "bands_hz": [[500, 20]]},
        {"mode": "centaur", "views": ["nsgt", "nsgt"]},
    ):
        assert client.post("/api/owner/acoustics/preview", json=value).status_code == 422
    assert client.post("/api/owner/acoustics/preview", content=b"x" * 8193).status_code == 413
    assert (
        client.post(
            "/api/owner/acoustics/preview",
            json={"mode": "centaur"},
            headers={"Origin": "https://foreign.example"},
        ).status_code
        == 403
    )
    assert len(calls) == 1


@pytest.mark.parametrize(
    "kind,ref",
    [("file", "/tone.wav"), ("library", "a" * 64), ("radio", "dublab"), ("microphone", "b" * 32)],
)
def test_owner_admission_forwarding_and_legacy_wire(monkeypatch, kind, ref):
    calls = []
    supported = True

    def owner(origin, path, **kwargs):
        body = json.loads(kwargs["data"]) if kwargs.get("data") else None
        calls.append((path, body))
        if path.endswith("/capabilities"):
            return {
                "aperture_contracts": [CONTRACT] if supported else [],
                "analysis_profiles": ["pyramid-v1"],
            }
        if path == "/listening/options":
            return {
                "route_presets": [dict(id="basic", enabled_by_default=True, moss_passes=[])],
                "controls": {"modes": []},
            }
        if path.endswith("/resolve"):
            return dict(sound_id="tone", path="/tone.wav", sha256="d" * 64)
        if path == "/sources/capture":
            return {"sources": [{"id": "dublab", "max_seconds": 12}]}
        if path.endswith("/status"):
            return dict(
                active=True,
                state="receiving",
                session_id="ring",
                device={"id": "0", "label": "Input"},
            )
        if path == "/live/capture":
            return dict(path="/tone.wav", segment={"duration_ms": 10000})
        return {"receipt": {"status": "complete"}}

    monkeypatch.setattr(listening, "owner_request", owner)
    router = listening.build_router(
        {"oida": "http://127.0.0.1:5191", "germ": "http://127.0.0.1:5192"}
    )
    selection = Selection(kind=kind, ref=ref, label="Tone", seconds=30.0)
    router.execute_selection(selection, operation_id="same")
    legacy = calls[-1]
    assert "aperture" not in legacy[1]
    if kind == "radio":
        assert legacy[1]["seconds"] == 12
    if kind == "microphone":
        assert next(body["seconds"] for path, body in calls if path == "/live/capture") == 20
    calls.clear()
    selected = selection.model_copy(update={"aperture": Aperture(mode="beyond")})
    router.execute_selection(selected, operation_id="same")
    actual = calls[-1]
    assert actual[0] == legacy[0]
    assert actual[1].pop("aperture")["mode"] == "beyond"
    assert actual == legacy
    supported = False
    calls.clear()
    with pytest.raises(HTTPException, match="409"):
        router.execute_selection(selected, operation_id="same")
    assert calls == [("/sources/agent-native/capabilities", None)]


def test_request_identity_and_saved_plans():
    base = options()
    requested = RunOptions(**{**base.model_dump(), "aperture": {"mode": "beyond"}})
    assert requested.source.aperture == requested.aperture
    assert source_identity(base.source) != source_identity(requested.source)
    restored = Plan.model_validate_json(Plan(steps=[requested]).model_dump_json())
    assert restored.steps[0].source.aperture.mode == "beyond"
    assert Plan.model_validate_json(Plan(steps=[base]).model_dump_json()).steps[0].aperture is None
    with pytest.raises(ValueError):
        RunOptions(
            source={**base.source.model_dump(), "aperture": {"mode": "centaur"}},
            aperture={"mode": "beyond"},
        )
    # Re-listening and generation review copy the selected source with a new reference.
    assert requested.source.model_copy(update={"ref": "b" * 64}).aperture == requested.aperture


def test_mode_modulation_has_a_receipt_without_changing_budget():
    plan = mod.Modulation(
        enabled=True,
        sources=[mod.RandomSource(id="r", seed=1)],
        routes=[
            mod.Route(id="mode", source_id="r", destination="acoustics.mode", options=["beyond"])
        ],
    )
    engine = mod.Engine(plan, steps_per_cycle=1)
    initial = options()
    result, applied, skipped = engine.apply(initial, engine.sample(0, 0, 0))
    assert not skipped
    assert result.aperture.mode == result.source.aperture.mode == "beyond"
    assert any(change["destination"] == "acoustics.mode" for change in applied)
    assert result.source.seconds == initial.source.seconds
    assert result.memory == initial.memory and result.generation == initial.generation
    discovery, applied, skipped = engine.apply_discovery(DiscoveryOptions(), engine.sample(0, 0, 0))
    assert discovery["aperture"]["mode"] == "beyond" and not skipped
    assert applied[0]["destination"] == "acoustics.mode"
    assert Plan(discovery=DiscoveryOptions(), modulation=plan).modulation == plan


def test_range_program_replay_and_receipts(service):
    control, _, heard, _ = service
    service = ProgramService(control)
    plan = Plan(
        steps=[options(aperture={"mode": "centaur"})],
        kind="loop",
        cycles=3,
        window=WindowMode(mode="range", minimum=11, maximum=18, seed=17),
        limits=Limits(stop_when_stagnant=False),
    )
    assert plan.modulation.routes[0].destination == "listening.seconds"
    trajectories = []
    for identity in ["range-a", "range-b"]:
        service.start(Submit(request_id=identity, plan=plan))
        service.thread.join(10)
        result = service.get(identity)
        assert result["status"] == "complete", result.get("error") or result.get("stopping_reason")
        receipts = [event for event in result["events"] if event["type"] == "window"]
        trajectories.append([event["effective_seconds"] for event in receipts])
        assert len(receipts) == 3
        assert all(11 <= event["effective_seconds"] <= 18 for event in receipts)
    assert trajectories[0] == trajectories[1]
    assert all(source.aperture.mode == "centaur" for source in heard)
    assert Plan.model_validate_json(plan.model_dump_json()).modulation == plan.modulation


def test_window_limits_precedence_and_discovery():
    explicit = mod.Modulation(
        enabled=True,
        sources=[mod.RandomSource(id="r")],
        routes=[mod.Route(id="r", source_id="r", destination="listening.seconds")],
    )
    for mode in ["range", "listener_decides"]:
        with pytest.raises(ValueError, match="mutually exclusive"):
            Plan(steps=[options()], window=WindowMode(mode=mode), modulation=explicit)
    assert effective_seconds(30, 20, 12, 5) == 5
    for invalid in [0, float("nan"), float("inf")]:
        with pytest.raises(ValueError):
            effective_seconds(30, invalid)
    assert role_policy(
        {
            "plan": {"window": {"mode": "listener_decides"}},
            "reasoning_settings": {"enabled": False, "rules": {}},
        }
    ) == {"enabled": False, "rules": {"adaptive_windows": True}}
    run = {
        "options": DiscoveryOptions(
            aperture={"mode": "beyond"},
            window=WindowMode(mode="range", minimum=12, maximum=18, seed=2),
        ).model_dump(),
        "completed": 0,
    }
    a = window_request(run)
    assert a == window_request(run) and 12 <= a["seconds"] <= 18
    run["completed"] = 1
    assert a != window_request(run)


@pytest.mark.parametrize("outer_policy", [False, True])
def test_discovery_loop_preserves_inner_ranges_and_receipts_outer_ranges(
    service, monkeypatch, outer_policy
):
    import threading

    from khipu import programs as programs_module

    control, _, _, _ = service
    started = []

    class Exploration:
        thread = threading.Thread(target=lambda: None)

        def start(self, options, **kwargs):
            started.append(options)
            return {"id": "discovery-window"}

        def get(self, identity):
            return {"id": identity, "status": "complete", "candidates": []}

    monkeypatch.setattr(programs_module, "DiscoveryService", lambda *a, **kw: Exploration())
    window = WindowMode(mode="range", minimum=11, maximum=18, seed=7)
    plan = Plan(
        discovery=DiscoveryOptions(window=None if outer_policy else window),
        window=window if outer_policy else None,
        kind="loop",
        cycles=2,
        limits=Limits(stop_when_stagnant=False),
    )
    programs = ProgramService(control)
    programs.start(Submit(request_id="discovery-window", plan=plan))
    programs.thread.join(5)
    result = programs.get("discovery-window")
    assert result["status"] == "complete", result
    assert len(started) == 2
    assert all(s.window.mode == ("fixed" if outer_policy else "range") for s in started)
    if outer_policy:
        assert all(11 <= s.seconds <= 18 for s in started)
        assert len([e for e in result["events"] if e["type"] == "modulation"]) == 2
    else:
        assert all(
            s.window_modulation.routes[0].destination == "discovery.seconds" for s in started
        )


def test_selected_file_preview_uses_owner_read_only_resolution(monkeypatch):
    calls = []

    def owner(origin, path, **kwargs):
        calls.append((path, kwargs))
        if path.endswith("capabilities"):
            return dict(
                aperture_contracts=[CONTRACT],
                analysis_profiles=["pyramid-v1"],
                aperture_preview_endpoint="/sources/agent-native/preview",
            )
        assert path == "/sources/agent-native/preview"
        request = json.loads(kwargs["data"])
        assert request["path"] == "/tone.wav" and request["seconds"] == 30
        return dict(
            limits=[
                dict(
                    kind="sampled_representation",
                    status="supported",
                    declared=dict(sample_rate_hz=48000),
                    reason="file bytes",
                )
            ]
        )

    monkeypatch.setattr(acoustics, "owner_request", owner)
    app = FastAPI()
    app.include_router(acoustics.build_router({"oida": "http://127.0.0.1:5191"}))
    response = TestClient(app).post(
        "/api/owner/acoustics/preview",
        json=dict(
            aperture=dict(mode="centaur"),
            source=dict(kind="file", ref="/tone.wav", label="Tone", seconds=30),
        ),
    )
    assert response.status_code == 200, response.text
    assert response.json()["limits"][0]["declared"]["sample_rate_hz"] == 48000
    assert len(calls) == 2


def test_historical_microphone_window_uses_retained_start(monkeypatch):
    requests = []

    def owner(origin, path, **kwargs):
        if path == "/listening/options":
            return dict(
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=[])],
                controls=dict(modes=[]),
            )
        if path.endswith("/status"):
            return dict(
                active=True,
                state="receiving",
                cursor_seconds=100.0,
                available_start_seconds=80.0,
                session_id="ring",
                device=dict(id="0", label="Input"),
            )
        if path == "/live/capture":
            body = json.loads(kwargs["data"])
            requests.append(body)
            return dict(path="/tone.wav", segment=dict(duration_ms=5000))
        return {}

    monkeypatch.setattr(listening, "owner_request", owner)
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    selected = Selection(
        kind="microphone", label="Input", ref="a" * 32, seconds=20.0, live_end_seconds=85.0
    )
    router.execute_selection(selected)
    assert requests[0]["seconds"] == 5
    with pytest.raises(HTTPException):
        router.execute_selection(selected.model_copy(update={"live_end_seconds": 79.0}))
    assert len(requests) == 1
