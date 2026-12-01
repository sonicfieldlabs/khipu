"""History includes all execution families without reading full runs for its index."""

import json
from datetime import datetime
from pathlib import Path

from conftest import options
from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu.discovery import DiscoveryOptions, DiscoveryService
from khipu.history import build_router
from khipu.programs import ProgramService
from khipu.scheduling import ScheduleStore
from khipu.situated import SituatedRunner


def test_discovery_history_search_pagination_and_detail(service, tmp_path):  # noqa: F811
    control, _, _, _ = service
    programs = ProgramService(control)
    situated = SituatedRunner({}, None, tmp_path / "attention")
    discovery = DiscoveryService(tmp_path / "discovery", {}, None)
    for i in range(65):
        discovery.save(
            dict(
                id=f"{i:032x}",
                created_at=f"2026-09-09T00:{i:02d}:00Z",
                status="complete",
                completed=1,
                candidates=[],
                options=DiscoveryOptions(direction=f"Archive {i}").model_dump(),
            )
        )
    app = FastAPI()
    app.include_router(
        build_router({}, lambda: control, lambda: programs, situated, lambda: discovery)
    )
    c = TestClient(app)
    first = c.get("/api/owner/history/executions?limit=50&kind=discovery").json()
    assert len(first["executions"]) == 50 and first["has_more"]
    second = c.get("/api/owner/history/executions?limit=50&offset=50&kind=discovery").json()
    assert len(second["executions"]) == 15 and not second["has_more"]
    assert not {r["id"] for r in first["executions"]} & {r["id"] for r in second["executions"]}
    result = c.get("/api/owner/history/executions?text=Archive+12").json()
    assert len(result["executions"]) == 1
    identifier = result["executions"][0]["id"]
    detail = c.get(f"/api/owner/history/executions/discovery/{identifier}")
    assert (
        detail.status_code == 200
        and detail.json()["discoveries"][0]["options"]["direction"] == "Archive 12"
    )
    assert c.get("/api/owner/history/executions?limit=201").status_code == 422


def test_summary_omits_heavy_evidence_but_detail_retains_it(service):  # noqa: F811
    control, _, _, _ = service
    control.save(
        dict(
            id="retained",
            created_at="now",
            options=options().model_dump(),
            status="complete",
            results=dict(
                record_id="akm_test",
                reasoning_chain={"evidence": "full evidence"},
                sounds=[{"key": "audio"}],
            ),
        )
    )
    assert "reasoning_chain" not in control.state(summary=True)["runs"][0]["results"]
    assert control.get("retained")["results"]["reasoning_chain"]["evidence"] == "full evidence"


def test_unified_index_has_seven_namespaced_kinds_and_stable_ties(tmp_path):
    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def index(self, *, limit, text, kind):
            rows = [r for r in self.rows if kind == "all" or r["kind"] == kind]
            rows = [r for r in rows if text.casefold() in (r["title"] + r["id"]).casefold()]
            return rows[:limit]

    stamp = "2026-09-13T12:00:00+00:00"
    control = Rows(
        [
            dict(
                id="same",
                key="run:same",
                kind="run",
                title="Run",
                status="complete",
                created_at=stamp,
                count=1,
            )
        ]
    )
    programs = Rows(
        [
            dict(
                id="same",
                key="loop:same",
                kind="loop",
                title="Loop",
                status="complete",
                created_at=stamp,
                count=1,
            ),
            dict(
                id="chain",
                key="chain:chain",
                kind="chain",
                title="Chain",
                status="complete",
                created_at=stamp,
                count=1,
            ),
            dict(
                id="swarm",
                key="swarm:swarm",
                kind="swarm",
                title="Swarm",
                status="complete",
                created_at=stamp,
                count=1,
            ),
        ]
    )
    attention = Rows(
        [
            dict(
                id="path",
                key="attention:path",
                kind="attention",
                title="Attention",
                status="complete",
                created_at=stamp,
                count=1,
            )
        ]
    )
    discovery = Rows(
        [
            dict(
                id="find",
                key="discovery:find",
                kind="discovery",
                title="Discovery",
                status="complete",
                created_at=stamp,
                count=1,
            )
        ]
    )
    schedule = Rows(
        [
            dict(
                id="entry~0x1p+0",
                key="schedule:entry~0x1p+0",
                kind="schedule",
                title="Receipt",
                status="dispatched",
                created_at=stamp,
                count=0,
            )
        ]
    )
    app = FastAPI()
    app.include_router(
        build_router(
            {},
            lambda: control,
            lambda: programs,
            attention,
            lambda: discovery,
            lambda: schedule,
        )
    )
    payload = TestClient(app).get("/api/owner/history/executions?limit=20").json()
    assert {row["kind"] for row in payload["executions"]} == {
        "run",
        "chain",
        "loop",
        "swarm",
        "discovery",
        "attention",
        "schedule",
    }
    assert [row["key"] for row in payload["executions"]] == sorted(
        [row["key"] for row in payload["executions"]], reverse=True
    )
    assert len({row["key"] for row in payload["executions"]}) == 7


def test_history_index_read_does_not_create_snapshot_store(monkeypatch, tmp_path):
    configured = tmp_path / "akousmata" / "records.sqlite3"
    monkeypatch.setenv("AKOUSMATA_PATH", str(configured))
    app = FastAPI()
    app.include_router(build_router({}))
    response = TestClient(app).get("/api/owner/history")
    assert response.json() == {"snapshots": [], "storage_state": "missing"}
    assert not (tmp_path / "akousmata" / "history").exists()


def test_execution_index_reports_partial_reader_failure():
    class Broken:
        def index(self, **_):
            raise OSError("temporarily unavailable")

    class Available:
        def index(self, **_):
            return [
                dict(
                    id="kept",
                    key="run:kept",
                    kind="run",
                    title="Retained run",
                    status="complete",
                    created_at="2026-09-13T00:00:00Z",
                    count=1,
                )
            ]

    app = FastAPI()
    app.include_router(build_router({}, lambda: Available(), lambda: Broken(), None))
    result = TestClient(app).get("/api/owner/history/executions").json()
    assert [row["key"] for row in result["executions"]] == ["run:kept"]
    assert result["partial"][0]["source"] == "programs"


def test_schedule_receipt_identity_uses_occurrence_and_links_execution(tmp_path):
    clock = [datetime.fromisoformat("2026-09-13T12:00:00+00:00").timestamp()]
    store = ScheduleStore(tmp_path, lambda: clock[0])
    saved = store.save_snapshot(
        "Daily", {"target": "quick", "options": {"source": {"kind": "library", "ref": "a" * 64}}}
    )
    entry = store.add_entry(
        dict(
            name="Daily listening",
            snapshot_id=saved["id"],
            snapshot_hash=saved["sha256"],
            revision=1,
            target="quick",
            schedule={"kind": "daily", "time": "07:01"},
            timezone="America/Bogota",
            window_seconds=60,
            enabled=True,
        )
    )
    clock[0] += 60
    first = store.claim_due(False)[0]
    store.settle(first, "dispatched", execution_id="run-one")
    with store.db() as db:
        later = dict(first, scheduled_utc=first["scheduled_utc"] + 86400)
        db.execute(
            "INSERT INTO occurrences VALUES (?,?,?,?)",
            (entry["id"], later["scheduled_utc"], "held", json.dumps(later)),
        )
    rows = store.occurrence_index()
    assert len(rows) == 2 and rows[0]["id"] != rows[1]["id"]
    dispatched = next(row for row in rows if row["execution_id"] == "run-one")
    assert store.occurrence_index(text=dispatched["key"])[0]["id"] == dispatched["id"]
    detail = store.occurrence(dispatched["id"])
    assert detail["occurrence"]["execution_id"] == "run-one"
    assert detail["counts_as_listening"] is False


def test_history_units_endpoint(tmp_path):
    app = FastAPI()
    app.include_router(build_router({}))
    c = TestClient(app)
    res = c.get("/api/owner/history/units")
    assert res.status_code == 200
    units = res.json()["units"]
    assert "source_asset" in units
    assert "encounter" in units
    assert "pass" in units
    assert "account_auditum" in units
    assert "listener_actor" in units
    assert "run_step" in units
    assert "analysis" in units
    assert "reuse" in units
    assert "render" in units
    assert "cache hit does not increment" in units["analysis"]
    assert "names the producer" in units["reuse"]


def test_swarm_and_chain_child_paging():
    class DummyPrograms:
        def swarm(self, identifier):
            return {
                "id": identifier,
                "status": "complete",
                "agents": [
                    {
                        "id": "agent1",
                        "run_ids": [f"run-{i}" for i in range(10)],
                        "discoveries": [],
                    }
                ],
            }

        def get(self, identifier):
            return {
                "id": identifier,
                "status": "complete",
                "run_ids": [f"run-{i}" for i in range(10)],
                "discoveries": [],
            }

    class DummyControl:
        def get(self, rid):
            return {"id": rid, "status": "complete", "results": {}}

    app = FastAPI()
    app.include_router(
        build_router(
            {},
            lambda: DummyControl(),
            lambda: DummyPrograms(),
            None,
        )
    )
    c = TestClient(app)
    first = c.get("/api/owner/history/executions/swarm/test?child_limit=3&child_offset=0").json()
    assert first["child_count"] == 10
    assert first["child_limit"] == 3
    assert first["child_offset"] == 0
    assert first["has_more_children"] is True
    assert len(first["runs"]) == 3
    assert [r["id"] for r in first["runs"]] == ["run-0", "run-1", "run-2"]

    second = c.get("/api/owner/history/executions/swarm/test?child_limit=3&child_offset=3").json()
    assert second["child_offset"] == 3
    assert second["has_more_children"] is True
    assert [r["id"] for r in second["runs"]] == ["run-3", "run-4", "run-5"]

    last = c.get("/api/owner/history/executions/swarm/test?child_limit=3&child_offset=9").json()
    assert last["child_offset"] == 9
    assert last["has_more_children"] is False
    assert [r["id"] for r in last["runs"]] == ["run-9"]


def test_swarm_fixture_matches_the_retained_evidence():
    """The fixture is the 10 September run, not a plausible-looking stand-in.

    Counts are derived from the runs rather than stated beside them, so a
    fixture cannot claim a total its own receipts do not support.
    """
    fixture_path = Path(__file__).parent / "fixtures" / "history" / "swarm_execution_case.json"
    data = json.loads(fixture_path.read_text())
    assert data["contract"] == "centaur/history-query/v1"
    assert data["swarm"]["id"] == "swarm-p6-live"

    runs = data["runs"]
    assert len(runs) == 6, "six run steps"

    reused = [run for run in runs if run["results"]["analysis_receipt"]["reused"]]
    executed = [run for run in runs if not run["results"]["analysis_receipt"]["reused"]]
    assert len(reused) == 3 and len(executed) == 3

    # Every consumer names Field step one. There is no Archive to Material edge.
    producers = {run["results"]["analysis_receipt"]["producer_run_id"] for run in reused}
    assert producers == {"chain-swarm-p6-live-1-0-0"}
    assert all(
        run["results"]["analysis_receipt"]["independent_corroboration"] is False for run in reused
    )

    # Three source accounts, plus one generated descendant reviewed afterwards.
    assert len({run["results"]["record_id"] for run in runs}) == 3
    assert sum(len(run["results"].get("sounds", [])) for run in runs) == 1

    # Every trajectory stopped at the no-progress boundary with nothing related.
    assert [agent["relation_count"] for agent in data["agents"]] == [0, 0, 0]
    assert sorted(agent["operations_used"] for agent in data["agents"]) == [3, 4, 5]
    assert all(agent["max_operations"] == 12 for agent in data["agents"])
