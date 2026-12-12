import json
import sqlite3

import pytest

from khipu.control import RunService
from khipu.programs import ProgramService
from khipu.relay import RelayService, Shape
from khipu.sessions import SessionService
from khipu.station_feed import load_receipts


def session():
    return dict(
        id="test",
        order={"timing": {}},
        state="ended",
        started_epoch=1,
        ended_epoch=2,
        windows=0,
        sounds=0,
        moves=[],
        runs=[],
        cursor=0,
        marks=[],
    )


def test_long_session_restart_station_relay_and_rollback(tmp_path):
    control = RunService(tmp_path / "station" / "control", {}, None)
    svc = SessionService(control)
    value = session()
    for i in range(1, 2106):
        move = dict(
            move=i,
            record=f"r{i}",
            run=f"run{i}",
            at="2026-01-01T00:00:00Z",
            source=f"radio:{i}",
            status="complete",
            seconds=1,
            permission={"agent": True},
            label="private",
        )
        value.update(
            windows=i,
            sounds=i,
            cursor=i,
            runs=(value["runs"] + [move["run"]])[-64:],
            moves=(value["moves"] + [move])[-64:],
        )
        svc.save(value, move=move)
    svc = SessionService(control)
    assert svc.view(svc.get("test"))["moves"] == 2105
    first = svc.brief("test", after_move=0)["move_page"]
    assert first["next_after"] == 100 and first["items"][0]["permission"] == {"agent": True}
    assert "label" not in first["items"][0]
    last = svc.brief("test", after_move=2104)["move_page"]
    assert not last["has_more"] and last["items"][0]["run"] == "run2105"
    projected = load_receipts(tmp_path, []).listening_sessions[0]
    assert len(projected["moves"]) == len(projected["runs"]) == 2105
    assert projected["runs"][0] == "run1"
    relay = RelayService(tmp_path / "relay", tmp_path, None)
    assert Shape({"hand": {}}, relay._session("test")).sources["r1"] == "radio:1"
    with svc.db() as db:
        db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON sessions BEGIN SELECT RAISE(ABORT,'interrupted'); END"
        )
    value.update(cursor=2106, windows=2106)
    with pytest.raises(sqlite3.IntegrityError):
        svc._checkpoint(value, dict(move, move=2106))
    assert value["cursor"] == svc.get("test")["cursor"] == 2105
    assert not svc.brief("test", after_move=2105)["move_page"]["items"]


def test_old_partial_move_is_honest(tmp_path):
    control = RunService(tmp_path, {}, None)
    svc = SessionService(control)
    value = dict(
        session(),
        windows=2,
        runs=["run1", "run2"],
        moves=[dict(move=2, source="radio:2", at="then", status="complete")],
    )
    svc.save(value)
    with svc.db() as db:
        db.execute("DROP TABLE session_moves")
        db.execute("INSERT INTO session_records VALUES ('test',1,'r1','radio:1','complete')")
    rows = SessionService(control).brief("test", after_move=0)["move_page"]["items"]
    assert rows[0]["legacy_partial"] and rows[0]["run"] == "run1" and "at" not in rows[0]
    assert rows[1]["at"] == "then"


def test_readers_never_reserve_writer_and_summary_tracks_legacy_update(tmp_path):
    control = RunService(tmp_path, {}, None)
    programs = ProgramService(control)
    run = dict(id="run", status="complete", results={"private": "x" * 90000})
    control.save(run)
    with control.db(), programs.db():
        assert control.state(summary=True)["runs"][0]["results"] == {}
        assert programs.state(summary=True)["programs"] == []
        assert control.index()[0]["status"] == "complete"
        with control.read_db() as db, pytest.raises(sqlite3.OperationalError):
            db.execute("DELETE FROM runs")
    with control.db() as db:
        db.execute("UPDATE runs SET payload=?", (json.dumps(dict(run, status="failed")),))
    assert control.state(summary=True)["runs"][0]["status"] == "failed"
    assert control.index()[0]["status"] == "failed"


def test_execution_and_snapshot_revisions_reject_mixed_pages(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu.history import build_router

    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path))
    control = RunService(tmp_path / "control", {}, None)
    programs = ProgramService(control)
    for i in range(3):
        control.save(dict(id=str(i), created_at=str(i), status="complete", results={}))
    app = FastAPI()
    app.include_router(build_router({}, lambda: control, lambda: programs))
    client = TestClient(app)
    base = "/api/owner/history"
    first = client.get(base + "/executions?limit=1").json()
    params = dict(offset=1, limit=1, revision=first["revision"])
    second = client.get(base + "/executions", params=params)
    assert second.json()["executions"][0]["id"] == "1"
    control.save(dict(id="4", created_at="4", status="complete", results={}))
    assert client.get(base + "/executions", params=params).status_code == 409
    root = tmp_path / "history"
    root.mkdir()
    with sqlite3.connect(root / "snapshots.sqlite3") as db:
        db.execute(
            "CREATE TABLE snapshots(id TEXT PRIMARY KEY,captured_at TEXT,count INTEGER,payload TEXT)"
        )
        db.executemany(
            "INSERT INTO snapshots VALUES (?,'same',1,'{}')", [(f"{i:03d}",) for i in range(108)]
        )
        db.commit()
        first = client.get(base).json()
        assert first["has_more"] and len(first["snapshots"]) == 100
        older = dict(offset=100, revision=first["revision"])
        assert len(client.get(base, params=older).json()["snapshots"]) == 8
        db.execute("INSERT INTO snapshots VALUES ('108','now',1,'{}')")
        db.commit()
        assert client.get(base, params=older).status_code == 409
    db.close()


def test_library_pagination_drift_revalidation_and_owner_scope(monkeypatch):
    from fastapi import HTTPException

    from khipu.library_pages import library_inventory

    owner = "test-library"
    paths = []

    def fetch(path):
        paths.append(path)
        if "known_revision" in path:
            return dict(unchanged=True, revision="one")
        offset = int("offset=1" in path)
        return dict(items=[{"sound_id": str(offset)}], offset=offset, total_count=2, revision="one")

    first = library_inventory(fetch, owner)
    first["items"].reverse()
    assert len(paths) == 2 and "revision=one" in paths[-1]
    assert library_inventory(fetch, owner)["items"][0]["sound_id"] == "0"
    assert "known_revision=one" in paths[-1]
    monkeypatch.setenv("LISTENINGSTACK_WORKSPACE_GENERATION", "other")

    def drift(path):
        result = fetch(path)
        if "offset=" in path:
            result["revision"] = "two"
        return result

    with pytest.raises(HTTPException) as error:
        library_inventory(drift, owner)
    assert error.value.status_code == 409
