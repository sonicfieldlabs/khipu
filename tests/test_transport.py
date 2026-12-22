import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu.server import create_app
from khipu.transport import Transport, bind_worker, checkpoint


@pytest.fixture
def transport(tmp_path):
    control = SimpleNamespace(threads={}, events={})
    programs = SimpleNamespace(live={})
    discovery = SimpleNamespace(thread=None, active=None)
    situated = SimpleNamespace(live={})
    return Transport(
        tmp_path,
        {"germ": "http://127.0.0.1:9998", "oida": "http://127.0.0.1:9999"},
        lambda: control,
        lambda: programs,
        lambda: discovery,
        situated,
    )


def test_pause_stop_resume_cannot_revive_old_workers(transport):
    entered, finished = threading.Event(), threading.Event()
    errors = []
    transport.command("pause")

    def work():
        entered.set()
        try:
            checkpoint()
        except InterruptedError:
            errors.append("stopped")
        finished.set()

    with transport.context():
        worker = threading.Thread(target=bind_worker(work))
    worker.start()
    assert entered.wait(1) and not finished.wait(0.03)
    assert transport.state()["mode"] == "paused"
    transport.command("stop")
    transport.command("resume")
    assert finished.wait(1)
    worker.join()
    assert errors == ["stopped"]


def test_owned_job_timeout_cancel_and_late_settlement(transport, monkeypatch):
    def send(*args, **kwargs):
        return {"job_id": "owned-job", "status": "queued"}

    with transport.context():
        result = transport.owner_action(
            send, transport.origins["germ"], "/jobs/submit", {"data": b"{}"}, transport.epoch
        )
    assert result["job_id"] == "owned-job"
    calls = []

    def owner(origin, path, **kwargs):
        calls.append(path)
        return {
            "job_id": "owned-job",
            "status": "cancelled",
            "metrics": {"execution_state": "cancellation_requested"},
        }

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    transport.command("stop")
    assert calls == ["/jobs/owned-job/cancel", "/jobs/owned-job"]
    assert transport.state()["mode"] == "cancelling"
    with pytest.raises(HTTPException):
        transport.command("resume")
    monkeypatch.setattr(
        "khipu.source_inputs._owner_request",
        lambda *a, **kw: {
            "job_id": "owned-job",
            "status": "cancelled",
            "metrics": {"execution_state": "settled", "receipt_ready": True},
        },
    )
    transport.reconcile()
    transport.command("resume")
    assert transport.state()["mode"] == "running"


def test_unknown_timeout_needs_review_and_does_not_cancel_unrelated_work(transport):
    def timeout(*args, **kwargs):
        raise HTTPException(503, "Owner timed out")

    with pytest.raises(HTTPException):
        transport.owner_action(timeout, transport.origins["oida"], "/unknown", {"data": b"{}"}, 0)
    transport.command("stop")
    assert transport.actions()[0]["status"] == "needs_review"
    with pytest.raises(HTTPException):
        transport.admit()


def test_manual_admission_is_atomic_and_scheduler_lease_is_exclusive(transport):
    transport.admit()
    with pytest.raises(HTTPException):
        transport.admit()
    transport.requests -= 1
    other = Transport(
        transport.store.path.parent,
        {},
        transport.control,
        transport.programs,
        transport.discovery,
        transport.situated,
    )
    transport.start()
    try:
        other.start()
        assert other.lease_failed
        with pytest.raises(HTTPException):
            other.admit()
    finally:
        transport.close()
    assert not transport.thread.is_alive()


def test_snapshot_api_draft_only_and_mutating_entrypoints_latched(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    app = create_app(owner_urls={"germ": "http://127.0.0.1:9998"})
    c = TestClient(app)
    response = c.post(
        "/api/owner/transport/snapshots/save",
        json={
            "name": "Draft",
            "configuration": {
                "target": "quick",
                "options": {"source": {"kind": "microphone", "ref": "session"}},
            },
        },
    )
    assert response.status_code == 200, response.text
    saved = response.json()
    assert c.get("/api/owner/transport/snapshots/" + saved["id"]).json()["behavior"] == "draft_only"
    assert c.post("/api/owner/transport/stop", json={}).status_code == 200
    for route in (
        "control/run",
        "programs/start",
        "programs/swarm",
        "discovery/start",
        "listening/run",
        "generation/render",
        "generation/research/run",
        "generation/spectral/audify",
        "generation/native-relisten",
    ):
        result = c.post("/api/owner/" + route, json={})
        assert result.status_code == 409, (route, result.text)
    assert app.state.transport().requests == 0
    assert (
        c.post(
            "/api/owner/transport/resume", json={}, headers={"origin": "https://foreign.test"}
        ).status_code
        == 403
    )
    assert c.post("/api/owner/transport/resume", json={}).status_code == 200


def test_capture_stop_uses_only_owned_id_without_lease_polling(transport, monkeypatch):
    capture = "a" * 32
    transport.owner_action(
        lambda *a, **kw: {"id": capture, "active": True},
        transport.origins["oida"],
        "/inputs/start",
        {"data": b"{}"},
        0,
    )
    calls = []
    monkeypatch.setattr(
        "khipu.source_inputs._owner_request",
        lambda origin, path, **kw: calls.append(path) or {"stopped": True},
    )
    transport.reconcile()
    assert calls == []
    transport.command("stop")
    assert calls == [f"/inputs/{capture}/stop"]
    assert transport.actions() == []


def test_dispatch_preserves_targets_and_limits_and_refuses_ephemeral_inputs(transport):
    from khipu.control import RunOptions
    from khipu.programs import Plan

    source = dict(kind="cosmic", ref="coops_water_level", label="Fixture", mode="fixture")
    options = RunOptions(source=source)
    plan = Plan(name="Draft", kind="chain", steps=[options])
    calls = []
    transport.control().start = lambda request: (
        calls.append(("quick", request.options.model_dump(), request.initiator_class))
        or {"id": "quick"}
    )
    transport.programs().start = lambda request: (
        calls.append((request.plan.kind, request.plan.model_dump())) or {"id": request.plan.kind}
    )
    transport.programs().start_swarm = lambda request: (
        calls.append(("swarm", request.agents[0].model_dump())) or {"id": "swarm"}
    )
    transport.discovery().start = lambda request: (
        calls.append(("discovery", request.model_dump())) or {"id": "discovery"}
    )
    config = dict(
        options=options.model_dump(),
        chain=plan.model_dump(),
        loop=dict(plan.model_dump(), kind="loop", cycles=2),
        swarm=[plan.model_dump()],
        discovery={},
    )
    for target in ("quick", "chain", "loop", "swarm", "discovery"):
        with transport.context():
            transport.dispatch(config, target, "scheduled-test")
    assert [c[0] for c in calls] == ["quick", "chain", "loop", "swarm", "discovery"]
    assert calls[0][2] == "schedule_program_dispatch", "the agenda, not an operator, started it"
    assert calls[1][1]["limits"] == plan.limits.model_dump()
    assert calls[2][1]["cycles"] == 2
    config["chain"]["steps"][0]["source"].update(kind="microphone", ref="")
    with pytest.raises(ValueError, match="non-ephemeral"):
        transport.dispatch(config, "chain", "refused")


def test_oida_cancel_receipt_is_not_worker_termination(transport, monkeypatch):
    action = dict(
        id="timeout", owner="oida", path="/gateway/listen", operation_id="known", job_id=None
    )
    transport.save_action(action, "needs_review")
    monkeypatch.setattr(
        "khipu.source_inputs._owner_request", lambda *a, **kw: {"status": "cancelled"}
    )
    transport.command("stop")
    assert transport.actions(), "Oida cancellation can precede model worker settlement"
    with pytest.raises(HTTPException):
        transport.command("resume")
    monkeypatch.setattr(
        "khipu.source_inputs._owner_request", lambda *a, **kw: {"status": "complete"}
    )
    transport.reconcile()
    assert not transport.actions()


def test_lost_generation_ack_recovers_every_retained_job_without_replay(transport, monkeypatch):
    import json

    sent = []

    def lost(origin, path, **kwargs):
        sent.append(json.loads(kwargs["data"])["request_id"])
        raise HTTPException(503, "Lost acknowledgement")

    with pytest.raises(HTTPException):
        transport.owner_action(
            lost, transport.origins["germ"], "/workspace/render", {"data": b"{}"}, transport.epoch
        )
    calls = []

    def retained(origin, path, **kwargs):
        assert not kwargs.get("data")
        calls.append(path)
        if path.startswith("/jobs/requests/"):
            return {
                "request_id": sent[0],
                "jobs": [{"job_id": "one", "status": "done"}, {"job_id": "two", "status": "done"}],
            }
        return {
            "job_id": path.rsplit("/", 1)[-1],
            "status": "done",
            "metrics": {"execution_state": "settled", "receipt_ready": True},
        }

    monkeypatch.setattr("khipu.source_inputs._owner_request", retained)
    transport.reconcile()
    assert calls == ["/jobs/requests/" + sent[0], "/jobs/one", "/jobs/two"]
    assert transport.actions() == []


def test_interrupted_generation_is_reviewable_and_cannot_claim_settlement():
    from khipu.job_status import settled_job
    from khipu.owner_operations import settlement

    result = {"status": "error", "metrics": {"execution_state": "interrupted"}}
    assert not settled_job(result)
    assert settlement({"owner": "germ", "settlement": "germ"}, result) == "needs_review"


def test_scheduled_direct_text_grant_and_reactivation_are_operator_only(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    app = create_app(owner_urls={"germ": "http://127.0.0.1:9998"})
    client = TestClient(app, client=("127.0.0.1", 5842))
    route = "/api/owner/transport/"
    agent = {"X-Khipu-Agent": "fixture"}
    step = {
        "source": {"kind": "library", "ref": "a" * 64, "label": "Test"},
        "reasoning": True,
        "model_id": "test",
        "provider_id": "openai",
        "reasoning_effort": "medium",
        "reasoning_harness": {
            "role": "reasoning",
            "transport": "codex_app_server",
            "harness_id": "codex",
            "provider_id": "openai",
            "model_id": "test",
            "deployment_id": "example",
        },
    }
    saved = client.post(
        route + "snapshots/save",
        json={"name": "Direct", "configuration": {"target": "quick", "options": step}},
    ).json()
    data = dict(
        name="Scheduled",
        snapshot_id=saved["id"],
        revision=saved["revision"],
        snapshot_hash=saved["sha256"],
        target="quick",
        timezone="UTC",
        schedule=dict(kind="once", at="2099-01-01T00:00:00+00:00"),
        enabled=False,
    )
    assert client.post(route + "agenda/save", json=[]).status_code == 422
    assert client.post(route + "agenda/save", json=data).status_code == 422
    data["direct_text"] = True
    assert TestClient(app).post(route + "agenda/save", json=data).status_code == 403
    assert client.post(route + "agenda/save", json=data, headers=agent).status_code == 403
    response = client.post(route + "agenda/save", json=data)
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["direct_text"] and not item["enabled"]
    enable = route + "agenda/" + item["id"] + "/enable"
    assert client.post(enable, json={}, headers=agent).status_code == 403
    assert client.post(enable, json={}).json()["enabled"]
    assert not client.post(route + "agenda/" + item["id"] + "/disable", json={}).json()["enabled"]
    app.state.transport().close()
