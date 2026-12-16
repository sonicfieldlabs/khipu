"""Benchmark reads retained evidence without executing or reviving owner work."""

import hashlib
import json
import sqlite3
from contextlib import nullcontext

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu.benchmark.api import build_router
from khipu.benchmark.service import BenchmarkService
from khipu.benchmark.sources import MAX_RECEIPT_BYTES, SOURCES, scan
from khipu.server import create_app
from khipu.station_projection import ROUTING_DECISION
from khipu.workspace import WorkspaceRegistry


class Reads:
    denied = False
    unavailable = False

    def budget(self, seconds):
        return nullcontext()

    def visibility(self, ids):
        if self.unavailable:
            raise RuntimeError("offline")
        return {i: "forgotten" if self.denied else "available" for i in ids}

    def routing_disclosed(self, ids):
        if self.unavailable:
            raise RuntimeError("offline")
        return {i: not self.denied for i in ids}


def put(root, source, identifier, payload):
    spec = next(s for s in SOURCES if s.name == source)
    path = root / spec.path
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute(
                f'CREATE TABLE IF NOT EXISTS "{spec.table}" (id TEXT PRIMARY KEY, payload TEXT)'
            )
            db.execute(
                f'INSERT OR REPLACE INTO "{spec.table}" VALUES (?,?)',
                (identifier, payload if isinstance(payload, str) else json.dumps(payload)),
            )
    finally:
        db.close()


def run(identifier, **extra):
    return dict(
        id=identifier,
        status="complete",
        created_at="2026-09-27T12:00:00+00:00",
        results={
            "pass_provenance": [
                {
                    "pass_id": identifier,
                    "provider": "local",
                    "model": "audio-one",
                    "status": "complete",
                }
            ]
        },
        **extra,
    )


def hashes(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def client(service, *, peer="127.0.0.1"):
    app = FastAPI()
    app.include_router(build_router({}, service=service))
    return TestClient(app, client=(peer, 1234))


def test_gets_do_not_create_missing_stores_or_initialize_services(tmp_path):
    root = tmp_path / "absent"
    svc = BenchmarkService(root, Reads())
    with client(svc) as c:
        for endpoint in ("status", "activity", "coverage"):
            assert c.get("/api/owner/benchmark/" + endpoint).status_code == 200
        assert c.get("/api/owner/benchmark/activity/" + "0" * 64).status_code == 404
    assert not root.exists()


def test_full_cohort_pagination_beyond_history_and_monitor_windows(tmp_path):
    for i in range(613):
        put(tmp_path, "runs", str(i), run(str(i)))
    before = hashes(tmp_path)
    svc = BenchmarkService(tmp_path, Reads())
    first = svc.activity(limit=200)
    assert first["total"] == 613
    assert first["summary"]["models"][0]["count"] == 613
    source = first["coverage"]["sources"][0]
    assert source["pages"] == 3 and source["scanned"] == 613 and not source["has_more"]
    keys = []
    for offset in range(0, 613, 200):
        page = svc.activity(offset=offset, limit=200, cohort=first["cohort"])
        keys.extend(r["key"] for r in page["rows"])
    assert len(set(keys)) == 613
    assert hashes(tmp_path) == before


def test_cohort_drift_and_source_revision_require_refresh(tmp_path):
    put(tmp_path, "runs", "r", run("r"))
    svc = BenchmarkService(tmp_path, Reads())
    first = svc.activity()
    row = first["rows"][0]
    changed = run("r")
    changed["status"] = "failed"
    put(tmp_path, "runs", "r", changed)
    with pytest.raises(HTTPException, match="cohort changed"):
        svc.activity(cohort=first["cohort"])
    with pytest.raises(HTTPException, match="receipt changed"):
        svc.detail(row["key"], row["sha256"])


@pytest.mark.parametrize("offline", [False, True])
def test_current_disclosure_removes_rows_details_filters_and_aggregates(tmp_path, offline):
    p = run("secret-run")
    p["results"]["record_id"] = "akm_private"
    p["gold"] = "DO NOT RETURN GOLD"
    p["results"]["summary"] = "DO NOT RETURN ANSWER"
    put(tmp_path, "runs", "secret-run", p)
    put(
        tmp_path,
        "attention",
        "c",
        dict(
            id="c",
            decisions=[
                dict(
                    id="d",
                    contract=ROUTING_DECISION,
                    status="complete",
                    proposal={"actual_model": "secret-model"},
                )
            ],
        ),
    )
    put(tmp_path, "programs", "p", dict(id="p", plan={"kind": "loop"}, run_ids=["secret-run"]))
    reads = Reads()
    svc = BenchmarkService(tmp_path, reads)
    before = svc.activity()
    assert before["total"] == 3
    assert "DO NOT RETURN" not in json.dumps(before)
    reads.unavailable = offline
    reads.denied = not offline
    after = svc.activity()
    assert after["total"] == 0 and after["coverage"]["withheld"] == 3
    assert not after["summary"]["models"] and not after["choices"]["models"]
    for row in before["rows"]:
        with pytest.raises(HTTPException) as exc:
            svc.detail(row["key"])
        assert exc.value.status_code == 404


def test_equal_native_ids_are_namespaced_and_model_units_are_separate(tmp_path):
    put(tmp_path, "runs", "same", run("same"))
    put(
        tmp_path,
        "operations",
        "same",
        dict(
            id="same",
            status="failed",
            model="audio-one",
            owner="local",
            latency_ms=400,
            cost_usd=None,
        ),
    )
    svc = BenchmarkService(tmp_path, Reads())
    data = svc.activity()
    assert len({r["key"] for r in data["rows"]}) == 2
    groups = {g["unit"]: g for g in data["summary"]["models"]}
    assert set(groups) == {"listening_pass", "owner_operation"}
    assert groups["owner_operation"]["owner_wall_ms"]["value"] == 400
    assert groups["owner_operation"]["model_latency_ms"]["value"] is None
    assert groups["listening_pass"]["cost_usd"]["value"] is None
    assert data["summary"]["physical_model_calls"] is None
    filtered = svc.activity(model=groups["listening_pass"]["key"])
    assert filtered["total"] == 1 and len(filtered["summary"]["models"]) == 1


def test_requested_model_is_not_substituted_for_actual_and_zero_cost_is_known(tmp_path):
    put(
        tmp_path,
        "attention",
        "chain",
        dict(
            id="chain",
            decisions=[
                dict(
                    id="d",
                    status="failed",
                    model_id="requested",
                    cost_usd=0,
                    usage={"output_tokens": 0},
                )
            ],
        ),
    )
    group = BenchmarkService(tmp_path, Reads()).activity()["summary"]["models"][0]
    assert group["model"] is None
    assert group["cost_usd"]["value"] == 0 and group["cost_usd"]["reported"] == 1
    assert group["input_tokens"]["value"] is None and group["output_tokens"]["value"] == 0


def test_explicit_reuse_does_not_multiply_pass_activity(tmp_path):
    for rid in ("r1", "r2"):
        value = run(rid)
        value["results"]["pass_provenance"][0]["pass_id"] = "same-owner-pass"
        put(tmp_path, "runs", rid, value)
    data = BenchmarkService(tmp_path, Reads()).activity()
    assert data["total"] == 2 and data["summary"]["models"][0]["count"] == 1


def test_scan_reports_invalid_corrupt_oversized_and_limited_sources(tmp_path):
    put(tmp_path, "runs", "good", run("good"))
    put(tmp_path, "runs", "bad", "{not json")
    put(tmp_path, "runs", "large", json.dumps({"id": "large", "text": "x" * MAX_RECEIPT_BYTES}))
    path = tmp_path / "situated/chains.sqlite3"
    path.parent.mkdir()
    path.write_text("not sqlite")
    batch = scan(tmp_path)
    sources = {s["source"]: s for s in batch["sources"]}
    assert sources["runs"]["state"] == "partial"
    assert sources["runs"]["invalid"] == sources["runs"]["oversized"] == 1
    assert sources["attention"]["state"] == "unavailable"
    limited = scan(tmp_path, max_rows=1)
    assert limited["sources"][0]["state"] == "limited" and limited["sources"][0]["has_more"]
    assert scan(tmp_path, max_bytes=1)["sources"][0]["retained"] == 0


def test_stores_outside_workspace_are_not_read(tmp_path):
    outside = tmp_path / "outside"
    root = tmp_path / "workspace"
    root.mkdir()
    put(outside, "runs", "private", run("private"))
    (root / "control").symlink_to(outside / "control", target_is_directory=True)
    batch = scan(root)
    assert not batch["receipts"] and batch["sources"][0]["state"] == "outside_workspace"


def test_schedule_status_column_is_bound_into_revision(tmp_path):
    path = tmp_path / "control/programs.sqlite3"
    path.parent.mkdir()
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE occurrences (entry_id TEXT, scheduled_utc REAL, status TEXT, payload TEXT)"
        )
        db.execute("INSERT INTO occurrences VALUES ('e',1,'pending','{}')")
    svc = BenchmarkService(tmp_path, Reads())
    first = svc.activity()
    row = first["rows"][0]
    assert row["id"] == "e~" + float(1).hex() and row["status"] == "pending"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE occurrences SET status='failed'")
    second = svc.activity()["rows"][0]
    assert row["sha256"] != second["sha256"] and row["payload_sha256"] == second["payload_sha256"]


def test_index_rebuild_is_explicit_content_free_and_recovers_interrupted_status(tmp_path):
    payload = run("r")
    payload["secret"] = "PRIVATE ANSWER AND GOLD"
    put(tmp_path, "runs", "r", payload)
    svc = BenchmarkService(tmp_path, Reads())
    before = hashes(tmp_path)
    with client(svc) as c:
        assert c.get("/api/owner/benchmark/activity").status_code == 200
        assert hashes(tmp_path) == before
        assert c.post("/api/owner/benchmark/index/rebuild").status_code == 403
        answer = c.post(
            "/api/owner/benchmark/index/rebuild", headers={"Origin": "http://testserver"}
        )
        assert answer.status_code == 202
        status = c.get("/api/owner/benchmark/status").json()
        assert status["index"]["job"]["state"] == "partial" and status["index"]["entries"] == 1
    assert b"PRIVATE ANSWER" not in svc.index_path.read_bytes()
    assert all(hashes(tmp_path)[p] == sha for p, sha in before.items())
    job = svc.prepare_rebuild()
    assert BenchmarkService(tmp_path, Reads()).status()["index"]["job"]["state"] == "interrupted"
    with pytest.raises(HTTPException) as exc:
        svc.prepare_rebuild()
    assert exc.value.status_code == 409
    svc.rebuild(job)


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://other.example"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
def test_foreign_browser_reads_are_rejected(tmp_path, headers):
    with client(BenchmarkService(tmp_path, Reads())) as c:
        assert c.get("/api/owner/benchmark/status", headers=headers).status_code == 403


def test_remote_peers_are_rejected_and_bounds_validated(tmp_path):
    svc = BenchmarkService(tmp_path, Reads())
    with client(svc, peer="192.0.2.12") as c:
        assert c.get("/api/owner/benchmark/status").status_code == 403
    with client(svc) as c:
        for query in ("limit=201", "offset=-1", "text=" + "x" * 201, "cohort=bad"):
            assert c.get("/api/owner/benchmark/activity?" + query).status_code == 422


def test_fixture_and_unknown_condition_are_not_relabelled_as_controlled(tmp_path):
    put(
        tmp_path,
        "runs",
        "f",
        run("f", evidence_class="fixture", exercise="fart", condition="native"),
    )
    row = BenchmarkService(tmp_path, Reads()).activity()["rows"][0]
    assert row["evidence_class"] == "fixture"
    assert (
        row["exercise"] is None
        and row["condition"] is None
        and row["evaluation_level"] == "unscored"
    )


def test_fixture_activity_and_hidden_reference_metadata_stay_separate(tmp_path):
    fixture = run("fixture", evidence_class="fixture")
    observed = run("observed")
    fixture["results"]["pass_provenance"] = observed["results"]["pass_provenance"]
    observed["gold"] = {"record_id": "hidden_reference_id"}
    put(tmp_path, "runs", "fixture", fixture)
    put(tmp_path, "runs", "observed", observed)
    data = BenchmarkService(tmp_path, Reads()).activity()
    assert len(data["summary"]["models"]) == 2
    assert {g["evidence_class"] for g in data["summary"]["models"]} == {"fixture", "observational"}
    assert "hidden_reference_id" not in json.dumps(data)


def test_index_comparison_detects_changes_and_does_not_serve_revoked_evidence(tmp_path):
    value = run("r")
    value["results"]["record_id"] = "akm_one"
    put(tmp_path, "runs", "r", value)
    reads = Reads()
    svc = BenchmarkService(tmp_path, reads)
    svc.rebuild(svc.prepare_rebuild())
    assert svc.activity()["index"]["comparison"]["matching"] == 1
    value["status"] = "failed"
    put(tmp_path, "runs", "r", value)
    assert svc.activity()["index"]["comparison"]["changed"] == 1
    reads.denied = True
    data = svc.activity()
    assert data["index"]["comparison"]["no_longer_visible"] == 1
    assert data["rows"] == [] and data["summary"]["models"] == []


def test_cohort_tokens_bind_the_workspace_generation(tmp_path):
    put(tmp_path, "runs", "r", run("r"))
    before = BenchmarkService(
        tmp_path, Reads(), {"id": "same-workspace", "generation": "one"}
    ).activity()
    new_generation = BenchmarkService(
        tmp_path, Reads(), {"id": "same-workspace", "generation": "two"}
    )
    with pytest.raises(HTTPException) as exc:
        new_generation.activity(cohort=before["cohort"])
    assert exc.value.status_code == 409


def test_app_mount_public_boundary_and_workspace_generation(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "operator", tmp_path / "trial")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="g1")
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(context.paths["station"]))
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("benchmark shell")
    app = create_app(
        static_dir=static,
        owner_urls={"oida": "http://127.0.0.1:5191"},
        workspace_context=context,
        workspace_registry=registry,
    )
    # Do not enter lifespan: this test must not start normal background services.
    c = TestClient(app, client=("127.0.0.1", 1234))
    assert c.get("/eval").status_code == 200
    redirect = c.get("/benchmark?view=data", follow_redirects=False)
    assert redirect.status_code == 307 and redirect.headers["location"] == "/eval?view=data"
    assert c.get("/benchmark").status_code == 200
    assert c.get("/api/owner/benchmark/activity").json()["workspace"]["id"] == context.id
    headers = {
        "Origin": "http://testserver",
        "X-Khipu-Workspace": context.id,
        "X-Khipu-Generation": "old",
    }
    assert c.post("/api/owner/benchmark/index/rebuild", headers=headers).status_code == 409
    assert (
        c.post("/api/owner/benchmark/import/preview", json={}, headers=headers).status_code == 409
    )
    assert not (context.paths["station"] / "benchmark").exists()
    for route in (
        "evaluations/preview",
        "evaluations",
        "reviews",
        "reference-annotations",
        "comparisons",
    ):
        assert c.post("/api/owner/benchmark/" + route, json={}, headers=headers).status_code == 409
    public = TestClient(create_app(static_dir=static, public_only=True), client=("127.0.0.1", 1234))
    assert public.get("/benchmark").status_code == 404
    assert public.get("/eval").status_code == 404
    assert public.get("/api/owner/benchmark/suites").status_code == 404
    assert public.get("/api/owner/benchmark/campaigns").status_code == 404
    assert public.get("/api/owner/benchmark/activity").status_code == 404
    assert public.get("/api/owner/benchmark/packages/" + "a" * 64 + "/readiness").status_code == 404
    assert (
        public.get("/api/owner/benchmark/packages/" + "a" * 64 + "/readiness/download").status_code
        == 404
    )
    for route in ("evaluations", "reviews", "rubrics", "reference-annotations", "comparisons"):
        assert public.get("/api/owner/benchmark/" + route).status_code == 404


def test_activity_names_a_local_model_path_by_its_last_component():
    # K-16 (29 Sept 2026): Eval's activity chart showed a MOSS model's absolute local path.
    from khipu.benchmark.projection import activity, summarize

    payload = {
        "results": {
            "record_id": "akm_x",
            "pass_provenance": [
                {
                    "pass_id": "p1",
                    "status": "complete",
                    "actual_audio_model": {
                        "provider_id": "local-moss",
                        "model_id": "/Users/someone/weights/MOSS-Audio-4B-Instruct",
                    },
                    "requested_audio_model": {"model_id": "OpenMOSS/MOSS-Audio-4B-Instruct"},
                }
            ],
        }
    }
    rows = activity(payload, "runs", "run:k16")
    assert rows[0]["model"] == "MOSS-Audio-4B-Instruct"
    assert rows[0]["requested_model"] == "OpenMOSS/MOSS-Audio-4B-Instruct"
    summary = summarize([{"status": "complete", "activities": rows}])
    assert "/Users/" not in repr(summary)


def test_incremental_inventory_rechecks_permissions_and_changed_stores(tmp_path, monkeypatch):
    from khipu.benchmark import sources

    reads = Reads()
    svc = BenchmarkService(tmp_path, reads)
    put(tmp_path, "runs", "r", run("r", record_id="rec"))
    put(tmp_path, "operations", "op", {"id": "op"})
    assert svc.activity()["total"] == 2
    assert "payload" not in svc.inventory["runs"][3][0]
    opened = []
    read = sources.read_only

    def opening(path):
        opened.append(path.name)
        return read(path)

    monkeypatch.setattr(sources, "read_only", opening)
    reads.denied = True
    assert svc.activity()["total"] == 1
    assert opened == []
    put(tmp_path, "runs", "r", dict(run("r", record_id="rec"), status="failed"))
    reads.denied = False
    assert {r["status"] for r in svc.activity()["rows"]} >= {"failed"}
    assert opened == ["control.sqlite3"]
