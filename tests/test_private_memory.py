from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu import memory
from khipu.server import create_app


def test_private_memory_is_owner_only():
    assert TestClient(create_app()).get("/api/owner/memory").status_code == 404
    assert TestClient(create_app(public_only=True)).get("/api/owner/memory").status_code == 404
    with pytest.raises(ValueError):
        create_app(public_only=True, owner_urls={"akousmata": "http://127.0.0.1:5190"})


def test_memory_uses_canonical_owner_cards_and_records(monkeypatch):
    calls = []
    record = dict(
        akousma_id="akm_one",
        auditum=dict(contract="earworm/auditum/v2", listenings=[dict(listening_id="one")]),
    )

    def send(origin, path, **kwargs):
        calls.append((path, kwargs))
        if path == "/reasoning/workspace/routing/archive/visibility":
            assert kwargs["data"] == b'{"ids": ["akm_one"]}'
            return {"states": {"akm_one": "available"}}
        if path.startswith("/reasoning/workspace/routing/archive/"):
            identifier = path.rsplit("/", 1)[-1]
            return {"record": {**record, "akousma_id": identifier}, "view": {"state": "available"}}
        return (
            dict(records=[dict(akousma_id="akm_one")])
            if "?" in path
            else dict(record=record, card=dict(summary="Existing listening"))
        )

    monkeypatch.setattr(memory, "owner_request", send)
    c = TestClient(
        create_app(
            owner_urls={"akousmata": "http://127.0.0.1:5190", "oida": "http://127.0.0.1:8865"}
        )
    )
    assert c.get("/api/owner/memory?text=radio%20listen").json()["visibility"] == "private"
    params = parse_qs(urlsplit(calls[0][0]).query)
    assert params == dict(
        app_filter=["oida"],
        accountable=["true"],
        text=["radio listen"],
        limit=["26"],
        offset=["0"],
        oldest_first=["false"],
    )
    assert [path for path, _ in calls if path.endswith("/visibility")] == [
        "/reasoning/workspace/routing/archive/visibility"
    ]
    detail = c.get("/api/owner/memory/akm_one").json()
    assert detail["record"] == record
    assert calls[-1][0] == "/reasoning/workspace/routing/archive/akm_one"
    assert c.get("/api/owner/memory/ak%3Aobservation-one").status_code == 200
    assert calls[-1][0] == "/reasoning/workspace/routing/archive/ak:observation-one"
    assert c.get("/api/owner/memory?limit=1000").status_code == 422
    assert c.get("/api/owner/memory/bad.id").status_code == 400
    assert all("/public/" not in path for path, _ in calls)


def test_auditum_stack_rechecks_parent_visibility_and_forgetting(monkeypatch):
    record = {
        "akousma_id": "akm_child",
        "auditum": {
            "contract": "earworm/auditum/v2",
            "listenings": [
                {
                    "listening_id": "pass_one",
                    "listener_id": "oida:instruct",
                    "route": ["signal-health", "spectral-cartographer"],
                }
            ],
        },
        "lineage": {
            "parent_akousma_ids": ["akm_ok", "akm_forgot", "akm_withheld"],
            "relations": [{"type": "echoes", "target_akousma_id": "akm_relation"}],
        },
    }

    def send(origin, path, **kwargs):
        if path == "/reasoning/workspace/routing/archive/akm_child":
            return {
                "record": record,
                "view": {
                    "contract": "earworm/auditum-view/v1",
                    "state": "available",
                    "references": [
                        {"record_ref": "akm_ok", "state": "available"},
                        {"record_ref": "akm_forgot", "state": "forgotten"},
                        {"record_ref": "akm_withheld", "state": "withheld"},
                        {"record_ref": "akm_relation", "state": "available"},
                    ],
                },
            }
        if path == "/api/records/akm_child":
            return {"record": record}
        if path == "/api/records/akm_ok":
            return {"record": {"akousma_id": "akm_ok"}}
        if path == "/api/records/akm_forgot":
            raise HTTPException(404, "not found")
        if path == "/api/records/akm_withheld":
            raise HTTPException(423, "withheld")
        if path == "/api/records/akm_relation":
            return {"record": {"akousma_id": "akm_relation"}}
        if path == "/api/forgetting-receipts?akousma_id=akm_forgot":
            return {"total": 1, "receipts": [{}]}
        raise AssertionError(path)

    monkeypatch.setattr(memory, "owner_request", send)
    c = TestClient(
        create_app(
            owner_urls={"akousmata": "http://127.0.0.1:5190", "oida": "http://127.0.0.1:8865"}
        )
    )
    stack = c.get("/api/owner/memory/akm_child/stack").json()
    assert stack["layers"][0]["attributed_to"] == "oida:instruct"
    assert stack["layers"][0]["route"] == "signal-health · spectral-cartographer"
    assert stack["lineage"]["parent_status"] == [
        {"id": "akm_ok", "state": "available"},
        {"id": "akm_forgot", "state": "forgotten"},
        {"id": "akm_withheld", "state": "withheld"},
    ]
    assert stack["lineage"]["references"][-1] == {
        "id": "akm_relation",
        "relation": "echoes",
        "state": "available",
    }


def test_memory_pages_and_filters_before_display(monkeypatch):
    calls = []

    def send(origin, path, **kwargs):
        calls.append(parse_qs(urlsplit(path).query))
        if path == "/reasoning/workspace/routing/archive/visibility":
            import json

            ids = json.loads(kwargs["data"])["ids"]
            return {"states": {identifier: "available" for identifier in ids}}
        if path.startswith("/reasoning/workspace/routing/archive/"):
            return {
                "record": {"akousma_id": path.rsplit("/", 1)[-1]},
                "view": {"state": "available"},
            }
        return {"records": [{"akousma_id": str(i)} for i in range(26)]}

    monkeypatch.setattr(memory, "owner_request", send)
    c = TestClient(
        create_app(
            owner_urls={"akousmata": "http://127.0.0.1:5190", "oida": "http://127.0.0.1:8865"}
        )
    )
    r = c.get(
        "/api/owner/memory?offset=25&oldest_first=true&source_type=recorded&listener_type=agent&since=2026-09-01&until=2026-09-30"
    ).json()
    assert len(r["records"]) == 25 and r["has_more"]
    assert calls[0]["offset"] == ["25"] and calls[0]["oldest_first"] == ["true"]
    assert calls[0]["source_type"] == ["recorded"] and calls[0]["listener_type"] == ["agent"]
    assert calls[0]["since"] == ["2026-09-01"] and calls[0]["until"] == ["2026-09-30"]
    assert c.get("/api/owner/memory?offset=-1").status_code == 422


def test_memory_list_and_detail_recheck_current_archive_policy(monkeypatch):
    def send(origin, path, **kwargs):
        if path.startswith("/api/records?"):
            return {"records": [{"akousma_id": "akm_visible"}, {"akousma_id": "akm_withheld"}]}
        if path == "/reasoning/workspace/routing/archive/visibility":
            assert kwargs["data"] == b'{"ids": ["akm_visible", "akm_withheld"]}'
            return {"states": {"akm_visible": "available", "akm_withheld": "withheld"}}
        if path.startswith("/reasoning/workspace/routing/archive/"):
            identifier = path.rsplit("/", 1)[-1]
            return {
                "record": {"akousma_id": identifier, "auditum": {"listenings": []}}
                if identifier == "akm_visible"
                else None,
                "view": {"state": "available" if identifier == "akm_visible" else "withheld"},
            }
        raise AssertionError(path)

    monkeypatch.setattr(memory, "owner_request", send)
    client = TestClient(
        create_app(
            owner_urls={"akousmata": "http://127.0.0.1:5190", "oida": "http://127.0.0.1:8865"}
        )
    )
    assert [row["akousma_id"] for row in client.get("/api/owner/memory").json()["records"]] == [
        "akm_visible"
    ]
    assert client.get("/api/owner/memory/akm_withheld").status_code == 423
    assert client.get("/api/owner/memory/akm_visible").status_code == 200


def test_memory_replay_uses_only_explicit_library_lineage(monkeypatch):
    def send(origin, path, **kwargs):
        if path.startswith("/reasoning/workspace/routing/archive/"):
            return {
                "record": {"akousma_id": "akm_one", "auditum": {"listenings": []}},
                "view": {"state": "available"},
            }
        if path == "/workspace/library/by-memory/akm_one":
            assert kwargs["response_limit"] == 16 * 1024
            return {
                "items": [
                    {
                        "key": "a" * 64,
                        "title": "Same title is not enough",
                        "memory_ids": ["akm_other"],
                    },
                    {
                        "key": "b" * 64,
                        "title": "Explicit retained clip",
                        "memory_ids": ["akm_one"],
                    },
                ]
            }
        return {
            "record": {"akousma_id": "akm_one", "auditum": {"listenings": []}},
            "card": {"summary": "Account"},
        }

    monkeypatch.setattr(memory, "owner_request", send)
    c = TestClient(
        create_app(
            owner_urls={
                "akousmata": "http://127.0.0.1:5190",
                "germ": "http://127.0.0.1:5191",
                "oida": "http://127.0.0.1:8865",
            }
        )
    )
    replay = c.get("/api/owner/memory/akm_one").json()["replay"]
    assert replay == {
        "state": "retained",
        "key": "b" * 64,
        "title": "Explicit retained clip",
        "basis": "explicit GERM memory_ids lineage",
    }
    assert (
        memory.linked_replay([{"key": "c" * 64, "title": "Account", "memory_ids": []}], "akm_one")[
            "state"
        ]
        == "not_retained"
    )


@pytest.mark.parametrize(
    "items",
    [
        None,
        {},
        [None],
        [{"key": "a" * 64, "memory_ids": "akm_one_extra"}],
        [{"key": "a" * 64, "memory_ids": {"akm_one": True}}],
        [{"key": "a" * 64, "memory_ids": [None]}],
    ],
)
def test_malformed_replay_does_not_claim_retention_or_break_record(monkeypatch, items):
    assert memory.linked_replay(items, "akm_one")["state"] == "unavailable"

    def send(origin, path, **kwargs):
        if path.startswith("/reasoning/workspace/routing/archive/"):
            return {
                "record": {"akousma_id": "akm_one", "auditum": {"listenings": []}},
                "view": {"state": "available"},
            }
        if path.startswith("/workspace/library/by-memory/"):
            return {"items": items}
        assert not path.startswith("/workspace/library")
        return {"record": {"auditum": {"listenings": []}}, "card": {}}

    monkeypatch.setattr(memory, "owner_request", send)
    client = TestClient(
        create_app(
            owner_urls={
                "germ": "http://127.0.0.1:5191",
                "akousmata": "http://127.0.0.1:5190",
                "oida": "http://127.0.0.1:8865",
            }
        )
    )
    response = client.get("/api/owner/memory/akm_one")
    assert response.status_code == 200
    assert response.json()["replay"]["state"] == "unavailable"


def test_old_germ_is_explicitly_unavailable_without_full_library_fallback(monkeypatch):
    from fastapi import HTTPException

    calls = []

    def send(origin, path, **kwargs):
        calls.append(path)
        if path.startswith("/reasoning/workspace/routing/archive/"):
            return {
                "record": {"akousma_id": "akm_one", "auditum": {"listenings": []}},
                "view": {"state": "available"},
            }
        if path.startswith("/workspace/"):
            raise HTTPException(404, "Replay lookup not supported by this GERM")
        return {"record": {"auditum": {"listenings": []}}, "card": {}}

    monkeypatch.setattr(memory, "owner_request", send)
    client = TestClient(
        create_app(
            owner_urls={
                "germ": "http://127.0.0.1:5191",
                "akousmata": "http://127.0.0.1:5190",
                "oida": "http://127.0.0.1:8865",
            }
        )
    )
    assert client.get("/api/owner/memory/akm_one").json()["replay"]["state"] == "unavailable"
    assert "/workspace/library" not in calls


def test_export_download_reuses_owner_archive_and_checks_location(monkeypatch, tmp_path):
    import hashlib

    root = tmp_path / "exports"
    root.mkdir()
    archive = root / ("bundle-" + "a" * 24 + ".zip")
    archive.write_bytes(b"fixture archive")
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path))
    calls = []

    def send(origin, path, **kwargs):
        calls.append(path)
        return {"archive": str(archive), "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}

    monkeypatch.setattr(memory, "owner_request", send)
    c = TestClient(create_app(owner_urls={"akousmata": "http://127.0.0.1:5190"}))
    r = c.post("/api/owner/memory/export", json={"record_ids": ["akm_one"]})
    assert r.status_code == 200 and r.content == b"fixture archive"
    assert r.headers["content-type"] == "application/zip"
    assert calls == ["/api/bundles/export"]
    assert c.post("/api/owner/memory/export", json={"record_ids": []}).status_code == 400
    assert (
        c.post(
            "/api/owner/memory/export",
            json={"record_ids": ["akm_one"]},
            headers={"Origin": "https://other.test"},
        ).status_code
        == 403
    )
    archive = tmp_path / "private.zip"
    archive.write_bytes(b"private")
    assert c.post("/api/owner/memory/export", json={"record_ids": ["akm_one"]}).status_code == 502
