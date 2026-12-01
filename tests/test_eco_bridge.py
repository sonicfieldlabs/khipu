"""Eco is a bounded local client; the existing owners decide access and execution."""

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from test_inscriptions import coupled, execution, permit  # noqa: F401

from khipu.eco_bridge import BridgeError, EcoBridge, LoopbackTransport
from khipu.server import create_app
from khipu.workspace import WorkspaceRegistry


@pytest.mark.parametrize(
    "origin",
    [
        "https://example.com",
        "http://localhost:3000",
        "http://127.0.0.1",
        "http://127.0.0.1:3/path",
        "http://127.0.0.1:3?token=x",
        "http://u:p@127.0.0.1:3",
        "file:///etc/passwd",
        "http://127.0.0.1:0",
        "http://127.0.0.1:bad",
    ],
)
def test_remote_ambiguous_or_credentialed_origins_rejected(origin):
    with pytest.raises(BridgeError, match="explicit_loopback"):
        LoopbackTransport(origin)


def client_fixture():
    calls = []
    runtime = dict(owner_controls=True, workspace=dict(id="ws-test", generation="g1"))

    def transport(method, path, payload, headers):
        calls.append((method, path, payload))
        result = (
            runtime
            if path == "/runtime.json"
            else dict(
                contract="oida/representation-execution/v1",
                workspace_ref="ws-test",
                actor_ref="owner:test",
            )
        )
        return result, dict(headers)

    return EcoBridge("http://127.0.0.1:19992", "ws-test", "g1", transport=transport), calls, runtime


def test_proposal_is_pure_immutable_and_exact_before_explicit_execution():
    bridge, calls, _ = client_fixture()
    request = execution([dict(kind="workspace", ref="ws-test")])
    proposal = bridge.propose_execution(request)
    assert calls == []
    original = copy.deepcopy(proposal.inspect())
    request["remember"] = False
    assert proposal.inspect() == original
    for kwargs in (
        {"expected_sha256": proposal.sha256},
        {"expected_sha256": "0" * 64, "execute": True},
    ):
        with pytest.raises(BridgeError, match="explicit_exact_proposal"):
            bridge.execute(proposal, **kwargs)
    assert calls == []
    bridge.execute(proposal, expected_sha256=proposal.sha256, execute=True)
    dispatched = [(method, path, payload) for method, path, payload in calls if method == "POST"]
    assert len(dispatched) == 1 and dispatched[0][1] == "/api/owner/inscriptions/execute"
    assert json.loads(dispatched[0][2])["remember"] is True
    assert "research_identity" not in json.loads(dispatched[0][2])


@pytest.mark.parametrize(
    "change",
    [
        dict(scope_path=[dict(kind="workspace", ref="other")]),
        dict(remember=None),
        dict(provider_id="../terms"),
        dict(model_id=""),
        dict(actor_ref="agent:eco"),
        dict(operation_ref="forged"),
        dict(remember=1),
        dict(
            scope_path=[
                dict(kind="workspace", ref="ws-test"),
                dict(kind="workspace", ref="ws-test"),
            ]
        ),
    ],
)
def test_invalid_or_authority_inventing_proposals_do_not_dispatch(change):
    bridge, calls, _ = client_fixture()
    request = execution([dict(kind="workspace", ref="ws-test")]) | change
    with pytest.raises(BridgeError):
        bridge.propose_execution(request)
    assert calls == []


def test_changed_runtime_stops_read_and_generation_bound_proposal():
    bridge, calls, runtime = client_fixture()
    proposal = bridge.propose_execution(execution([dict(kind="workspace", ref="ws-test")]))
    runtime["workspace"]["generation"] = "g2"
    with pytest.raises(BridgeError, match="workspace_changed"):
        bridge.record("akm-test")
    with pytest.raises(BridgeError, match="workspace_changed"):
        bridge.execute(proposal, expected_sha256=proposal.sha256, execute=True)
    assert all(path == "/runtime.json" for _, path, _ in calls)


def test_owner_response_generation_is_rechecked_and_never_retried():
    bridge, calls, runtime = client_fixture()
    original = bridge._transport

    def changed(method, path, payload, headers):
        result, returned = original(method, path, payload, headers)
        if path.endswith("/execute"):
            returned["X-Khipu-Generation"] = "g2"
        return result, returned

    bridge._transport = changed
    proposal = bridge.propose_execution(execution([dict(kind="workspace", ref="ws-test")]))
    with pytest.raises(BridgeError) as error:
        bridge.execute(proposal, expected_sha256=proposal.sha256, execute=True)
    assert error.value.outcome == "unknown"
    assert sum(method == "POST" for method, _, _ in calls) == 1


@pytest.mark.parametrize(
    "identifier", ["../terms", "x?grant=true", "https://example.com", "x/execute", "x\nheader"]
)
def test_record_selector_cannot_become_an_arbitrary_path(identifier):
    bridge, calls, _ = client_fixture()
    with pytest.raises(BridgeError):
        bridge.record(identifier)
    assert calls == []


def test_coupled_exact_work_return_and_withdrawal(request):
    client, _, provider, _, scope, uses = request.getfixturevalue("coupled")

    def transport(method, path, payload, headers):
        if path == "/runtime.json":
            return dict(
                owner_controls=True, workspace=dict(id="fixture:workspace", generation="g1")
            ), headers
        response = client.request(
            method, path, content=payload, headers={**headers, "Content-Type": "application/json"}
        )
        if response.status_code >= 400:
            raise BridgeError("owner_refused", status=response.status_code, outcome="refused")
        # This legacy fixture has no WorkspaceContext. The separate test below
        # exercises production generation headers and refusal through the actual middleware.
        return response.json(), headers

    bridge = EcoBridge("http://127.0.0.1:19992", "fixture:workspace", "g1", transport=transport)
    assert bridge.capabilities()["actor_ref"] == "owner:fixture"
    assert bridge.providers()["providers"][0]["id"] == "fixture-text"
    assert bridge.models("fixture-text")["models"][0]["id"] == "fixture-model"
    assert bridge.profiles(scope)["active_adoptions"] == []
    permit(client, uses)
    proposal = bridge.propose_execution(execution(scope))
    assert provider.calls == 0
    result = bridge.execute(proposal, expected_sha256=proposal.sha256, execute=True)
    assert provider.calls == 1 and result["execution"]["acoustic_execution"] is False
    detail = bridge.record(result["execution"]["record_ref"])
    assert any(a["text"] == "hum\r\n  hum\r\n" for a in detail["artifacts"])
    assert any(a["text"] == result["text"] for a in detail["artifacts"])
    prepared = bridge.prepare_return(
        result["execution"]["record_ref"], detail["outputs"][0]["representation_ref"]
    )
    assert provider.calls == 1 and prepared["request"]["remember"] is False
    assert "provider_id" not in prepared["request"]
    assert bridge.execution(result["execution"]["operation_ref"])["status"] == "completed"
    terms = client.get("/api/owner/inscriptions/terms/fixture:source").json()
    client.put(
        "/api/owner/inscriptions/terms/fixture:source",
        json=dict(
            actions=["read_metadata"],
            basis="Fixture withdrawal",
            expected_revision=terms["revision"],
        ),
    )
    with pytest.raises(BridgeError) as error:
        bridge.execute(proposal, expected_sha256=proposal.sha256, execute=True)
    assert error.value.status == 403 and provider.calls == 1


def test_real_workspace_middleware_rejects_generation_race(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "workspaces", tmp_path / "trials")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="eco-fixture-g1")
    calls = []

    def owner_call(*args, **kwargs):
        calls.append(args)
        return {}

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner_call)
    app = create_app(
        owner_urls={"oida": "http://127.0.0.1:19993"},
        workspace_context=context,
        workspace_registry=registry,
    )
    client = TestClient(app, client=("127.0.0.1", 12345))

    def transport(method, path, payload, headers):
        if path != "/runtime.json":
            registry.publish_active("testing", generation="eco-fixture-g2")
        response = client.request(
            method, path, content=payload, headers={**headers, "Content-Type": "application/json"}
        )
        if response.status_code >= 400:
            raise BridgeError("owner_refused", status=response.status_code)
        return response.json(), dict(response.headers)

    bridge = EcoBridge(
        "http://127.0.0.1:19992", context.id, context.generation, transport=transport
    )
    with pytest.raises(BridgeError) as error:
        bridge.prepare_return("akm-fixture", "rep-fixture")
    assert error.value.status == 409 and calls == []


def test_no_grants_adoption_publication_or_transport_control_tool():
    for name in ("grant", "adopt", "resume", "publish", "declare_terms", "request"):
        assert not hasattr(EcoBridge, name)


def test_navigation_continuation_is_forwarded_without_expanding_authority():
    from urllib.parse import parse_qs, urlsplit

    bridge, calls, _ = client_fixture()
    bridge.records(limit=200, output_kind="work", form="text", query="▧ & source", cursor="A" * 43)
    query = parse_qs(urlsplit(calls[-1][1]).query)
    assert query == dict(
        limit=["200"], output_kind=["work"], form=["text"], query=["▧ & source"], cursor=["A" * 43]
    )
    with pytest.raises(BridgeError):
        bridge.records(query="x" * 201)
    for kind in ("swarm", "run", "invocation"):
        with pytest.raises(BridgeError, match="coordinator_scope_unavailable"):
            bridge.propose_execution(
                execution([dict(kind="workspace", ref="ws-test"), dict(kind=kind, ref="caller")])
            )


def test_real_loopback_transport_has_no_redirect_or_proxy_and_bounds_disclosure(monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            requests.append((self.path, dict(self.headers)))
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/private")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"value": "x" * 90}).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("NO_PROXY", "")
        transport = LoopbackTransport(f"http://127.0.0.1:{server.server_port}")
        response, _ = transport("GET", "/valid", None, {"X-Khipu-Generation": "g1"})
        assert response == {"value": "x" * 90}
        assert requests[-1][1]["X-Khipu-Generation"] == "g1"
        with pytest.raises(BridgeError) as error:
            transport("GET", "/redirect", None, {})
        assert error.value.status == 302 and not any(path == "/private" for path, _ in requests)
        monkeypatch.setattr("khipu.eco_bridge.MAX_RESPONSE", 64)
        with pytest.raises(BridgeError, match="response_too_large"):
            transport("GET", "/large", None, {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
