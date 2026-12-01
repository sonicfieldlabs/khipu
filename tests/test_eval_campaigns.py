import base64
import copy
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from khipu.benchmark import catalog
from khipu.benchmark.api import build_router
from khipu.benchmark.campaigns import Campaigns, Configuration, Freeze
from khipu.benchmark.executor import ConformanceExecutor, KnownFailure, UnknownOutcome
from khipu.benchmark.imports import canonical
from khipu.benchmark.service import BenchmarkService
from khipu.benchmark.sources import digest
from khipu.station_feed import OwnerReads
from khipu.transport import Transport


class Subject:
    deployment = "khipu-conformance-v1"

    def __init__(self):
        self.calls = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = False
        self.failures = []
        self.drift = False

    def qualification(self, probe=False):
        return {
            "qualified": True,
            "deployment": self.deployment,
            "worker_sha256": "changed" if self.drift else "fixture",
            "reason": "test-only synthetic adapter",
        }

    def execute(self, audio, envelope, operation_id, timeout, lease_fd):
        self.calls.append((audio, copy.deepcopy(envelope), operation_id))
        self.entered.set()
        if self.block:
            assert self.release.wait(5)
        if self.failures:
            raise self.failures.pop(0)
        receipt = dict(
            operation_id=operation_id,
            input_sha256=digest(audio),
            request_sha256=envelope["sha256"],
            deployment=self.deployment,
            text="test conformance output",
            physical_model_calls=0,
            cost_usd=0,
            evidence_class="fixture",
        )
        return {"raw": canonical(receipt), "receipt": receipt, "wall_ms": 1}


def engine(tmp_path, subject=None, workspace=None, transport=None):
    return Campaigns(
        tmp_path,
        workspace or {"id": "ws-test", "generation": "one"},
        transport,
        subject or Subject(),
    )


def freeze(c, configuration=None, key="fixture"):
    p = c.preview(configuration or {})
    return c.freeze(
        Freeze(configuration=configuration or {}, expected=p["sha256"], idempotency_key=key)
    )["id"]


def settle(c):
    for worker in c.workers():
        worker.join(10)
        assert not worker.is_alive()


def test_pure_preview_freeze_idempotency_and_live_gates(tmp_path):
    root = tmp_path / "missing"
    c = engine(root)
    assert c.list() == {"campaigns": [], "unavailable": 0}
    p = c.preview({})
    assert not root.exists() and p["runnable"]
    assert p["plan"]["subject_invocations"] == p["plan"]["process_passes"] == 9
    assert c.preview({})["sha256"] == p["sha256"]
    assert not c.preview({"deployment": "oida-requested-model"})["runnable"]
    with pytest.raises(HTTPException):
        c.freeze(Freeze(configuration={}, expected="0" * 64, idempotency_key="x"))
    assert not root.exists()
    identifier = freeze(c)
    assert freeze(c) == identifier and c.detail(identifier)["status"] == "frozen"
    with pytest.raises(HTTPException) as e:
        freeze(c, {"seed": 7})
    assert e.value.status_code == 409
    assert c.executor.calls == []


def test_seed_repetitions_variants_and_four_exercise_matrix(tmp_path):
    c = engine(tmp_path)
    p = c.preview({"conditions": ["native", "guided", "instrumented"]})["plan"]
    assert p["subject_invocations"] == 19 and p["process_passes"] == 24
    assert p["physical_model_calls"] == 0 and p["maximum_cost_usd"] == 0
    assert {t["exercise"] for t in p["trials"]} == set(Configuration().exercises)
    assert all(
        t["condition"] == "direct_raw"
        for t in p["trials"]
        if t["exercise"] == "fart" or t["variant"] == "spontaneous"
    )
    assert c.preview({"seed": 9})["plan"]["trials"] != c.preview({})["plan"]["trials"]
    repeats = c.preview({"additional_repetitions": 2, "robustness_item_ids": ["item-2"]})["plan"][
        "trials"
    ]
    assert len(repeats) == 11 and sum(t["repetition"] > 0 for t in repeats) == 2
    with pytest.raises(ValidationError):
        Configuration(additional_repetitions=2)
    with pytest.raises(ValidationError):
        Configuration(conditions=["native", "native"])


def test_seals_bind_exact_bytes_and_instrumented_observation_only(tmp_path):
    c = engine(tmp_path)
    identifier = freeze(c, {"conditions": ["instrumented"]})
    c.start(identifier)
    settle(c)
    state, events = c.store.read(identifier)
    assert state["status"] == "complete" and len(c.executor.calls) == 14
    assert events[0]["payload"]["status"] == "frozen"  # Replay must not mutate original events.
    assert all(
        e["sha256"] == digest(canonical({k: v for k, v in e.items() if k != "sha256"}))
        for e in events
    )
    for t in state["trials"].values():
        assert t["selected_response_sha256"] == t["passes"][-1]["sha256"]
        for seal in t["passes"]:
            raw = base64.b64decode(seal["raw_base64"])
            assert digest(raw) == seal["raw_sha256"] and json.loads(raw) == seal["receipt"]
            assert digest(seal["receipt"]["text"].encode()) == seal["text_sha256"]
            assert seal["sha256"] == digest(
                canonical({k: v for k, v in seal.items() if k != "sha256"})
            )
            assert seal["receipt"]["input_sha256"] == t["spec"]["input_sha256"]
        if t["spec"]["condition"] == "instrumented":
            assert len(t["passes"]) == 2
            assert '"test conformance output"' in t["passes"][1]["request"]["user"]
        else:
            assert t["passes"][0]["request"]["system"] is None
            assert t["passes"][0]["request"]["user"] == "What do you hear?"
    assert c.start(identifier)["status"] == "complete" and len(c.executor.calls) == 14
    restarted = engine(tmp_path)
    assert restarted.detail(identifier)["status"] == "complete"


def test_pause_resume_and_stop_settle_at_pass_boundary(tmp_path):
    subject = Subject()
    subject.block = True
    c = engine(tmp_path, subject)
    identifier = freeze(c)
    c.start(identifier)
    assert subject.entered.wait(2)
    assert c.command(identifier, "pause")["status"] == "pausing"
    assert c.start(identifier)["worker_active"]
    subject.release.set()
    settle(c)
    assert c.detail(identifier)["status"] == "paused" and len(subject.calls) == 1
    c.command(identifier, "resume")
    settle(c)
    assert c.detail(identifier)["status"] == "complete" and len(subject.calls) == 9
    other = Subject()
    other.block = True
    d = engine(tmp_path / "other", other)
    identifier = freeze(d)
    d.start(identifier)
    assert other.entered.wait(2)
    d.command(identifier, "stop")
    other.release.set()
    settle(d)
    assert d.detail(identifier)["status"] == "cancelled" and len(other.calls) == 1
    assert d.detail(identifier)["counts"] == {"cancelled": 8, "completed": 1}


def test_unknown_outcome_is_never_retried_and_blocks_other_campaigns(tmp_path):
    subject = Subject()
    subject.failures = [UnknownOutcome("timeout")]
    c = engine(tmp_path, subject)
    identifier = freeze(c, {"max_attempts": 3})
    c.start(identifier)
    settle(c)
    assert c.detail(identifier)["status"] == "needs_review" and len(subject.calls) == 1
    second = freeze(c, key="second")
    with pytest.raises(HTTPException):
        c.start(second)
    c.command(identifier, "reconcile")
    assert c.detail(identifier)["status"] == "paused"
    c.command(identifier, "resume")
    settle(c)
    assert c.detail(identifier)["status"] == "partial" and len(subject.calls) == 9
    assert c.detail(identifier)["counts"] == {"unknown": 1, "completed": 8}


def test_known_preexecution_failures_retry_with_same_trial_and_distinct_attempts(tmp_path):
    subject = Subject()
    subject.failures = [KnownFailure("not dispatched")]
    c = engine(tmp_path, subject)
    identifier = freeze(c, {"exercises": ["fart"], "max_attempts": 2})
    c.start(identifier)
    settle(c)
    state, _ = c.store.read(identifier)
    trial = next(iter(state["trials"].values()))
    assert state["status"] == "complete" and len(state["trials"]) == 1
    assert [a["status"] for a in trial["attempts"]] == ["not_executed", "completed"]
    assert subject.calls[0][1] == subject.calls[1][1] and subject.calls[0][2] != subject.calls[1][2]


def test_restart_reconciliation_cannot_redispatch_uncertain_trial(tmp_path):
    c = engine(tmp_path)
    identifier = freeze(c)
    with c.store.edit(identifier) as (state, append):
        trial = copy.deepcopy(next(iter(state["trials"].values())))
        trial["status"] = "running"
        trial["attempts"] = [{"id": "unknown", "status": "dispatching"}]
        append("dispatch_intent", {"campaign": {"status": "running"}, "trial": trial})
    d = engine(tmp_path)
    assert d.detail(identifier)["status"] == "needs_review"
    with pytest.raises(HTTPException):
        d.start(identifier)
    d.reconcile(identifier)
    d.start(identifier)
    settle(d)
    assert d.detail(identifier)["status"] == "partial" and len(d.executor.calls) == 8


def test_exclusive_process_lease_and_configuration_drift(tmp_path):
    subject = Subject()
    subject.block = True
    c = engine(tmp_path, subject)
    identifier = freeze(c)
    c.start(identifier)
    assert subject.entered.wait(2)
    other = engine(tmp_path)
    with pytest.raises(HTTPException):
        other.reconcile(identifier)
    subject.release.set()
    settle(c)
    next_id = freeze(c, key="next")
    subject.drift = True
    with pytest.raises(HTTPException):
        c.start(next_id)
    changed_workspace = engine(tmp_path, workspace={"id": "ws-test", "generation": "two"})
    changed_workspace.start(next_id)
    settle(changed_workspace)
    assert changed_workspace.detail(next_id)["status"] == "complete"
    with pytest.raises(HTTPException):
        engine(tmp_path, workspace={"id": "other", "generation": "two"}).detail(next_id)


def test_concurrent_freeze_is_atomic_and_corruption_fails_closed(tmp_path):
    c = engine(tmp_path)
    with ThreadPoolExecutor(max_workers=3) as pool:
        ids = list(pool.map(lambda _: freeze(engine(tmp_path)), range(3)))
    assert len(set(ids)) == 1
    path = c.store.path(ids[0], "events.jsonl")
    raw = path.read_bytes()
    path.write_bytes(raw[:-4])
    assert c.list()["unavailable"] == 1
    with pytest.raises(HTTPException):
        c.start(ids[0])
    assert path.read_bytes() == raw[:-4]


def test_campaign_symlink_aliases_and_modified_resources_are_refused(tmp_path, monkeypatch):
    c = engine(tmp_path)
    identifier = freeze(c)
    alias = c.store.path() / ("f" * 32)
    alias.symlink_to(c.store.path(identifier), target_is_directory=True)
    with pytest.raises(HTTPException):
        c.detail("f" * 32)
    original = catalog.subject_input
    monkeypatch.setattr(catalog, "subject_input", lambda *a: dict(original(*a), sha256="0" * 64))
    with pytest.raises(HTTPException):
        c.start(identifier)
    assert c.executor.calls == []


def test_output_quality_never_triggers_retry_and_bad_attestation_is_unknown(tmp_path):
    subject = Subject()
    execute = subject.execute

    def empty(*args):
        result = execute(*args)
        result["receipt"]["text"] = ""
        result["raw"] = canonical(result["receipt"])
        return result

    subject.execute = empty
    c = engine(tmp_path, subject)
    identifier = freeze(c, {"exercises": ["sound_matter"], "max_attempts": 3})
    c.start(identifier)
    settle(c)
    assert c.detail(identifier)["status"] == "complete" and len(subject.calls) == 1
    other = Subject()
    invoke = other.execute

    def wrong(*args):
        result = invoke(*args)
        result["receipt"]["deployment"] = "substituted"
        result["raw"] = canonical(result["receipt"])
        return result

    other.execute = wrong
    d = engine(tmp_path / "other", other)
    identifier = freeze(d, {"exercises": ["fart"], "max_attempts": 3})
    d.start(identifier)
    settle(d)
    assert d.detail(identifier)["status"] == "needs_review" and len(other.calls) == 1


def test_transport_admission_pause_stop_and_settlement(tmp_path):
    control = SimpleNamespace(threads={}, events={})
    programs = SimpleNamespace(live={})
    discovery = SimpleNamespace(thread=None, active=None)
    situated = SimpleNamespace(live={})
    manager = Transport(
        tmp_path / "control", {}, lambda: control, lambda: programs, lambda: discovery, situated
    )
    subject = Subject()
    subject.block = True
    c = engine(tmp_path / "station", subject, transport=lambda: manager)
    manager.participants.append(c)
    identifier = freeze(c)
    c.start(identifier)
    assert subject.entered.wait(2)
    assert manager.active() == 1 and manager.actions()[0]["owner"] == "khipu-eval"
    with pytest.raises(HTTPException):
        manager.admit()
    manager.command("pause")
    subject.release.set()
    settle(c)
    assert manager.active() == 0 and c.detail(identifier)["status"] == "paused"
    with pytest.raises(HTTPException):
        c.start(identifier)
    manager.command("resume")
    c.start(identifier)
    settle(c)
    assert c.detail(identifier)["status"] == "complete" and not manager.actions()
    activity = BenchmarkService(tmp_path, OwnerReads({})).activity(source="transport")
    assert activity["rows"][0]["status"] == "complete"
    assert activity["rows"][0]["evidence_class"] == "fixture"


def test_campaign_api_is_read_only_until_freeze_and_requires_origin(tmp_path):
    c = engine(tmp_path)
    app = FastAPI()
    app.include_router(build_router({}, service=BenchmarkService(tmp_path, None), campaigns=c))
    client = TestClient(app, client=("127.0.0.1", 1234))
    base = "/api/owner/benchmark"
    headers = {"Origin": "http://testserver"}
    assert client.get(base + "/campaigns").json()["campaigns"] == []
    assert (
        client.get(base + "/qualification").status_code == 200
        and not (tmp_path / "benchmark").exists()
    )
    assert client.post(base + "/campaigns/preview", json={}).status_code == 403
    p = client.post(base + "/campaigns/preview", json={}, headers=headers).json()
    assert not (tmp_path / "benchmark").exists()
    r = client.post(
        base + "/campaigns/freeze",
        json={"configuration": {}, "expected": p["sha256"], "idempotency_key": "one"},
        headers=headers,
    )
    assert r.status_code == 200 and c.executor.calls == []
    identifier = r.json()["id"]
    assert client.post(base + f"/campaigns/{identifier}/start", headers=headers).status_code == 202
    settle(c)
    assert client.get(base + f"/campaigns/{identifier}").json()["status"] == "complete"
    assert (
        client.post(base + "/campaigns/preview", content=b" " * 65537, headers=headers).status_code
        == 413
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox qualification")
def test_real_sandbox_all_four_exercises_and_all_conditions(tmp_path):
    subject = ConformanceExecutor()
    assert subject.qualification(probe=True)["qualified"]
    c = engine(tmp_path, subject)
    identifier = freeze(c, {"conditions": ["native", "guided", "instrumented"]})
    c.start(identifier)
    settle(c)
    result = c.detail(identifier)
    assert result["status"] == "complete" and result["counts"] == {"completed": 19}
    state, _ = c.store.read(identifier)
    assert sum(len(t["passes"]) for t in state["trials"].values()) == 24
    for t in state["trials"].values():
        assert (
            catalog.subject_input(t["spec"]["item_id"], t["spec"]["clip_id"])["sha256"]
            == t["spec"]["input_sha256"]
        )
        assert all(p["receipt"]["physical_model_calls"] == 0 for p in t["passes"])
