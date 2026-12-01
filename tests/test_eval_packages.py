import base64
import json
from contextlib import contextmanager

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_eval_campaigns import engine, freeze, settle
from test_eval_evaluations import annotate, evaluation, review, selected

from khipu.benchmark.api import build_router
from khipu.benchmark.evaluations import Choice, Comparison, Evaluations
from khipu.benchmark.imports import canonical
from khipu.benchmark.packages import Packages
from khipu.benchmark.portable import ExportRequest, ExportSelection, assemble, replay
from khipu.benchmark.qualification import inspect_deployments
from khipu.benchmark.sources import digest


def paired_fixture(root):
    c = engine(root)
    ids = [
        freeze(
            c,
            {
                "conditions": ["native", "guided", "instrumented"],
                "additional_repetitions": 1,
                "robustness_item_ids": ["item-2"],
            },
            key=k,
        )
        for k in ("a", "b")
    ]
    for cid in ids:
        c.start(cid)
        settle(c)
    e = Evaluations(c)
    reference = annotate(e, selected(c, ids[0]))
    choices = []
    for cid in ids:
        # Select canonical native Soundscape; missing other exercise grades must remain null.
        tid = next(
            t["id"]
            for t in c.detail(cid)["trials"]
            if t["exercise"] == "soundscape_to_text" and t["condition"] == "native"
        )
        s = selected(c, cid).model_copy(update={"trial_id": tid, "reference_id": reference["id"]})
        ev = evaluation(e, s, key=cid)
        rs = [review(e, ev["id"], reviewer=who, value=2) for who in ("fixture-a", "fixture-b")]
        choices.append(Choice(evaluation_id=ev["id"], review_ids=[r["id"] for r in rs]))
    comparison = e.compare(
        Comparison(
            campaign_a=ids[0],
            campaign_b=ids[1],
            condition="native",
            choices=choices,
            idempotency_key="pair",
        )
    )
    return c, e, comparison


def resign(value):
    body = {k: v for k, v in value.items() if k != "sha256"}
    return canonical(dict(body, sha256=digest(canonical(body))))


def test_roundtrip_recomputes_scores_coverage_and_index_in_another_workspace(tmp_path):
    c, e, comparison = paired_fixture(tmp_path / "source")
    packages = Packages(e)
    selection = ExportSelection(comparison_ids=[comparison["id"]])
    before = {p: p.read_bytes() for p in (tmp_path / "source").rglob("*") if p.is_file()}
    p = packages.preview_export(selection)
    assert before == {p: p.read_bytes() for p in (tmp_path / "source").rglob("*") if p.is_file()}
    assert p["counts"] == {"references": 1, "evaluations": 2, "reviews": 4, "comparisons": 1}
    row = packages.export(ExportRequest(**selection.model_dump(), expected=p["sha256"]))
    raw = packages.download(row["id"])
    assert packages.export(ExportRequest(**selection.model_dump(), expected=p["sha256"])) == row
    other = Packages(
        Evaluations(
            engine(tmp_path / "destination", workspace={"id": "other", "generation": "two"})
        )
    )
    preview = other.preview_import(raw)
    assert not (tmp_path / "destination").exists()
    imported = other.import_copy(raw, preview["expected"])
    assert other.download(imported["id"]) == raw
    assert not (tmp_path / "destination/benchmark/campaigns").exists()
    detail = other.detail(imported["id"])
    assert detail["comparisons"][0]["body"] == comparison["body"]
    assert detail["comparisons"][0]["body"]["result"]["exercises"]["soundscape_to_text"]["a"] == 50
    assert detail["comparisons"][0]["body"]["result"]["exercises"]["sound_matter"]["a"] is None
    assert detail["source_workspace"] == c.workspace and not detail["runnable"]
    assert other.index() == {"state": "missing"}
    index = other.rebuild()
    other.path("index.sqlite3").unlink()
    assert other.rebuild() == index
    assert other.index()["state"] == "current"
    assert other.detail(imported["id"])["comparisons"] == detail["comparisons"]
    # Archive permission follows workspace identity; restart generation is not rewritten into evidence.
    restarted = Packages(
        Evaluations(
            engine(tmp_path / "destination", workspace={"id": "other", "generation": "three"})
        )
    )
    assert restarted.download(imported["id"]) == raw
    other.forget(imported["id"])
    assert other.listing() == {"packages": [], "unavailable": 0}
    assert other.index() == {"state": "missing"}
    with pytest.raises(HTTPException):
        other.download(imported["id"])


@pytest.fixture
def small_package(tmp_path):
    c = engine(tmp_path / "source")
    cid = freeze(c, {"exercises": ["fart"]})
    c.start(cid)
    settle(c)
    e = Evaluations(c)
    raw, _ = assemble(e, ExportSelection(campaign_ids=[cid]))
    return c, e, cid, raw


def test_package_rejects_traversal_unknown_resources_corruption_and_unbound_content(small_package):
    _, _, _, raw = small_package
    for mutation in ("traversal", "resource", "checksum", "missing", "duplicate"):
        value = json.loads(raw)
        if mutation == "traversal":
            value["artifacts"][0]["name"] = "../../escape.json"
        elif mutation == "resource":
            a = next(a for a in value["artifacts"] if a["name"].endswith("recipes.json"))
            a["content_base64"] = base64.b64encode(b"{}").decode()
            a["sha256"] = digest(b"{}")
        elif mutation == "checksum":
            value["artifacts"][0]["sha256"] = "0" * 64
        elif mutation == "missing":
            value["artifacts"].pop()
        else:
            value["artifacts"].append(value["artifacts"][0])
        with pytest.raises(HTTPException):
            replay(resign(value))


def test_export_freeze_and_download_recheck_native_sources(small_package):
    c, e, cid, _ = small_package
    p = Packages(e)
    selection = ExportSelection(campaign_ids=[cid])
    preview = p.preview_export(selection)
    saved = p.export(ExportRequest(**selection.model_dump(), expected=preview["sha256"]))
    with c.store.edit(cid) as (_, append):
        append("stop_requested", {"campaign": {"status": "cancelled"}})
    with pytest.raises(HTTPException):
        p.export(ExportRequest(**selection.model_dump(), expected=preview["sha256"]))
    with pytest.raises(HTTPException):
        p.download(saved["id"])


def test_rehashed_false_review_scores_are_rejected(tmp_path):
    _, e, comp = paired_fixture(tmp_path)
    raw, _ = assemble(e, ExportSelection(comparison_ids=[comp["id"]]))
    value = json.loads(raw)
    artifact = next(a for a in value["artifacts"] if a["name"].startswith("reviews/"))
    row = json.loads(base64.b64decode(artifact["content_base64"]))
    row["body"]["result"]["score"] = 99
    changed = resign(row)
    artifact.update(content_base64=base64.b64encode(changed).decode(), sha256=digest(changed))
    with pytest.raises(HTTPException):
        replay(resign(value))


def test_import_is_byte_bound_and_never_runs_or_merges(small_package, tmp_path):
    _, _, cid, raw = small_package
    c = engine(tmp_path / "archive")
    p = Packages(Evaluations(c))
    preview = p.preview_import(raw)
    with pytest.raises(HTTPException):
        p.import_copy(raw + b"\n", preview["expected"])
    whitespace = b" \n" + raw
    saved = p.import_copy(whitespace, p.preview_import(whitespace)["expected"])
    assert p.download(saved["id"]) == whitespace
    assert not c.executor.calls and not c.list()["campaigns"]
    with pytest.raises(HTTPException):
        c.start(cid)
    wrong = Packages(Evaluations(engine(tmp_path / "archive", workspace={"id": "wrong"})))
    with pytest.raises(HTTPException):
        wrong.download(saved["id"])


def test_package_api_preview_import_download_and_owner_boundary(small_package, tmp_path):
    _, _, _, raw = small_package
    c = engine(tmp_path / "api")
    app = FastAPI()
    app.include_router(build_router({}, campaigns=c))
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 42000)) as client:
        root = "/api/owner/benchmark"
        headers = {"Origin": "http://localhost"}
        assert (
            client.post(
                root + "/packages/import/preview", json={"document": raw.decode()}
            ).status_code
            == 403
        )
        p = client.post(
            root + "/packages/import/preview", headers=headers, json={"document": raw.decode()}
        )
        assert p.status_code == 200, p.text
        saved = client.post(
            root + "/packages/import",
            headers=headers,
            json={"document": raw.decode(), "expected": p.json()["expected"]},
        )
        assert saved.status_code == 200, saved.text
        identifier = saved.json()["id"]
        downloaded = client.get(root + f"/packages/{identifier}/download")
        assert downloaded.content == raw and downloaded.headers["cache-control"] == "no-store"
        assert client.post(root + "/packages/index/rebuild", headers=headers).json()["entries"] == 1
        assert (
            client.post(root + f"/packages/{identifier}/remove", headers=headers).status_code == 200
        )


def test_deployment_inspection_is_read_only_redacted_and_not_qualification():
    class Reads:
        calls = []

        @contextmanager
        def budget(self, seconds):
            yield

        def call(self, owner, path, **kwargs):
            self.calls.append((owner, path, kwargs))
            return {
                "/owner/identity": {"workspace_id": "one", "generation": "two"},
                "/health": {
                    "ok": True,
                    "engine": {
                        "device": "mps",
                        "state": "cold",
                        "available_models": [
                            {"name": "MOSS", "path": "/secret", "kind_hint": "instruct"}
                        ],
                    },
                },
                "/capabilities": {
                    "contract": "listening-stack/capability-catalog/v1",
                    "deployments": [],
                },
            }[path]

    reads = Reads()
    value = inspect_deployments(reads, {"id": "one", "generation": "two"})
    assert value["workspace_bound"] and value["owner_reachable"]
    assert not value["qualified"] and value["physical_model_calls"] == 0
    assert "/secret" not in json.dumps(value)
    assert len(reads.calls) == 3 and all("data" not in kwargs for _, _, kwargs in reads.calls)


def test_archive_symlinks_cannot_escape_workspace(small_package, tmp_path):
    _, _, _, raw = small_package
    c = engine(tmp_path / "new")
    p = Packages(Evaluations(c))
    (tmp_path / "new/benchmark").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "new/benchmark/packages").symlink_to(outside, target_is_directory=True)
    with pytest.raises(HTTPException):
        p.import_copy(raw, digest(raw))
    assert not list(outside.iterdir())
