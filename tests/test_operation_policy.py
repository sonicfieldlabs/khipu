"""Exercise the real app boundary before body validation or owner execution."""

import re

import pytest
from fastapi.testclient import TestClient

from khipu.operation_policy import OPERATIONS, operation_for
from khipu.server import create_app
from khipu.workspace import WorkspaceRegistry

ORIGINS = {
    "oida": "http://127.0.0.1:19991",
    "germ": "http://127.0.0.1:19992",
    "akousmata": "http://127.0.0.1:19993",
}
TAILNET = "https://fixture.example.ts.net"


def concrete(path):
    return re.sub(r"\{[^}]+\}", "a" * 32, path)


def work_cases():
    for op in OPERATIONS:
        if op.admission:
            yield op.method, concrete(op.path), {}
        for value, effect in op.variants:
            if effect != "work":
                continue
            if op.selector == "body":
                yield op.method, concrete(op.path), {"action": value}
            else:
                yield op.method, concrete(op.path.replace("{" + op.selector + "}", value)), {}


@pytest.fixture
def boundary(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(args)
        raise AssertionError("denied request reached owner I/O")

    monkeypatch.setattr("khipu.source_inputs._owner_request", forbidden)
    monkeypatch.setattr("khipu.source_inputs.PublicFetcher.get", forbidden)
    app = create_app(owner_urls=ORIGINS, tailnet_origins=(TAILNET,))
    return app, calls


def test_registry_covers_every_registered_owner_route(boundary, tmp_path):
    app, _ = boundary

    def walk(routes):
        for route in routes:
            included = getattr(route, "original_router", None)
            if included is not None:
                yield from walk(included.routes)
            elif getattr(route, "path", "").startswith("/api/owner/"):
                for method in route.methods:
                    yield method, route.path

    registry = WorkspaceRegistry(tmp_path / "registered-workspaces")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="fixture")
    workspace_app = create_app(
        owner_urls=ORIGINS, workspace_context=context, workspace_registry=registry
    )
    registered = set(walk(app.routes)) | set(walk(workspace_app.routes))
    declared = {(op.method, op.path) for op in OPERATIONS}
    assert registered == declared
    assert len(declared) == len(OPERATIONS)


@pytest.mark.parametrize("method,path,body", list(work_cases()))
@pytest.mark.parametrize("held", ["pause", "stop", "stale"])
def test_every_work_entry_refuses_before_owner_io(boundary, monkeypatch, method, path, body, held):
    app, calls = boundary
    if held == "stale":
        monkeypatch.setattr("khipu.owner_binding.workspace_ready", lambda: False)
    else:
        app.state.transport().command(held)
    http = TestClient(app, client=("127.0.0.1", 50000))
    response = http.request(method, path, json=body)
    assert response.status_code == 409, (path, response.text)
    assert calls == []
    assert app.state.transport().requests == 0


@pytest.mark.parametrize(
    "op", [op for op in OPERATIONS if op.local_only], ids=lambda op: op.method + op.path
)
@pytest.mark.parametrize("ingress", ["tailnet", "unknown"])
def test_sensitive_controls_refuse_before_any_owner_call(boundary, op, ingress):
    app, calls = boundary
    http = TestClient(app, client=("127.0.0.1" if ingress == "tailnet" else "192.0.2.10", 50000))
    headers = {"host": "fixture.example.ts.net", "origin": TAILNET} if ingress == "tailnet" else {}
    response = http.request(op.method, concrete(op.path), headers=headers, json={})
    assert response.status_code == 403, response.text
    assert calls == []


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/api/owner/listening-profiles/adoptions"),
        ("POST", "/api/owner/listening-profiles/adoptions/adp_fixture/revoke"),
        ("PUT", "/api/owner/station/inscriptions/settings"),
        ("POST", "/api/owner/listening-profiles/authorities"),
        ("PUT", "/api/owner/inscriptions/terms/owner:fixture"),
    ],
)
def test_listening_file_adoption_and_inscription_sharing_are_local_only(method, path):
    """K-02 (13 October 2026): adopting or revoking a LISTENING.md revision and opening retained
    inscriptions to Station readers sit with authorities and material terms, on this computer."""
    operation = operation_for(method, path)
    assert operation is not None and operation.local_only


def test_a_delivery_is_configuration_and_its_routes_are_not_work():
    """Receiving audio starts nothing, so it is admitted while a run is active or the
    transport is held, from this computer and through the tailnet origin alike."""
    delivery = operation_for("POST", "/api/owner/arrivals")
    assert delivery.effect == "configure" and not delivery.admission and not delivery.local_only
    for action in ("dismiss", "restore"):
        decided = operation_for("POST", f"/api/owner/arrivals/arr_fixture/{action}")
        assert decided.effect == "configure" and not decided.local_only
    assert operation_for("POST", "/api/owner/arrivals/arr_fixture/listen") is None
    assert operation_for("DELETE", "/api/owner/arrivals/arr_fixture") is None
    for path in (
        "arrivals",
        "arrivals/arr_fixture",
        "arrivals/by-key/k",
        "arrivals/audio/arr_fixture",
    ):
        assert operation_for("GET", "/api/owner/" + path).effect == "read"


def test_unclassified_mutation_is_unavailable_even_if_a_route_is_added(boundary):
    app, calls = boundary

    @app.post("/api/owner/new-work")
    def unreviewed():
        calls.append("unreviewed")
        return {}

    assert TestClient(app).post("/api/owner/new-work").status_code == 404
    assert calls == []


@pytest.mark.parametrize(
    "method,path", [("POST", "/api/owner/routing/jobs"), ("GET", "/api/owner/sources/radio/a")]
)
def test_stale_browser_generation_rejects_work_including_reads(tmp_path, monkeypatch, method, path):
    registry = WorkspaceRegistry(tmp_path / "workspaces")
    registry.ensure_defaults()
    registry.publish_active("testing", generation="new")
    context = registry.context("testing")
    monkeypatch.setenv("AKOUSMATA_PATH", str(context.paths["akousmata"]))
    app = create_app(owner_urls=ORIGINS, workspace_context=context, workspace_registry=registry)
    response = TestClient(app).request(
        method,
        path,
        headers={"X-Khipu-Workspace": context.id, "X-Khipu-Generation": "old"},
    )
    assert response.status_code == 409
    assert "generation" in response.json()["detail"]


def test_cancellation_and_reads_still_work_through_tailnet_when_stopped(boundary, monkeypatch):
    app, _ = boundary
    calls = []

    def owner(origin, path, **kwargs):
        calls.append(path)
        return {"id": "job", "status": "running", "cancel_requested": True}

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    app.state.transport().command("stop")
    http = TestClient(app, client=("127.0.0.1", 50000))
    headers = {"host": "fixture.example.ts.net", "origin": TAILNET}
    assert http.post("/api/owner/routing/jobs/job/cancel", headers=headers).status_code == 200
    assert http.get("/api/owner/routing/queue", headers=headers).status_code == 200
    assert calls == [
        "/reasoning/workspace/routing/jobs/job/cancel",
        "/reasoning/workspace/routing/queue",
    ]


def test_eval_start_and_resume_admit_once_in_the_participant(boundary, monkeypatch):
    app, _ = boundary
    manager = app.state.transport()
    participant = app.state.transport_participants[0]
    admissions = []
    original = manager.admit

    def start(identifier, **kwargs):
        admissions.append(original())
        manager.requests -= 1
        return {"id": identifier, "status": "complete"}

    monkeypatch.setattr(participant, "start", start)
    http = TestClient(app, client=("127.0.0.1", 50000), headers={"Origin": "http://testserver"})
    for action in ("start", "resume"):
        assert (
            operation_for("POST", f"/api/owner/benchmark/campaigns/abc/{action}").effect
            == "self_admitted"
        )
        response = http.post(f"/api/owner/benchmark/campaigns/abc/{action}")
        assert response.status_code == (202 if action == "start" else 200), response.text
    monkeypatch.setattr(
        "khipu.benchmark.operational_studies.OperationalStudies.start",
        lambda self, identifier: start(identifier),
    )
    assert http.post("/api/owner/benchmark/studies/abc/start").status_code == 200
    assert len(admissions) == 3
    assert manager.requests == 0
