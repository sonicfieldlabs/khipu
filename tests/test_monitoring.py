import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu import monitoring


def test_diagnostics_use_owner_health_contracts_and_report_failures(monkeypatch):
    paths = {
        "akousmata": "/api/health",
        "oida": "/health",
        "germ": "/health",
        "cosmo": "/health",
    }
    calls = []

    def request(origin, path, **kwargs):
        assert path == paths[origin]
        assert kwargs["timeout"] == 4
        calls.append(origin)
        if origin == "cosmo":
            raise ConnectionError("Service unavailable")
        return {"status": "ok"}

    monkeypatch.setattr(monitoring, "owner_request", request)
    app = FastAPI()
    app.include_router(monitoring.build_router({k: k for k in paths}, None, None, None))
    response = TestClient(app).get("/api/owner/monitoring/diagnostics")
    assert response.status_code == 200
    assert sorted(calls) == sorted(paths)
    probes = {p["owner"]: p for p in response.json()["probes"]}
    assert probes["cosmo"]["status"] == "unavailable"
    assert all(probes[k]["status"] == "reachable" for k in paths if k != "cosmo")
    assert all(p["latency_ms"] >= 0 for p in probes.values())


def test_capability_federation_retains_partial_owner_failures(monkeypatch, tmp_path):
    monkeypatch.setenv("LISTENINGSTACK_RESOURCE_DIR", str(tmp_path))

    def request(origin, path, **kwargs):
        assert kwargs["response_limit"] == 512 * 1024
        if origin == "germ":
            return {"contract": "wrong", "owner": origin}
        return {
            "contract": "listening-stack/capability-catalog/v1",
            "owner": origin,
            "deployments": [],
            "legacy_models": [{"id": "existing"}],
        }

    monkeypatch.setattr(monitoring, "owner_request", request)
    app = FastAPI()
    app.include_router(
        monitoring.build_router({k: k for k in ("oida", "germ", "akousmata")}, None, None, None)
    )
    result = TestClient(app).get("/api/owner/monitoring/capabilities").json()
    owners = {item["owner"]: item for item in result["owners"]}
    assert owners["germ"]["status"] == "unavailable"
    assert owners["oida"]["catalog"]["legacy_models"] == [{"id": "existing"}]
    assert result["admission"]["capacity"] == 1


def monitor_snapshot():
    return {
        "transport": {
            "mode": "running",
            "admission": "running",
            "active": 1,
            "scheduler": "running",
            "actions": [{"id": "queued", "status": "queued", "context": "PRIVATE_CANARY"}],
        },
        "control": {"presets": ["PRIVATE_CANARY"]},
        "program_state": {"presets": ["PRIVATE_CANARY"]},
        "runs": [
            {
                "id": "safe-run",
                "status": "running",
                "stage": "listening",
                "waiting_for": "resource",
                "source": {"label": "PRIVATE_CANARY"},
            }
        ],
        "programs": [{"id": "safe-program", "status": "running", "name": "PRIVATE_CANARY"}],
        "operations": [{"id": "op", "status": "complete", "error": "PRIVATE_CANARY"}],
        "resource_admission": {
            "capacity": 1,
            "busy": True,
            "holder": {"context": "PRIVATE_CANARY"},
        },
        "paths": [
            {
                "id": "path",
                "decisions": [
                    {
                        "contract": "oida/routing-decision/v1",
                        "id": "decision",
                        "prepared_context": "PRIVATE_CANARY",
                    }
                ],
            }
        ],
        "model_activity": [{"summary": "PRIVATE_CANARY"}],
        "usage": {"input_tokens": 99},
    }


def test_monitor_boundary_keeps_safe_status_when_disclosure_is_denied_or_offline(monkeypatch):
    from fastapi.routing import APIRoute

    from khipu import disclosure
    from khipu.server import create_app

    mode = ["allowed"]

    def proof(*args, **kwargs):
        if mode[0] == "offline":
            raise TimeoutError("PRIVATE_CANARY")
        return {"states": {"decision": mode[0] == "allowed"}}

    monkeypatch.setattr(disclosure, "owner_request", proof)
    app = create_app(owner_urls={"oida": "http://127.0.0.1:8865"})
    app.router.routes.insert(
        0, APIRoute("/api/owner/monitoring/state", monitor_snapshot, methods=["GET"])
    )
    app.router.routes.insert(
        0, APIRoute("/api/owner/history/phase-b", monitor_snapshot, methods=["GET"])
    )
    client = TestClient(app)
    for state in ("allowed", "denied", "offline", "allowed"):
        mode[0] = state
        response = client.get("/api/owner/monitoring/state")
        assert response.status_code == 200
        value = response.json()
        assert value["transport"]["mode"] == "running"
        assert value["transport"]["actions"][0]["status"] == "queued"
        assert value["runs"][0]["status"] == "running"
        assert value["resource_admission"]["busy"] is True
        assert response.headers["cache-control"] == "no-store"
        assert int(response.headers["content-length"]) == len(response.content)
        if state == "allowed":
            assert value["disclosure"]["state"] == "complete"
            assert value["usage"]["input_tokens"] == 99
        else:
            assert "PRIVATE_CANARY" not in response.text
            assert value["disclosure"]["state"] == "partial"
            assert "routing_evidence" in value["disclosure"]["unavailable_sections"]
            assert value["usage"]["input_tokens"] is None
            # A partial Monitor must never weaken the dedicated History boundary.
            assert client.get("/api/owner/history/phase-b").status_code == 423


def test_monitor_route_checks_paths_even_when_its_summary_has_no_decision_contract(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    from khipu import disclosure

    monkeypatch.setattr(monitoring, "admission_status", lambda: {"capacity": 1, "busy": False})
    monkeypatch.setattr(
        disclosure, "owner_request", lambda *args, **kwargs: {"states": {"decision": False}}
    )
    monkeypatch.setattr(monitoring, "recent", lambda limit: [])
    control = SimpleNamespace(
        state=lambda **kwargs: {
            "runs": [
                {
                    "id": "r",
                    "status": "running",
                    "stage": "listening",
                    "steps": [],
                    "options": {"source": {}},
                    "results": {},
                    "updated_at": "now",
                }
            ]
        }
    )
    programs = SimpleNamespace(state=lambda **kwargs: {"programs": []}, swarms=lambda **kwargs: [])
    chain = {
        "id": "c",
        "status": "complete",
        "origin": "control",
        "record_id": "akm_a",
        "decisions": [
            {
                "contract": "oida/routing-decision/v1",
                "id": "decision",
                "status": "complete",
                "decision": {"summary": "PRIVATE_CANARY"},
            }
        ],
    }
    situated = SimpleNamespace(state=lambda **kwargs: {"chains": [chain]})
    app = FastAPI()
    app.include_router(
        monitoring.build_router({"oida": "fake"}, lambda: control, lambda: programs, situated)
    )
    response = TestClient(app).get("/api/owner/monitoring/state")
    assert response.status_code == 200
    assert response.json()["disclosure"]["state"] == "partial"
    assert response.json()["runs"][0]["id"] == "r"
    assert "PRIVATE_CANARY" not in response.text


def _monitor_with_two_paths(monkeypatch, states, run_results=None):
    from types import SimpleNamespace

    from khipu import disclosure

    def proof(*args, **kwargs):
        if states is None:
            raise TimeoutError("PRIVATE_CANARY")
        return {"states": {i: states.get(i, False) for i in json.loads(kwargs["data"])["ids"]}}

    monkeypatch.setattr(monitoring, "admission_status", lambda: {"capacity": 1, "busy": False})
    monkeypatch.setattr(disclosure, "owner_request", proof)
    monkeypatch.setattr(monitoring, "recent", lambda limit: [])
    run = {
        "id": "r",
        "status": "complete",
        "stage": "done",
        "steps": [],
        "options": {"source": {}},
        "results": run_results or {},
        "updated_at": "now",
    }
    control = SimpleNamespace(state=lambda **kwargs: {"runs": [run]})
    programs = SimpleNamespace(state=lambda **kwargs: {"programs": []}, swarms=lambda **kwargs: [])

    def chain(identifier, decision, text, tokens):
        return {
            "id": identifier,
            "status": "complete",
            "origin": "control",
            "record_id": "akm_" + identifier,
            "decisions": [
                {
                    "contract": "oida/routing-decision/v1",
                    "id": decision,
                    "status": "complete",
                    "decision": {"summary": text},
                    "usage": {"input_tokens": tokens},
                }
            ],
        }

    chains = [
        chain("kept", "shown", "VISIBLE_SUMMARY", 7),
        chain("dropped", "withheld", "PRIVATE_CANARY", 1000),
    ]
    situated = SimpleNamespace(state=lambda **kwargs: {"chains": chains})
    app = FastAPI()
    app.include_router(
        monitoring.build_router({"oida": "fake"}, lambda: control, lambda: programs, situated)
    )
    return TestClient(app).get("/api/owner/monitoring/state")


def test_monitor_hides_only_the_paths_that_depend_on_a_withheld_decision(monkeypatch):
    # D-11 (29 Sept 2026): one withheld decision used to hide eight sections for every path.
    response = _monitor_with_two_paths(monkeypatch, {"shown": True, "withheld": False})
    assert response.status_code == 200
    value = response.json()
    assert value["disclosure"]["state"] == "partial"
    assert value["disclosure"]["withheld"] == {"decisions": 1, "paths": 1}
    assert value["disclosure"]["unavailable_sections"] == []
    assert [p["id"] for p in value["paths"]] == ["kept"]
    assert value["usage"]["input_tokens"] == 7
    assert "PRIVATE_CANARY" not in response.text
    assert "withheld" not in json.dumps(value["paths"])


def test_monitor_stays_all_or_nothing_when_a_withheld_decision_is_elsewhere_or_oida_is_away(
    monkeypatch,
):
    elsewhere = {
        "decision_ref": {
            "contract": "oida/routing-decision/v1",
            "id": "withheld",
            "summary": "PRIVATE_CANARY",
        }
    }
    for states, results in (({"shown": True, "withheld": False}, elsewhere), (None, None)):
        response = _monitor_with_two_paths(monkeypatch, states, results)
        value = response.json()
        assert value["disclosure"]["state"] == "partial"
        assert "routing_evidence" in value["disclosure"]["unavailable_sections"]
        assert value["paths"] == [] and value["usage"]["input_tokens"] is None
        assert "PRIVATE_CANARY" not in response.text
        assert value["runs"][0]["id"] == "r"
