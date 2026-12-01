"""Paging retains revision and disclosure boundaries without eager graph expansion."""

from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu.history import build_router
from khipu.response_disclosure import OwnerJSONResponse


def client(program, monkeypatch=None):
    calls = []

    def run(identifier):
        calls.append(identifier)
        if identifier == "gone":
            raise HTTPException(404, "gone")
        return {"id": identifier, "status": "complete", "results": {}, "steps": list(range(100))}

    programs = SimpleNamespace(
        get=lambda _: program, swarm=lambda _: {"id": "swarm", "agents": [program]}
    )
    app = FastAPI(default_response_class=OwnerJSONResponse)
    app.state.disclosure_origins = {"oida": "http://127.0.0.1:1"}
    if monkeypatch:
        monkeypatch.setattr("khipu.disclosure.owner_request", lambda *a, **k: {"states": {}})
    app.include_router(
        build_router(
            {},
            lambda: SimpleNamespace(get=run),
            lambda: programs,
            None,
            lambda: SimpleNamespace(get=lambda _: program),
        )
    )
    return TestClient(app), calls


def test_discovery_only_continuation_and_lazy_paths():
    discoveries = [
        {
            "id": f"d{i}",
            "options": {},
            "candidates": [{"id": str(n), "reasoning_chain_id": f"p{n}"} for n in range(500)],
        }
        for i in range(40)
    ]
    c, calls = client({"id": "p", "run_ids": [], "discoveries": discoveries})
    first = c.get("/api/owner/history/executions/swarm/s?child_limit=3").json()
    assert first["child_count"] == 40 and first["has_more_children"]
    assert len(first["discoveries"]) == 3 and not first["paths"] and not calls
    assert first["discoveries"][0]["candidates"] == []
    assert first["discoveries"][0]["candidate_count"] == 500
    assert len(str(first)) < 10000
    final = c.get(
        f"/api/owner/history/executions/swarm/s?child_limit=3&child_offset=39&revision={first['revision']}"
    ).json()
    assert len(final["discoveries"]) == 1 and not final["has_more_children"]


def test_mixed_stream_does_not_skip_discoveries_or_missing_children():
    program = {"id": "p", "run_ids": ["a", "gone"], "discoveries": [{"id": "d", "candidates": []}]}
    c, calls = client(program)
    first = c.get("/api/owner/history/executions/loop/p?child_limit=2").json()
    assert calls == ["a", "gone"] and first["child_count"] == 3
    assert first["unavailable_children"] == [{"kind": "run", "id": "gone", "state": "unavailable"}]
    assert first["runs"][0]["steps"] == []
    second = c.get(
        f"/api/owner/history/executions/loop/p?child_limit=2&child_offset=2&revision={first['revision']}"
    ).json()
    assert [d["id"] for d in second["discoveries"]] == ["d"]
    program["run_ids"].append("new")
    assert (
        c.get(
            f"/api/owner/history/executions/loop/p?child_offset=2&revision={first['revision']}"
        ).status_code
        == 409
    )


def test_nested_collection_pages_are_explicit_and_revision_bound():
    program = {
        "id": "d",
        "options": {},
        "candidates": [{"id": str(i), "evidence": list(range(200))} for i in range(40)],
    }
    c, _ = client(program)
    first = c.get("/api/owner/history/executions/discovery/d?child_limit=2").json()
    assert len(first["discoveries"][0]["candidates"]) == 2
    assert first["discoveries"][0]["candidates"][0]["evidence"] == []
    nested = c.get(
        f"/api/owner/history/executions/discovery/d?collection=/candidates/0/evidence&child_limit=2&child_offset=2&revision={first['revision']}"
    ).json()
    assert nested["collection_items"] == [2, 3]
    assert nested["page"]["count"] == 200 and nested["page"]["has_more"]
    assert c.get("/api/owner/history/executions/discovery/d?collection=/missing").status_code == 404


def test_off_page_permission_dependency_is_still_checked(monkeypatch):
    program = {
        "id": "p",
        "run_ids": [],
        "discoveries": [],
        "events": [
            {"contract": "oida/routing-decision/v1", "id": "revoked", "text": "PRIVATE_CANARY"}
        ],
        "stopping_reason": "DERIVED_CANARY",
    }
    c, _ = client(program, monkeypatch)
    response = c.get("/api/owner/history/executions/loop/p")
    assert response.status_code == 423
    assert "CANARY" not in response.text


def test_oversized_scalar_refused_without_truncating_evidence():
    c, _ = client({"id": "d", "candidates": [{"id": "huge", "text": "x" * (1024 * 1024)}]})
    assert c.get("/api/owner/history/executions/discovery/d?child_limit=1").status_code == 413


def test_stored_graph_read_refuses_oversize_and_never_creates_missing_store(tmp_path):
    import sqlite3

    import pytest

    from khipu.history_graph import stored_file

    path = tmp_path / "control.sqlite3"
    with pytest.raises(HTTPException) as error:
        stored_file(path, "runs", "large")
    assert error.value.status_code == 404 and not path.exists()
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE runs (id TEXT PRIMARY KEY, payload TEXT)")
        db.execute(
            "INSERT INTO runs VALUES ('large', ?)", ('{"text":"' + "x" * (9 * 1024 * 1024) + '"}',)
        )
    with pytest.raises(HTTPException) as error:
        stored_file(path, "runs", "large")
    assert error.value.status_code == 413
