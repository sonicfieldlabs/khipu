import json

import pytest
from conftest import serves_by_memory
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu import covenant, history, reasoning
from khipu.discovery import DiscoveryOptions, DiscoveryService
from khipu.server import create_app

OWNERS = {
    "oida": "http://127.0.0.1:5191",
    "akousmata": "http://127.0.0.1:5190",
    "germ": "http://127.0.0.1:5192",
}


def test_covenant_revision_private_and_same_origin(monkeypatch):
    calls = []

    def owner(origin, path, **kwargs):
        calls.append((path, kwargs))
        if kwargs.get("data") and json.loads(kwargs["data"])["expected_sha256"] == "stale":
            raise HTTPException(409, "Reload current revision")
        return {"text": "orientation", "sha256": "a" * 64}

    monkeypatch.setattr(covenant, "owner_request", owner)
    c = TestClient(create_app(owner_urls=OWNERS))
    assert c.get("/api/owner/covenant").json()["text"] == "orientation"
    assert (
        c.put("/api/owner/covenant", json={"text": "next", "expected_sha256": "a" * 64}).status_code
        == 200
    )
    assert calls[-1][0] == "/listening" and calls[-1][1]["method"] == "PUT"
    assert (
        c.put("/api/owner/covenant", json={"text": "next", "expected_sha256": "stale"}).status_code
        == 409
    )
    assert c.put("/api/owner/covenant", json={"text": "next"}).status_code == 400
    n = len(calls)
    assert (
        c.put("/api/owner/covenant", headers={"origin": "https://evil.test"}, json={}).status_code
        == 403
    )
    assert len(calls) == n
    assert TestClient(create_app(public_only=True)).get("/api/owner/covenant").status_code == 404


def test_lineage_never_infers_sibling_influence():
    def sound(id, parents=(), memory=()):
        return {"sound_id": id, "parents": list(parents), "memory_ids": list(memory)}

    items = [
        sound("source"),
        sound("recording", ["source"], ["akm_one"]),
        sound("generation", ["recording"]),
        sound("sibling", ["source"]),
        sound("unrelated"),
    ]
    related = history.related_sounds("akm_one", items)
    assert {s["sound_id"] for s in related} == {"source", "recording", "generation"}
    assert history.related_sounds("missing", items) == []


def test_snapshot_is_immutable_and_available_without_owners(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    card = {"akousma_id": "akm_one", "summary": "original"}

    @serves_by_memory
    def owner(origin, path, **kwargs):
        if path.startswith("/api/records?"):
            return {"records": [dict(card)]}
        if path == "/workspace/library":
            return {"items": []}
        return {
            "record": {
                "akousma_id": "akm_one",
                "summary": card["summary"],
                "auditum": {"listenings": []},
            }
        }

    monkeypatch.setattr(history, "owner_request", owner)
    c = TestClient(create_app(owner_urls=OWNERS))
    first = c.post("/api/owner/history").json()
    card["summary"] = "later"
    second = c.post("/api/owner/history").json()
    assert first["id"] != second["id"]

    def unavailable(*a, **kw):
        raise HTTPException(503, "offline")

    monkeypatch.setattr(history, "owner_request", unavailable)
    assert (
        c.get("/api/owner/history/" + first["id"]).json()["chains"][0]["record"]["summary"]
        == "original"
    )
    assert len(c.get("/api/owner/history").json()["snapshots"]) == 2
    assert c.post("/api/owner/history").status_code == 503
    assert len(c.get("/api/owner/history").json()["snapshots"]) == 2
    assert c.post("/api/owner/history", headers={"origin": "https://evil.test"}).status_code == 403
    assert TestClient(create_app(public_only=True)).get("/api/owner/history").status_code == 404


def test_app_retires_chat_and_automatic_routes(monkeypatch):
    calls = []
    monkeypatch.setattr(
        reasoning,
        "owner_request",
        lambda *a, **kw: calls.append(json.loads(kw["data"])) or {},
    )
    c = TestClient(create_app(owner_urls=OWNERS))
    for op in ["ask", "automatic"]:
        assert (
            c.post(
                "/api/owner/reasoning/" + op,
                json={"scope": {"wiki": True, "memories": False, "web": True}},
            ).status_code
            == 404
        )
        assert not calls


def test_discovery_random_start_never_reads_memory_or_wiki(tmp_path, monkeypatch):
    service = DiscoveryService(tmp_path, {}, lambda *a: None)

    def forbidden(*a, **kw):
        pytest.fail("No owner memory/wiki calls allowed")

    monkeypatch.setattr(service, "call", forbidden)
    monkeypatch.setattr("khipu.discovery.random.choice", lambda choices: "birdsong")
    run = {
        "options": DiscoveryOptions(memory=False, wiki=True).model_dump(),
        "seeds": [],
        "candidates": [],
        "seen_queries": [],
    }
    service.seed(run)
    assert service.query(run) == "birdsong"
    assert run["seeds"] == []
