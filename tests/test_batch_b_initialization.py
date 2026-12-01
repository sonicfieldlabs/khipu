"""Crash/restart and refusal evidence from disposable generated-only workspaces."""

import copy
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_eval_phase10 import setup

from khipu.benchmark.api import build_router
from khipu.benchmark.campaign_store import CampaignStore
from khipu.benchmark.imports import canonical
from khipu.benchmark.operational_studies import OperationalStudies
from khipu.benchmark.sources import digest
from khipu.benchmark.studies import FreezeStudy

ROOT = Path(__file__).resolve().parents[1]
PLAN = {"workspace": {"id": "ws-crash", "generation": "one"}, "trials": [{"clip": "fixture"}]}


def child(script, *args):
    return subprocess.run(
        [sys.executable, "-c", script, *(str(a) for a in args)],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": os.pathsep.join((str(ROOT / "src"), str(ROOT / "tests")))},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


CAMPAIGN_CHILD = """
import os, sys
from pathlib import Path
from test_batch_b_initialization import PLAN
from khipu.benchmark.campaign_store import CampaignStore
root, phase = sys.argv[1:]
sync, rename, opening = os.fsync, os.rename, Path.open
count = 0
def fsync(fd):
    global count
    count += 1
    if phase == 'sync-before-' + str(count): os._exit(73)
    sync(fd)
    if phase == 'sync-after-' + str(count): os._exit(73)
def publish(source, target):
    if phase == 'publish-before': os._exit(73)
    rename(source, target)
    if phase == 'publish-after': os._exit(73)
def open_path(path, *args, **kwargs):
    if path.name == 'events.jsonl' and path.parent.name.startswith('.pending-campaign-'):
        if phase == 'write-before': os._exit(73)
        if phase == 'write-partial':
            stream = opening(path, *args, **kwargs)
            stream.write(b'{')
            stream.flush()
            os._exit(73)
    return opening(path, *args, **kwargs)
os.fsync, os.rename, Path.open = fsync, publish, open_path
CampaignStore(root).freeze(PLAN, 'crash')
"""


@pytest.mark.parametrize(
    "phase",
    ["write-before", "write-partial", "publish-before", "publish-after"]
    + [f"sync-{when}-{n}" for n in range(1, 6) for when in ("before", "after")],
)
def test_campaign_process_death_leaves_no_final_or_one_intact_journal(tmp_path, phase):
    result = child(CAMPAIGN_CHILD, tmp_path, phase)
    assert result.returncode == 73, result.stderr
    store = CampaignStore(tmp_path)
    rows, unavailable = store.list(lambda state: state)
    assert unavailable == 0 and len(rows) <= 1
    before = store.path(rows[0]["id"], "events.jsonl").read_bytes() if rows else None
    state = CampaignStore(tmp_path).freeze(PLAN, "crash")
    rows, unavailable = store.list(lambda state: state)
    assert unavailable == 0 and [r["id"] for r in rows] == [state["id"]]
    assert len(store.read(state["id"])[1]) == 1
    assert not list(store.path().glob(".pending-campaign-*"))
    if before:
        assert store.path(state["id"], "events.jsonl").read_bytes() == before


@pytest.mark.parametrize("step", [1, 2, 3, 4, 5, "write", "rename"])
def test_campaign_io_failure_is_retryable_without_partial_final(tmp_path, monkeypatch, step):
    store = CampaignStore(tmp_path)
    fsync, opening = os.fsync, Path.open
    calls = 0

    def fail_sync(fd):
        nonlocal calls
        calls += 1
        if calls == step:
            raise OSError("injected fsync failure")
        fsync(fd)

    def fail_rename(*args):
        raise OSError("injected publication failure")

    def fail_open(path, *args, **kwargs):
        if path.name == "events.jsonl" and path.parent.name.startswith(".pending-campaign-"):
            raise OSError("injected journal write failure")
        return opening(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail_sync)
        if step == "rename":
            patch.setattr(os, "rename", fail_rename)
        if step == "write":
            patch.setattr(Path, "open", fail_open)
        with pytest.raises(OSError):
            store.freeze(PLAN, "io")
    rows, failed = store.list(lambda state: state)
    assert not failed and len(rows) <= 1
    state = store.freeze(PLAN, "io")
    assert state["plan"] == PLAN and len(store.read(state["id"])[1]) == 1
    assert not list(store.path().glob(".pending-campaign-*"))


def test_campaign_process_writers_share_one_published_journal(tmp_path):
    script = CAMPAIGN_CHILD.replace(
        "root, phase = sys.argv[1:]", "root = sys.argv[1]; phase = 'none'"
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: child(script, tmp_path), range(4)))
    assert all(r.returncode == 0 for r in results), [r.stderr for r in results]
    rows, failed = CampaignStore(tmp_path).list(lambda state: state)
    assert not failed and len(rows) == 1
    assert len(CampaignStore(tmp_path).read(rows[0]["id"])[1]) == 1


def test_campaign_unknown_final_staging_symlinks_and_capacity_refuse(tmp_path):
    store = CampaignStore(tmp_path)
    state = store.freeze(PLAN, "safe")
    raw = store.path(state["id"], "events.jsonl").read_bytes()
    orphan_id = digest(canonical([PLAN["workspace"], "orphan"]))[:32]
    store.path(orphan_id).mkdir()
    with pytest.raises(HTTPException):
        store.freeze(PLAN, "orphan")
    assert list(store.path(orphan_id).iterdir()) == []
    stage = store.path() / (".pending-campaign-" + "f" * 32 + "-abcdefgh")
    stage.symlink_to(store.path(state["id"]), target_is_directory=True)
    with pytest.raises(HTTPException, match="staging"):
        store.freeze(PLAN, "other")
    assert store.path(state["id"], "events.jsonl").read_bytes() == raw
    stage.unlink()
    stage.mkdir()
    (stage / "unknown.json").write_text("retain me")
    with pytest.raises(HTTPException, match="unrecognized"):
        store.freeze(PLAN, "other")
    assert (stage / "unknown.json").read_text() == "retain me"
    bounded = CampaignStore(tmp_path / "capacity")
    bounded.path().mkdir(parents=True)
    for i in range(500):
        bounded.path(f"{i:032x}").mkdir()
    with pytest.raises(HTTPException, match="limit"):
        bounded.freeze(PLAN, "limit")


def study_fixture(root):
    c, _, ds, e, _ = setup(root)
    studies = OperationalStudies(e)
    config = dict(
        name="Recoverable generated study",
        dataset_id=ds["id"],
        comparison_type="process",
        exercises=["sound_matter"],
        arms=[
            dict(id="native", name="Native", condition="native"),
            dict(id="guided", name="Guided", condition="guided"),
            dict(id="instrumented", name="Instrumented", condition="instrumented"),
        ],
    )
    preview = studies.preview(config)
    row = studies.freeze(FreezeStudy(**config, expected=preview["sha256"]))
    return studies, row, c, e


STUDY_CHILD = """
import os, sys
from test_batch_b_initialization import study_fixture
s, row, c, e = study_fixture(sys.argv[1])
phase = sys.argv[2]
freeze, save = c.store.freeze, e.store.save
count = 0
def retain(*args):
    global count
    state = freeze(*args)
    count += 1
    if phase == 'arm-' + str(count): os._exit(75)
    return state
def artifact(kind, *args):
    if phase == 'binding-before' and kind == 'study_runs': os._exit(75)
    result = save(kind, *args)
    if phase == 'binding-after' and kind == 'study_runs': os._exit(75)
    if phase == 'intent-after' and kind == 'study_preparations': os._exit(75)
    return result
c.store.freeze, e.store.save = retain, artifact
s.prepare(row['id'])
"""


@pytest.mark.parametrize(
    "phase", ["intent-after", "arm-1", "arm-2", "arm-3", "binding-before", "binding-after"]
)
def test_study_restart_completes_exact_undispatched_initialization(tmp_path, phase):
    result = child(STUDY_CHILD, tmp_path, phase)
    assert result.returncode == 75, result.stderr
    s, row, c, e = study_fixture(tmp_path)
    detail = s.detail(row["id"])
    prep = detail["preparation"]
    counts = {"intent-after": 0, "arm-1": 1, "arm-2": 2}
    assert len(prep["retained"]) == counts.get(phase, 3)
    assert len(prep["remaining"]) == 3 - len(prep["retained"])
    retained = {
        a["campaign_id"]: c.store.path(a["campaign_id"], "events.jsonl").read_bytes()
        for a in prep["retained"]
    }
    if prep["can_complete"]:
        with pytest.raises(HTTPException, match="complete preparation"):
            s.start(row["id"])
    complete = s.prepare(row["id"], prep["expected"])
    assert complete["preparation"]["status"] == "prepared"
    assert complete["preparation"]["remaining"] == [] and not complete["worker_active"]
    assert c.executor.calls == []
    assert len(c.list()["campaigns"]) == 3
    assert len(e.store.list("study_runs")[0]) == len(e.store.list("study_preparations")[0]) == 1
    for cid, raw in retained.items():
        assert c.store.path(cid, "events.jsonl").read_bytes() == raw
    assert all(len(c.store.read(a["id"])[1]) == 1 for a in c.list()["campaigns"])
    # Execution remains a separate explicit operation, with existing serial policy.
    s.start(row["id"])
    s.worker.join(10)
    assert all(a["status"] == "complete" for a in s.detail(row["id"])["campaigns"].values())


@pytest.mark.parametrize(
    "phase",
    ["intent-before", "intent-after", "arm-1", "arm-2", "arm-3", "binding-before", "binding-after"],
)
def test_study_io_and_lost_write_response_are_recoverable(tmp_path, monkeypatch, phase):
    s, row, c, e = study_fixture(tmp_path)
    freeze, save = c.store.freeze, e.store.save
    count = 0

    def retain(*args):
        nonlocal count
        state = freeze(*args)
        count += 1
        if phase == "arm-" + str(count):
            raise OSError("lost arm response")
        return state

    def artifact(kind, *args):
        if phase == "intent-before" and kind == "study_preparations":
            raise OSError("intent not written")
        if phase == "binding-before" and kind == "study_runs":
            raise OSError("binding not written")
        result = save(kind, *args)
        if (phase == "intent-after" and kind == "study_preparations") or (
            phase == "binding-after" and kind == "study_runs"
        ):
            raise OSError("lost artifact response")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(c.store, "freeze", retain)
        patch.setattr(e.store, "save", artifact)
        with pytest.raises(OSError):
            s.start(row["id"])
    restarted = OperationalStudies(e)
    report = restarted.detail(row["id"])["preparation"]
    complete = restarted.prepare(row["id"], report["expected"])
    assert complete["preparation"]["status"] == "prepared"
    assert c.executor.calls == [] and not complete["worker_active"]


def partial(s, row, c, e):
    e.store.save("study_preparations", s._intent_plan(row), row["id"])
    arm = row["body"]["arms"][0]
    return c.store.freeze(arm["plan"], "study-" + row["id"] + "-" + arm["id"])["id"]


@pytest.mark.parametrize(
    "damage",
    [
        "no_intent",
        "corrupt_intent",
        "altered_plan",
        "unknown",
        "dispatched",
        "extra_event",
        "corrupt_journal",
        "corrupt_binding",
        "ambiguous_binding",
        "foreign_membership",
    ],
)
def test_study_recovery_refuses_ambiguous_changed_or_dispatched_evidence(tmp_path, damage):
    s, row, c, e = study_fixture(tmp_path)
    cid = partial(s, row, c, e)
    intent = s._intent(row)
    if damage == "no_intent":
        e.store.path("study_preparations", intent["id"]).unlink()
    elif damage == "corrupt_intent":
        e.store.path("study_preparations", intent["id"]).write_text("{")
    elif damage == "altered_plan":
        body = copy.deepcopy(row["body"])
        body["arms"][0]["plan"]["configuration"]["seed"] = 8
        value = dict(row, body=body)
        value["sha256"] = digest(canonical({k: v for k, v in value.items() if k != "sha256"}))
        e.store.path("studies", row["id"]).write_bytes(canonical(value))
    elif damage in {"unknown", "dispatched", "extra_event"}:
        with c.store.edit(cid) as (_, append):
            append(
                "fixture-changed",
                {
                    "campaign": {
                        "status": "unknown"
                        if damage == "unknown"
                        else "running"
                        if damage == "dispatched"
                        else "frozen"
                    }
                },
            )
    elif damage == "corrupt_journal":
        c.store.path(cid, "events.jsonl").write_text("{")
    else:
        s.prepare(row["id"])
        binding = s.runs(row["id"])
        if damage == "corrupt_binding":
            e.store.path("study_runs", binding["id"]).write_text("{")
        elif damage == "ambiguous_binding":
            e.store.save("study_runs", binding["body"], "duplicate")
        elif damage == "foreign_membership":
            body = copy.deepcopy(binding["body"])
            body["campaigns"]["native"] = body["campaigns"]["guided"]
            value = dict(binding, body=body)
            value["sha256"] = digest(canonical({k: v for k, v in value.items() if k != "sha256"}))
            e.store.path("study_runs", binding["id"]).write_bytes(canonical(value))
    before = {p: p.read_bytes() for p in (tmp_path / "benchmark").rglob("*.json*")}
    with pytest.raises(HTTPException):
        OperationalStudies(e).prepare(row["id"])
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert c.executor.calls == []


def test_preparation_checks_revision_runtime_and_active_dispatch_lease(tmp_path):
    s, row, c, e = study_fixture(tmp_path)
    partial(s, row, c, e)
    expected = s.detail(row["id"])["preparation"]["expected"]
    with pytest.raises(HTTPException, match="inspect it again"):
        s.prepare(row["id"], "0" * 64)
    c.executor.drift = True
    with pytest.raises(HTTPException, match="Runtime"):
        s.prepare(row["id"], expected)
    c.executor.drift = False
    lease = c.store.lease()
    try:
        with pytest.raises(HTTPException, match="process is still active"):
            s.prepare(row["id"], expected)
    finally:
        lease.close()
    c.workspace["generation"] = "two"
    assert s.prepare(row["id"], expected)["preparation"]["status"] == "prepared"
    assert c.executor.calls == []


def test_simultaneous_recovery_keeps_one_intent_binding_and_campaign_per_arm(tmp_path):
    s, row, c, e = study_fixture(tmp_path)
    partial(s, row, c, e)
    expected = s.detail(row["id"])["preparation"]["expected"]

    def recover(_):
        try:
            return OperationalStudies(e).prepare(row["id"], expected)["preparation"]["status"]
        except HTTPException as error:
            assert error.status_code == 409
            return "refused"

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(recover, range(3)))
    assert results.count("prepared") == 1
    assert len(c.list()["campaigns"]) == 3
    assert len(e.store.list("study_runs")[0]) == 1
    assert len(e.store.list("study_preparations")[0]) == 1
    assert c.executor.calls == []


def test_recovery_api_requires_same_origin_and_current_review_without_dispatch(tmp_path):
    s, row, c, e = study_fixture(tmp_path)
    partial(s, row, c, e)
    app = FastAPI()
    app.include_router(build_router({}, service=e.retrospective.service, campaigns=c))
    with TestClient(app, base_url="http://127.0.0.1:5199", client=("127.0.0.1", 12345)) as client:
        url = "/api/owner/benchmark/studies/" + row["id"]
        response = client.get(url)
        assert response.status_code == 200, response.text
        report = response.json()["preparation"]
        assert report["can_complete"] and len(report["retained"]) == 1
        assert (
            client.post(url + "/prepare", json={"expected": report["expected"]}).status_code == 403
        )
        headers = {"Origin": "http://127.0.0.1:5199"}
        assert (
            client.post(url + "/prepare", headers=headers, json={"expected": "bad"}).status_code
            == 422
        )
        assert (
            client.post(url + "/prepare", headers=headers, json={"expected": "0" * 64}).status_code
            == 409
        )
        result = client.post(
            url + "/prepare", headers=headers, json={"expected": report["expected"]}
        )
        assert result.status_code == 200, result.text
        assert result.json()["preparation"]["status"] == "prepared"
        assert not result.json()["worker_active"] and c.executor.calls == []
