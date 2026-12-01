"""Swarm workers overlap while hardware admission and intervention stay bounded."""

# ruff: noqa: F811 -- Imported pytest fixture is injected by name.
import threading
import time

import pytest
from conftest import options
from fastapi import HTTPException
from pydantic import ValidationError

from khipu.control import Start
from khipu.discovery import DiscoveryOptions
from khipu.operations import Budget, BudgetEnded, Limits
from khipu.programs import Plan, ProgramService, Submit, SwarmSubmit
from khipu.resources import listening_slot, operation_context


def wait_until(predicate):
    deadline = time.monotonic() + 4
    while not predicate():
        assert time.monotonic() < deadline, "Timed out waiting for worker state"
        time.sleep(0.01)


def request(identifier="three", cycles=1, reasoning=False):
    agents = []
    for i in range(3):
        o = options(reasoning=reasoning)
        o.source.label = f"Perspective {i}"
        agents.append(
            Plan(
                name=o.source.label,
                steps=[o],
                kind="loop",
                cycles=cycles,
                limits=Limits(stop_when_stagnant=False),
            )
        )
    return SwarmSubmit(request_id=identifier, agents=agents)


def test_three_live_perspectives_stop_one_does_not_cancel_siblings(service):  # noqa: F811
    control, _, heard, _ = service
    entered = [threading.Event() for _ in range(3)]
    release = threading.Event()
    follow = control.situated.follow

    def reasoning(rid, source, **kw):
        entered[int(source.label[-1])].set()
        assert release.wait(4)
        return follow(rid, source, **kw)

    control.situated.follow = reasoning
    p = ProgramService(control)
    req = request(cycles=2, reasoning=True)
    swarm = p.start_swarm(req)
    try:
        assert all(event.wait(2) for event in entered), (
            "All three agents must reach reasoning concurrently"
        )
        assert len(p.live) == 3
        assert len(p.start_swarm(req)["agents"]) == 3  # Retry must not replay.
        with pytest.raises(HTTPException):
            p.start(Submit(request_id="fourth", plan=Plan(steps=[options()])))
        with pytest.raises(HTTPException):
            control.start(Start(request_id="manual", options=options()))
        p.intervention(swarm["agent_ids"][0], "stop")
    finally:
        release.set()
    wait_until(lambda: not p.live)
    rows = p.swarm(swarm["id"])["agents"]
    assert rows[0]["status"] == "stopped"
    assert all(row["status"] == "complete" for row in rows[1:]), rows
    assert [len(r["run_ids"]) for r in rows] == [1, 2, 2]
    assert len(heard) == 5
    assert len({rid for r in rows for rid in r["run_ids"]}) == 5
    assert control.reserved_by is None
    restarted = ProgramService(control)
    assert len(restarted.swarm(swarm["id"])["agents"]) == 3
    assert len(heard) == 5


def test_queued_stop_does_not_capture_or_open_a_device(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    with listening_slot():
        swarm = p.start_swarm(request())

        def queued():
            return all(
                p.get(i)["run_ids"] and control.get(p.get(i)["run_ids"][-1]).get("waiting_for")
                for i in swarm["agent_ids"]
            )

        wait_until(queued)
        p.intervention(swarm["agent_ids"][1], "stop")
        wait_until(lambda: swarm["agent_ids"][1] not in p.live)
        assert not heard
    wait_until(lambda: not p.live)
    assert [s.label for s in heard] == ["Perspective 0", "Perspective 2"] or [
        s.label for s in heard
    ] == ["Perspective 2", "Perspective 0"]


def test_queue_expiry_prevents_owner_call():
    meter = Budget(Limits(time_seconds=10))
    queued = threading.Event()
    ended = threading.Event()
    calls = []

    def worker():
        try:
            with (
                operation_context(meter.check, lambda state: queued.set() if state else None),
                listening_slot(),
            ):
                calls.append("owner")
        except BudgetEnded:
            ended.set()

    with listening_slot():
        thread = threading.Thread(target=worker)
        thread.start()
        assert queued.wait(2)
        meter.started -= 11
        assert ended.wait(2)
    thread.join(2)
    assert not calls


def test_swarm_preflight_is_atomic_and_rejects_four(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    with pytest.raises(ValidationError):
        SwarmSubmit(request_id="four", agents=request().agents + request().agents[:1])
    req = request()
    req.agents[-1].steps[0].source.route_preset = "missing"
    with pytest.raises(HTTPException):
        p.start_swarm(req)
    assert not heard and not p.live and not control.reserved_by and not p.swarms()


def test_discovery_lanes_share_parent_budget_and_keep_generation_off(service, monkeypatch):  # noqa: F811
    control, _, _, _ = service
    p = ProgramService(control)
    barrier = threading.Barrier(3)
    policies = []

    def work(exploration, run):
        policies.append(run["reasoning_settings"])
        exploration.admit(run, "search")
        barrier.wait(4)
        run.update(status="complete")
        exploration.save(run)

    monkeypatch.setattr("khipu.programs.DiscoveryService.work", work)
    plan = Plan(
        name="Discover",
        kind="loop",
        cycles=1,
        discovery=DiscoveryOptions(memory=False, web=False),
        limits=Limits(stop_when_stagnant=False),
    )
    swarm = p.start_swarm(SwarmSubmit(request_id="discover", agents=[plan, plan, plan]))
    wait_until(lambda: not p.live)
    rows = p.swarm(swarm["id"])["agents"]
    assert all(r["status"] == "complete" for r in rows), rows
    assert all(r["budget"]["operations_used"] == 1 for r in rows)
    assert all(r["discoveries"][0]["parent_id"] == r["id"] for r in rows)
    assert all(p["rules"]["generate"] is False for p in policies)
    assert len({r["discoveries"][0]["id"] for r in rows}) == 3


def test_paused_queued_agent_releases_hardware_for_siblings(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    with listening_slot():
        swarm = p.start_swarm(request("paused-queue"))
        wait_until(lambda: all(p.get(i)["run_ids"] for i in swarm["agent_ids"]))
        paused = swarm["agent_ids"][0]
        p.intervention(paused, "pause")
    wait_until(lambda: len(p.live) == 1)
    assert len(heard) == 2 and all(s.label != "Perspective 0" for s in heard)
    assert p.get(paused)["status"] == "paused"
    p.intervention(paused, "resume")
    wait_until(lambda: not p.live)
    assert len(heard) == 3


def test_standalone_discovery_cannot_escape_swarm_capacity(service, tmp_path, monkeypatch):  # noqa: F811
    from khipu.discovery import DiscoveryService

    control, _, _, _ = service
    discovery = DiscoveryService(tmp_path / "discovery", {}, control.listen, coordinator=control)
    entered = threading.Event()
    release = threading.Event()

    def seed(run):
        entered.set()
        release.wait(4)
        raise InterruptedError("test stopped")

    monkeypatch.setattr(discovery, "seed", seed)
    discovery.start(DiscoveryOptions(memory=False, web=False))
    assert entered.wait(2)
    try:
        with pytest.raises(HTTPException):
            ProgramService(control).start_swarm(request())
        with pytest.raises(HTTPException):
            control.start(Start(request_id="extra", options=options()))
    finally:
        release.set()
    discovery.thread.join(3)
    assert control.reserved_by is None
    control.reserved_by = "swarm-existing"
    with pytest.raises(HTTPException):
        discovery.start(DiscoveryOptions())


def test_swarm_router_is_private_same_origin_and_validates_capacity(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from khipu.server import create_app

    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    client = TestClient(create_app(owner_urls={"oida": "http://127.0.0.1:5191"}))
    assert (
        client.post(
            "/api/owner/programs/swarm",
            json={},
            headers={"origin": "https://elsewhere.test"},
        ).status_code
        == 403
    )
    req = request().model_dump()
    req["agents"].append(req["agents"][0])
    assert client.post("/api/owner/programs/swarm", json=req).status_code == 422
    assert (
        client.post("/api/owner/programs/swarm", content=b"x" * (4 * 1024 * 1024 + 1)).status_code
        == 413
    )
    assert (
        TestClient(create_app(public_only=True))
        .post("/api/owner/programs/swarm", json={})
        .status_code
        == 404
    )


def test_exact_operation_limit_allows_the_admitted_record_to_finish(service):
    control, _, heard, _ = service
    p = ProgramService(control)
    plan = Plan(steps=[options()], kind="loop", cycles=1, limits=Limits(max_operations=1))
    p.start(Submit(request_id="exact-budget", plan=plan))
    p.thread.join(3)
    result = p.get("exact-budget")
    assert result["status"] == "complete", result
    assert len(heard) == 1 and result["budget"]["operations_used"] == 1
    assert control.get(result["run_ids"][0])["results"]["record_sha256"]


# --- T8: per-agent decision snapshots stay isolated ---------------------------


def test_agent_steps_keep_their_own_decision_selections(service):  # noqa: F811
    """One agent routes through the decision service; its siblings do not.

    Each agent's step snapshot carries its own DecisionSettings; a step with
    no decision selection runs no routing even while a sibling routes, so
    shared defaults never leak into an isolated agent.
    """
    control, _, _, _ = service
    policies = []

    follow = control.situated.follow

    def reasoning(rid, source, *, policy=None, **kw):
        policies.append((source.label, (policy or {}).get("decision")))
        return follow(rid, source, **kw)

    control.situated.follow = reasoning

    routed = options(reasoning=False, generation="off")
    routed.source.label = "Routed"
    from khipu.model_contracts import DecisionSettings

    routed.decision = DecisionSettings.model_validate(
        {
            "contract": "telar/decision-routing/settings/v1",
            "enabled": True,
            "provider_id": "rules",
            "model_id": None,
            "allowed_actions": ["stop"],
            "fallback": "stop",
            "fallback_provider_id": None,
            "allow_external_text": False,
            "limits": {"deadline_seconds": 60, "max_output_tokens": 512},
        }
    )
    isolated = options(reasoning=False, generation="off")
    isolated.source.label = "Isolated"

    plans = [
        Plan(
            name="Routed",
            steps=[routed],
            kind="loop",
            cycles=1,
            limits=Limits(stop_when_stagnant=False),
        ),
        Plan(
            name=isolated.source.label,
            steps=[isolated],
            kind="loop",
            cycles=1,
            limits=Limits(stop_when_stagnant=False),
        ),
    ]
    p = ProgramService(control)
    req = SwarmSubmit(request_id="decision-iso", agents=plans)
    swarm = p.start_swarm(req)
    wait_until(
        lambda: all(
            p.get(child)["status"] in {"complete", "failed", "stopped"}
            for child in swarm["agent_ids"]
        )
    )
    by_label = dict(policies)
    assert (by_label.get("Routed") or {}).get("enabled") is True
    assert by_label.get("Isolated") is None
