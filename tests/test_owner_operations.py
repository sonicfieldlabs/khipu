"""Accepted owner jobs stay owned until their specific settlement proof arrives."""

import threading

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu.server import create_app


@pytest.fixture
def owned(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    origins = {
        "oida": "http://127.0.0.1:19991",
        "germ": "http://127.0.0.1:19992",
        "akousmata": "http://127.0.0.1:19993",
    }
    app = create_app(owner_urls=origins)
    return TestClient(app, client=("127.0.0.1", 50000)), app.state.transport(), origins


@pytest.mark.parametrize("kind", ["routing", "acoustic", "germ"])
def test_owner_specific_stop_waits_for_settlement(owned, monkeypatch, kind):
    http, manager, _ = owned
    identifier = "a" * 32
    done = False
    calls = []
    submit, upstream, status_path, cancel_path = {
        "routing": (
            "routing/jobs",
            "/reasoning/workspace/routing/jobs",
            f"/reasoning/workspace/routing/jobs/{identifier}",
            f"/reasoning/workspace/routing/jobs/{identifier}/cancel",
        ),
        "acoustic": (
            "acoustic/backfill",
            "/api/acoustic/backfill",
            "/api/acoustic/status",
            f"/api/acoustic/jobs/{identifier}/cancel",
        ),
        "germ": (
            "generation/render",
            "/workspace/render",
            f"/jobs/{identifier}",
            f"/jobs/{identifier}/cancel",
        ),
    }[kind]

    def owner(origin, path, **kwargs):
        calls.append(path)
        if path == "/workspace/capabilities":
            return {"generators": [dict(id="sm-sfx", available=True)]}
        if path == upstream:
            value = {"id": identifier, "job_id": identifier, "status": "queued"}
            return {"jobs": [value]} if kind == "germ" else value
        if path == cancel_path:
            return {"id": identifier, "status": "cancelled", "cancellation_requested": True}
        assert path == status_path
        value = {
            "id": identifier,
            "job_id": identifier,
            "status": "cancelled" if done else "running",
        }
        if done:
            value.update(
                finished_at=123, metrics={"execution_state": "settled", "receipt_ready": True}
            )
        return {"jobs": [value]} if kind == "acoustic" else value

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    payload = {"request_id": identifier}
    if kind == "routing":
        payload["settings"] = {"enabled": True, "provider_id": "akouo"}
    assert http.post("/api/owner/" + submit, json=payload).status_code in {
        200,
        202,
    }
    (action,) = manager.actions()
    assert action["job_id"] == identifier and action["settlement"] == kind
    manager.command("stop")
    assert calls == (["/workspace/capabilities"] if kind == "germ" else []) + [
        upstream,
        cancel_path,
        status_path,
    ]
    assert manager.actions()[0]["status"] == "cancelling"
    with pytest.raises(HTTPException):
        manager.admit()
    done = True
    manager.reconcile()
    assert manager.actions() == []
    manager.command("resume")


def test_batch_render_keeps_every_job_and_requires_receipt(owned, monkeypatch):
    http, manager, _ = owned
    settled = False
    calls = []

    def owner(origin, path, **kwargs):
        calls.append(path)
        if path == "/workspace/capabilities":
            return {"generators": [dict(id="sm-sfx", available=True)]}
        if path == "/workspace/render":
            return {
                "jobs": [
                    {"job_id": "one", "status": "queued"},
                    {"job_id": "two", "status": "queued"},
                ]
            }
        if path.endswith("/cancel"):
            return {"status": "cancelled"}
        return {
            "job_id": path.rsplit("/", 1)[-1],
            "status": "cancelled",
            "metrics": {"execution_state": "settled", "receipt_ready": settled},
        }

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    assert http.post("/api/owner/generation/render", json={}).status_code == 200
    assert {action["job_id"] for action in manager.actions()} == {"one", "two"}
    manager.command("stop")
    assert len(manager.actions()) == 2
    assert "/jobs/one/cancel" in calls and "/jobs/two/cancel" in calls
    settled = True
    manager.reconcile()
    assert manager.actions() == []


def test_routing_timeout_keeps_request_identity_and_restart_is_not_settlement(owned, monkeypatch):
    http, manager, _ = owned
    calls = []

    def owner(origin, path, **kwargs):
        calls.append(path)
        if path.endswith("/decide"):
            raise HTTPException(503, "fixture timeout after possible dispatch")
        return {"id": "owned", "status": "interrupted", "finished_at": 123}

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    assert http.post("/api/owner/routing/decide", json={"request_id": "owned"}).status_code == 503
    assert manager.actions()[0]["job_id"] == "owned"
    manager.reconcile()
    assert calls[-1] == "/reasoning/workspace/routing/jobs/owned"
    assert manager.actions()[0]["status"] == "needs_review"


@pytest.mark.parametrize(
    "returned",
    [{"id": "someone-else", "status": "complete"}, {"id": "../escape", "status": "complete"}, {}],
)
def test_bad_async_identity_never_settles_or_cancels_another_job(owned, monkeypatch, returned):
    http, manager, _ = owned
    calls = []

    def owner(origin, path, **kwargs):
        calls.append(path)
        return returned

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    assert http.post("/api/owner/routing/jobs", json={"request_id": "owned"}).status_code == 202
    assert manager.actions()[0]["status"] == "needs_review"
    manager.command("stop")
    assert not any("someone-else" in path or "escape" in path for path in calls)


@pytest.mark.parametrize(
    "path,body,upstream,result",
    [
        (
            "routing/qualify/typesafe",
            None,
            "/reasoning/workspace/routing/qualify/typesafe",
            {"status": "protocol_qualified"},
        ),
        ("acoustic/query", {"text": "synthetic"}, "/api/acoustic/query", {"results": []}),
        ("generation/models/reboot", {"model": "fixture"}, "/models/reboot", {"status": "ready"}),
    ],
)
def test_synchronous_work_is_recorded_and_timeout_stays_unknown(
    owned, monkeypatch, path, body, upstream, result
):
    http, manager, _ = owned
    timeout = False

    def owner(origin, requested, **kwargs):
        if requested == "/models":
            return {"providers": [dict(id="mock", available=True)]}
        if requested == "/workspace/capabilities":
            return {
                "generators": [
                    {"id": "fixture", "available": True, "provider": "mock", "model": "fixture"}
                ]
            }
        assert requested == upstream
        assert manager.requests == 1
        assert any(action["path"] == upstream for action in manager.actions())
        if timeout:
            raise HTTPException(503, "fixture timeout")
        return result

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    assert http.post("/api/owner/" + path, json=body).status_code == 200
    assert manager.actions() == []
    timeout = True
    assert http.post("/api/owner/" + path, json=body).status_code == 503
    assert manager.actions()[0]["status"] == "needs_review"


def test_batch_binding_cannot_open_an_admission_gap(owned, monkeypatch):
    _, manager, origins = owned
    between, release, attempted, finished = (threading.Event() for _ in range(4))
    original = manager.save_action
    admitted = []

    def save(action, status):
        original(action, status)
        if action.get("job_id") == "first" and status == "complete":
            between.set()
            assert release.wait(2)

    def submit():
        manager.owner_action(
            lambda *a, **kw: {
                "jobs": [
                    {"job_id": "first", "status": "done"},
                    {"job_id": "second", "status": "queued"},
                ]
            },
            origins["germ"],
            "/workspace/render",
            {"data": b"{}"},
            manager.epoch,
        )

    def try_admit():
        attempted.set()
        try:
            manager.admit()
            admitted.append(True)
        except HTTPException:
            admitted.append(False)
        finally:
            finished.set()

    monkeypatch.setattr(manager, "save_action", save)
    worker = threading.Thread(target=submit)
    worker.start()
    assert between.wait(2)
    contender = threading.Thread(target=try_admit)
    contender.start()
    assert attempted.wait(2)
    try:
        assert not finished.wait(0.03)
    finally:
        release.set()
        worker.join(2)
        contender.join(2)
    assert admitted == [False]
    assert manager.requests == 0
    assert [action["job_id"] for action in manager.actions()] == ["second"]


@pytest.mark.parametrize(
    "result",
    [
        None,
        {"jobs": None},
        {"jobs": [{"id": "a" * 32, "status": "complete", "finished_at": "invalid"}]},
    ],
)
def test_malformed_acoustic_settlement_stays_unresolved(owned, monkeypatch, result):
    http, manager, _ = owned
    monkeypatch.setattr(
        "khipu.source_inputs._owner_request", lambda *a, **kw: {"id": "a" * 32, "status": "queued"}
    )
    assert http.post("/api/owner/acoustic/backfill", json={}).status_code == 200
    monkeypatch.setattr("khipu.source_inputs._owner_request", lambda *a, **kw: result)
    manager.reconcile()
    assert manager.actions()[0]["status"] == "needs_review"


def test_invalid_capture_identity_cannot_be_treated_as_safe_background_capture(owned, monkeypatch):
    http, manager, _ = owned
    monkeypatch.setattr("khipu.source_inputs._owner_request", lambda *a, **kw: {"id": "invalid"})
    assert http.post("/api/owner/sources/system-output/start").status_code == 200
    assert manager.actions()[0]["status"] == "needs_review"
    with pytest.raises(HTTPException):
        manager.admit()
