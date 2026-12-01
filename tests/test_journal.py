import akousma
from akousmata_app import publication
from fastapi.testclient import TestClient

from khipu.server import create_app


def add(store, summary="Approved"):
    record = akousma.new_akousma(
        audio={"asset_id": "fixture", "uri": "file:///PRIVATE_CANARY.wav"},
        originating_app="fixture",
        summary=summary,
    )
    record["provenance"]["consent_status"] = "owned"
    store.put(record)
    publication.grant(store, record["akousma_id"], ["summary"])
    return record


def test_journal_restart_retry_snapshot_reconnect_and_policy_reset(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path))
    store = akousma.AkousmataStore(tmp_path)
    first = add(store)
    add(store, "Second")
    with TestClient(create_app(with_store=True)) as client:
        page = client.get("/api/public/snapshot?limit=1").json()
        assert page["has_more"] and page["high_water_offset"] == 2
        assert "PRIVATE_CANARY" not in str(page)
        cursor = dict(epoch=page["epoch"], after=page["offset"], at=page["high_water_offset"])
        second = client.get("/api/public/snapshot", params=cursor).json()
        assert len(second["entries"]) == 1
        assert client.get("/api/public/snapshot", params=cursor).json() == second
        add(store, "Added later")
        assert client.get("/api/public/snapshot", params=cursor).json() == second
    with TestClient(create_app(with_store=True)) as client:
        replay = client.get(
            "/api/public/journal", params={"epoch": page["epoch"], "after": 2}
        ).json()
        assert len(replay["entries"]) == 1 and replay["offset"] == 3
        assert (
            client.get(
                "/api/public/journal", params={"epoch": page["epoch"], "after": 99}
            ).status_code
            == 409
        )
        assert client.get("/api/public/journal?after=1").status_code == 409
        publication.revoke(store, first["akousma_id"])
        response = client.get("/api/public/journal", params={"epoch": page["epoch"], "after": 0})
        assert response.status_code == 409 and first["akousma_id"] not in response.text
        fresh = client.get("/api/public/snapshot").json()
        assert fresh["epoch"] != page["epoch"] and len(fresh["entries"]) == 2
        assert first["akousma_id"] not in str(fresh)
        assert client.get("/api/public/journal").headers["cache-control"] == "no-store"
        # Source edits invalidate grants even without an explicit revoke call.
        item = fresh["entries"][0]["record"]
        record = store.get(item["akousma_id"])
        record["summary"] = "Unapproved change"
        store.put(record)
        assert (
            client.get("/api/public/journal", params={"epoch": fresh["epoch"]}).status_code == 409
        )
        assert "Unapproved change" not in client.get("/api/public/snapshot").text
    store.close()


def test_concurrent_reads_and_missing_offset_force_safe_reset(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from khipu.journal import PublicJournal, ResetRequired

    store = akousma.AkousmataStore(tmp_path)
    for i in range(3):
        add(store, str(i))
    journal = PublicJournal(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages = list(pool.map(lambda _: journal.read(), range(8)))
    assert all(page == pages[0] for page in pages)
    store.conn.execute("DELETE FROM listeningstackweb_journal WHERE offset=2")
    store.conn.commit()
    with pytest.raises(ResetRequired):
        journal.read(epoch=pages[0]["epoch"], after=1)
    fresh = journal.read()
    assert [e["offset"] for e in fresh["entries"]] == [1, 2, 3]
    store.close()


def test_empty_journal_and_public_only_exposes_no_owner_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path))
    with TestClient(create_app(with_store=True, public_only=True)) as client:
        response = client.get("/api/public/journal")
        assert response.status_code == 200 and response.json()["entries"] == []
        for route in (
            "/api/operations/one/cancel",
            "/api/public/journal",
            "/api/owner/journal",
        ):
            assert client.post(route).status_code in (404, 405)
