"""Regression boundaries from the Phase 8 audit, using synthetic evidence only."""

import base64
import gzip
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_eval_campaigns import Subject, engine, freeze, settle
from test_eval_evaluations import annotate, evaluation, review, selected
from test_eval_packages import paired_fixture

from khipu.benchmark.api import build_router
from khipu.benchmark.evaluations import Evaluations
from khipu.benchmark.imports import example
from khipu.benchmark.packages import Packages
from khipu.benchmark.portable import ExportRequest, ExportSelection, assemble, replay
from khipu.benchmark.service import BenchmarkService
from khipu.benchmark.sources import digest
from khipu.station_feed import OwnerReads
from khipu.transport import Transport


def test_start_and_scheduler_opposite_interleaving_settles(tmp_path):
    control = SimpleNamespace(threads={}, events={})
    manager = Transport(
        tmp_path / "transport",
        {},
        lambda: control,
        lambda: SimpleNamespace(live={}),
        lambda: SimpleNamespace(thread=None, active=None),
        SimpleNamespace(live={}),
    )
    subject = Subject()
    c = engine(tmp_path / "eval", subject, transport=lambda: manager)
    manager.participants.append(c)
    cid = freeze(c, {"exercises": ["fart"]})
    at_admit, tick_in_workers, permit = (threading.Event() for _ in range(3))
    admit, workers = manager.admit, c.workers
    errors = []

    def coordinated_admit():
        at_admit.set()
        assert permit.wait(3)
        return admit()

    def coordinated_workers():
        if threading.current_thread().name == "regression-tick":
            tick_in_workers.set()
        return workers()

    def run(fn):
        try:
            fn()
        except BaseException as exc:
            errors.append(exc)

    manager.admit, c.workers = coordinated_admit, coordinated_workers
    start = threading.Thread(target=lambda: run(lambda: c.start(cid)), daemon=True)
    tick = threading.Thread(target=lambda: run(manager.tick), daemon=True, name="regression-tick")
    start.start()
    assert at_admit.wait(3)
    tick.start()
    assert tick_in_workers.wait(3)
    permit.set()
    start.join(3)
    tick.join(3)
    assert not start.is_alive() and not tick.is_alive()
    assert errors == []
    settle(c)
    assert c.detail(cid)["status"] == "complete"
    assert len(subject.calls) == 1 and manager.requests == 0
    manager.command("pause")
    manager.command("stop")
    manager.close()


def test_workspace_reactivation_keeps_native_evidence_and_local_exports(tmp_path):
    c, e, comp = paired_fixture(tmp_path)
    p = Packages(e)
    selection = ExportSelection(comparison_ids=[comp["id"]])
    raw, report = assemble(e, selection)
    saved = p.export(ExportRequest(**selection.model_dump(), expected=report["sha256"]))
    original = {f: f.read_bytes() for f in (tmp_path / "benchmark").rglob("*") if f.is_file()}
    reopened = engine(
        tmp_path,
        workspace={"id": "ws-test", "generation": "reactivated", "name": "New display name"},
    )
    other = Evaluations(reopened)
    assert other.comparison(comp["id"]) == comp
    for binding in comp["body"]["evaluation_bindings"]:
        assert other.task(binding["evaluation_id"]) == e.task(binding["evaluation_id"])
    assert Packages(other).download(saved["id"]) == raw
    assert all(f.read_bytes() == content for f, content in original.items())
    # New evidence may bind the new activation while referring to old sealed inputs.
    new = evaluation(
        other, selected(reopened, comp["body"]["configuration"]["campaign_a"]), "after-reactivation"
    )
    assert new["body"]["workspace"]["generation"] == "reactivated"
    foreign = Evaluations(
        engine(tmp_path, workspace={"id": "foreign", "generation": "reactivated"})
    )
    with pytest.raises(HTTPException):
        foreign.comparison(comp["id"])


def test_frozen_campaign_readmission_keeps_original_plan_and_still_checks_runtime(tmp_path):
    c = engine(tmp_path)
    cid = freeze(c, {"exercises": ["fart"]})
    plan = c.detail(cid)["plan"]
    restarted = engine(tmp_path, workspace={"id": "ws-test", "generation": "new"})
    restarted.start(cid)
    settle(restarted)
    assert restarted.detail(cid)["plan"] == plan
    newer = freeze(restarted, {"exercises": ["fart"]}, "newer")
    restarted.runtime_identity = dict(restarted.runtime_identity, source_sha256="changed")
    with pytest.raises(HTTPException, match="freeze a new campaign"):
        restarted.start(newer)


@pytest.mark.parametrize("different", [False, True])
def test_penalty_agreement_ignores_prose_and_order_but_not_severity(tmp_path, different):
    c = engine(tmp_path)
    cid = freeze(c, {"exercises": ["soundscape_to_text"]})
    c.start(cid)
    settle(c)
    e = Evaluations(c)
    s = selected(c, cid)
    ref = annotate(e, s)
    s.reference_id = ref["id"]
    ev = evaluation(e, s)
    criterion = ref["body"]["assertions"][0]["id"]
    penalties = [
        dict(
            severity="minor", quote=q, rationale="First explanation", reference_assertion=criterion
        )
        for q in ("test", "output")
    ]
    a = review(e, ev["id"], "a", 4, penalties=penalties)
    other = [dict(p, rationale="Independent wording") for p in reversed(penalties)]
    if different:
        other[0]["severity"] = "major"
    b = review(e, ev["id"], "b", 4, penalties=other)
    result = e.resolution(ev["id"], [a["id"], b["id"]])
    assert result["status"] == ("disputed" if different else "reviewed")
    assert result["score"] == (None if different else 90)


def install_original_fixture(root):
    raw = gzip.decompress(
        Path(__file__).with_name("fixtures").joinpath("eval-v1-package.json.gz").read_bytes()
    )
    package = json.loads(raw)
    for artifact in package["artifacts"]:
        name = artifact["name"]
        if name.startswith("resources/"):
            continue
        kind, filename = name.split("/")
        path = (
            root / "benchmark/campaigns" / filename.removesuffix(".jsonl") / "events.jsonl"
            if kind == "campaigns"
            else root / "benchmark/evaluation" / name
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(artifact["content_base64"]))
    return raw, package


def test_original_v1_package_and_native_history_replay_after_upgrade_and_activation(tmp_path):
    raw, package = install_original_fixture(tmp_path)
    assert package["contract"] == "khipu/eval-package/v1"
    workspace = dict(package["workspace"], generation="new-activation")
    e = Evaluations(engine(tmp_path, workspace=workspace))
    result = replay(raw)
    cid = package["selection"]["comparison_ids"][0]
    comp = e.comparison(cid)
    assert result["report"]["comparisons"][0]["body"] == comp["body"]
    before = {p: p.read_bytes() for p in (tmp_path / "benchmark").rglob("*") if p.is_file()}
    for binding in comp["body"]["evaluation_bindings"]:
        ev = e.read(binding["evaluation_id"])
        assert ev["body"]["evaluator"] == "human-local-v1"
        assert e.task(ev["id"])["text"] == "test conformance output"
        review(
            e, ev["id"], "fixture-a", 2
        )  # Retry must return the original review, not duplicate it.
    assert before == {p: p.read_bytes() for p in (tmp_path / "benchmark").rglob("*") if p.is_file()}
    p = Packages(e)
    saved = p.save(raw, "local_export", result["report"])
    assert p.download(saved["id"]) == raw
    current, _ = assemble(e, ExportSelection(comparison_ids=[cid]))
    assert replay(current)["report"]["comparisons"][0]["body"] == comp["body"]
    # Original and newly frozen judgments must keep their respective evaluator identities.
    s = selected(e.campaigns, comp["body"]["configuration"]["campaign_a"])
    new = evaluation(e, s, "new-version")
    assert new["body"]["evaluator"] == "human-local-v2"
    e.store.path("evaluations", new["id"]).unlink()
    assert e.task(comp["body"]["evaluation_bindings"][0]["evaluation_id"])


def test_historical_raw_file_validation_and_exact_preview_binding(tmp_path):
    app = FastAPI()
    app.include_router(build_router({}, service=BenchmarkService(tmp_path, OwnerReads({}))))
    client = TestClient(
        app,
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 12345),
        headers={"origin": "http://127.0.0.1"},
    )
    raw = json.dumps(example(), indent=2, ensure_ascii=False).encode() + b"\n"
    duplicate = b'{"record_ids":["duplicate"],' + raw[1:]
    assert client.post("/api/owner/benchmark/import/preview", content=duplicate).status_code == 422
    preview = client.post("/api/owner/benchmark/import/preview", content=raw).json()
    assert preview["file_sha256"] == digest(raw)
    route = f"/api/owner/benchmark/import?expected={preview['key']}&file_sha256={preview['file_sha256']}"
    assert client.post(route, content=raw + b" ").status_code == 409
    assert client.post(route, content=raw).status_code == 200
    import sqlite3

    with sqlite3.connect(tmp_path / "benchmark/imports.sqlite3") as db:
        assert db.execute("SELECT raw FROM packages").fetchone()[0] == raw


def test_original_penalty_semantics_are_not_rewritten_by_v2(tmp_path):
    from khipu.benchmark.v1.evaluations import Evaluations as Original

    c = engine(tmp_path)
    cid = freeze(c, {"exercises": ["soundscape_to_text"]})
    c.start(cid)
    settle(c)
    old = Original(c)
    s = selected(c, cid)
    ref = annotate(old, s)
    s.reference_id = ref["id"]
    ev = evaluation(old, s)
    penalty = dict(
        severity="minor",
        quote="test",
        rationale="First wording",
        reference_assertion=ref["body"]["assertions"][0]["id"],
    )
    a = review(old, ev["id"], "a", 4, penalties=[penalty])
    b = review(old, ev["id"], "b", 4, penalties=[dict(penalty, rationale="Second wording")])
    current = Evaluations(c)
    assert current.resolution(ev["id"], [a["id"], b["id"]])["status"] == "disputed"
    new = evaluation(current, s, "v2")
    a2 = review(current, new["id"], "a", 4, penalties=[penalty])
    b2 = review(current, new["id"], "b", 4, penalties=[dict(penalty, rationale="Second wording")])
    assert current.resolution(new["id"], [a2["id"], b2["id"]])["score"] == 95


@pytest.mark.parametrize("action", ["pause", "stop", "shutdown"])
def test_transport_intervention_during_campaign_admission_does_not_dispatch(tmp_path, action):
    manager = Transport(
        tmp_path / "transport",
        {},
        lambda: SimpleNamespace(threads={}, events={}),
        lambda: SimpleNamespace(live={}),
        lambda: SimpleNamespace(thread=None, active=None),
        SimpleNamespace(live={}),
    )
    c = engine(tmp_path / "eval", transport=lambda: manager)
    manager.participants.append(c)
    cid = freeze(c, {"exercises": ["fart"]})
    entered, release, changed = (threading.Event() for _ in range(3))
    admit, persist = manager.admit, manager.persist_mode
    errors = []

    def held_admit():
        entered.set()
        assert release.wait(3)
        return admit()

    def change(mode):
        persist(mode)
        changed.set()

    def start():
        try:
            c.start(cid)
        except HTTPException as exc:
            errors.append(exc.status_code)

    manager.admit, manager.persist_mode = held_admit, change
    starter = threading.Thread(target=start, daemon=True)
    control = threading.Thread(
        target=manager.close if action == "shutdown" else lambda: manager.command(action),
        daemon=True,
    )
    starter.start()
    assert entered.wait(3)
    control.start()
    assert changed.wait(3)
    release.set()
    starter.join(3)
    control.join(3)
    assert not starter.is_alive() and not control.is_alive()
    assert errors == ([503] if action == "shutdown" else [409])
    assert manager.requests == 0 and not c.executor.calls and not c.workers()
    # The exclusive process lease is released on refused admission.
    c.store.lease().close()
