"""Regressions for the 2026-09-10 Central audit repairs."""

import threading
from types import SimpleNamespace

import pytest
from conftest import options
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu import ecology, listening, monitoring
from khipu.control import RunOptions, Start
from khipu.operations import BudgetEnded
from khipu.situated import SituatedRunner


def test_monitoring_state_survives_a_missing_child_run(monkeypatch):
    def missing(identifier):
        raise HTTPException(404, "Run not found")

    control = SimpleNamespace(state=lambda summary=True: {"runs": [], "presets": []}, get=missing)
    agent = dict(
        id="swarm-x-1",
        status="complete",
        run_ids=["gone"],
        plan=dict(name="A", steps=[], cycles=1, limits={}),
        cycle=1,
        step=0,
        budget=None,
        stopping_reason=None,
    )
    programs = SimpleNamespace(
        state=lambda summary=True: {"programs": [], "presets": [], "swarms": []},
        swarms=lambda limit=None: [dict(id="swarm-x", name="S", status="complete", agents=[agent])],
    )
    situated = SimpleNamespace(state=lambda **kw: {"chains": []})
    monkeypatch.setattr(monitoring, "recent", lambda limit=120: [])
    app = FastAPI()
    app.include_router(monitoring.build_router({}, lambda: control, lambda: programs, situated))
    value = TestClient(app).get("/api/owner/monitoring/state")
    assert value.status_code == 200
    assert value.json()["swarms"][0]["agents"][0]["current_run"] is None


def test_listening_options_tolerate_missing_capture_sources(monkeypatch):
    def send(origin, path, **kw):
        if path == "/listening/options":
            return dict(models=[], route_presets=[], controls=dict(modes=[]))
        raise HTTPException(503, "capture sources are not configured")

    monkeypatch.setattr(listening, "owner_request", send)
    app = FastAPI()
    app.include_router(listening.build_router(dict(oida="http://127.0.0.1:5191")))
    value = TestClient(app).get("/api/owner/listening/options").json()
    assert value["radio_sources"] == []
    assert "capture" in value["capture_error"]


@pytest.mark.parametrize("exc", [InterruptedError("stopped"), BudgetEnded("budget")])
def test_acoustic_retrieval_re_raises_interruptions(exc):
    def call(*a, **kw):
        raise exc

    service = SimpleNamespace(call=call)
    with pytest.raises(type(exc)):
        ecology.retrieve(service, options().source, "rid", "related")
    service.call = lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("down"))
    assert ecology.retrieve(service, options().source, "rid", "related")["status"] == "unavailable"


def test_settled_runs_have_no_shared_stop_event(service):
    s, _, _, _ = service
    s.start(Start(request_id="done", options=options()))
    s.thread.join(5)
    assert s.get("done")["status"] == "complete"
    assert "done" not in s.events
    # Saving a row without a live worker must not consult another run's event.
    run = s.get("done")
    run["status"] = "running"
    s.save(run)
    assert s.get("done")["status"] == "running"


def test_run_duration_accepts_generator_minimum():
    assert RunOptions(source=options().source, duration=0.5).duration == 0.5
    with pytest.raises(ValueError):
        RunOptions(source=options().source, duration=0.05)


def test_fork_resume_keeps_a_stop_requested_before_the_thread_started(tmp_path):
    runner = SituatedRunner({}, None, root=tmp_path)
    runner.policy = lambda: dict(enabled=True, rules=dict(max_steps=1), relistening={})
    chain = dict(
        id="ready-1",
        status="ready",
        origin="fork",
        parent_id=None,
        created_at="2026-01-01T00:00:00+00:00",
        source=options().source.model_dump(),
        settings=dict(
            enabled=True,
            relistening={"enabled": False, "modalities": []},
            rules=dict(
                max_steps=1,
                autonomous=False,
                loop=False,
                relisten="never",
                relisten_route="deep",
                continuation="never",
                branch=False,
                generate=False,
                max_relistens=0,
                max_branches=0,
                max_generations=0,
                generation_model="sm-sfx",
                generation_seconds=5,
            ),
        ),
        record_ids=["rid"],
        record_id="rid",
        decisions=[],
        moves=[],
        comparisons=[],
        landmarks=[],
        interventions=[],
        error=None,
    )
    runner.save(chain)
    started = threading.Event()
    original_follow = runner.follow

    def slow_follow(*args, **kwargs):
        started.wait(2)
        return original_follow(*args, **kwargs)

    runner.follow = slow_follow
    runner.intervene("ready-1", "resume")
    assert runner.stop("ready-1")["stop_requested"] is True
    started.set()
    deadline = threading.Event()
    for _ in range(50):
        if runner.get("ready-1")["status"] == "stopped":
            break
        deadline.wait(0.1)
    assert runner.get("ready-1")["status"] == "stopped"


def test_an_owner_call_forwards_its_response_limit(monkeypatch):
    """A reasoning decision asks for a larger ceiling; the shim must pass it on.

    Found on 15 September by running one: the listening completed and the run
    failed at the reasoning stage with a TypeError, because the router's call
    took no ``response_limit``.
    """
    seen = {}

    def fake(origin, path, **kwargs):
        seen.update(origin=origin, path=path, **kwargs)
        return {"status": "complete"}

    monkeypatch.setattr(listening, "owner_request", fake)
    router = listening.build_router({"oida": "http://127.0.0.1:8865"})
    value = router.call(
        "/reasoning/workspace/situated/decide",
        {"a": 1},
        timeout=120,
        response_limit=4 * 1024 * 1024,
    )
    assert value == {"status": "complete"}
    assert seen["response_limit"] == 4 * 1024 * 1024 and seen["timeout"] == 120


def test_an_owner_call_forwards_its_method(monkeypatch):
    """The circuit keeps its run memory with a PUT. Found on 30 October by running one: the call
    took no ``method``, so the memory never reached Akousmata and stayed unsynced."""
    seen = {}

    def fake(origin, path, **kwargs):
        seen.update(origin=origin, path=path, **kwargs)
        return {"revision": 1}

    monkeypatch.setattr(listening, "owner_request", fake)
    router = listening.build_router({"akousmata": "http://127.0.0.1:8866"})
    router.call("/api/runs/s/memory", {"memory": {}}, owner="akousmata", method="PUT")
    assert seen["method"] == "PUT" and seen["origin"] == "http://127.0.0.1:8866"


def test_every_keyword_the_situated_runner_sends_is_accepted():
    """The runner reaches its owners through the listening router's call.

    This compares the keywords used at every ``self.call(...)`` site in
    situated.py against that function's signature, because a call this
    indirect fails at runtime rather than at import.
    """
    import ast
    import inspect
    from pathlib import Path

    source = Path(inspect.getfile(SituatedRunner)).read_text()
    tree = ast.parse(source)
    used = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "call"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
        ):
            used.update(k.arg for k in node.keywords if k.arg)
    accepted = set(inspect.signature(listening.build_router({}).call).parameters)
    assert used, "no self.call sites found; this test has stopped testing anything"
    assert used <= accepted, (
        f"situated.py sends {sorted(used - accepted)}, which the router refuses"
    )
