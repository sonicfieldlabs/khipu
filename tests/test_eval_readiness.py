import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_eval_campaigns import engine, freeze, settle
from test_eval_packages import paired_fixture

from khipu.benchmark.api import build_router
from khipu.benchmark.evaluations import Evaluations
from khipu.benchmark.imports import canonical
from khipu.benchmark.packages import Packages
from khipu.benchmark.portable import ExportRequest, ExportSelection
from khipu.benchmark.readiness import assess
from khipu.benchmark.sources import digest


def export(packages, selection):
    preview = packages.preview_export(selection)
    return packages.export(ExportRequest(**selection.model_dump(), expected=preview["sha256"]))[
        "id"
    ]


@pytest.fixture
def archive(tmp_path):
    c = engine(tmp_path / "private-workspace")
    cid = freeze(c, {"exercises": ["fart"]})
    c.start(cid)
    settle(c)
    packages = Packages(Evaluations(c))
    return c, cid, packages, export(packages, ExportSelection(campaign_ids=[cid]))


def test_readiness_is_recomputed_private_and_does_not_write_or_run(archive, tmp_path):
    c, _, packages, identifier = archive
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    calls = list(c.executor.calls)
    report = assess(packages, identifier)
    assert report == assess(packages, identifier)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert c.executor.calls == calls
    assert report["status"] == "blocked"
    assert report["publication_enabled"] is False and report["signature"] is None
    assert report["native_sources_rechecked"] is True
    assert report["evidence"]["campaigns"] == 1
    assert len(report["unmet_gates"]) == 7
    assert report["gates"][0]["status"] == "verified"
    assert set(report) == {
        "contract",
        "scope",
        "status",
        "release_qualified",
        "publication_enabled",
        "signature",
        "package_file_sha256",
        "package_sha256",
        "policy_sha256",
        "origin",
        "native_sources_rechecked",
        "origin_assurance",
        "evidence",
        "gates",
        "unmet_gates",
        "limits",
        "sha256",
    }
    text = json.dumps(report)
    for forbidden in (str(tmp_path), "private-workspace", c.workspace["id"], "content_base64"):
        assert forbidden not in text
    sha = report.pop("sha256")
    assert sha == digest(canonical(report))


def test_readiness_rejects_stale_missing_and_wrong_workspace_sources(archive, tmp_path):
    c, cid, packages, identifier = archive
    other = Packages(Evaluations(engine(tmp_path / "destination", workspace={"id": "other"})))
    raw = packages.download(identifier)
    other.import_copy(raw, other.preview_import(raw)["expected"])
    imported = assess(other, identifier)
    assert imported["origin"] == "imported_copy"
    assert not imported["native_sources_rechecked"] and not imported["release_qualified"]
    with c.store.edit(cid) as (_, append):
        append("stop_requested", {"campaign": {"status": "cancelled"}})
    with pytest.raises(HTTPException):
        assess(packages, identifier)
    wrong = Packages(Evaluations(engine(tmp_path / "destination", workspace={"id": "wrong"})))
    with pytest.raises(HTTPException):
        assess(wrong, identifier)
    other.forget(identifier)
    with pytest.raises(HTTPException):
        assess(other, identifier)


def test_reviewed_numeric_scores_do_not_become_release_approval(tmp_path):
    _, e, comparison = paired_fixture(tmp_path)
    packages = Packages(e)
    identifier = export(packages, ExportSelection(comparison_ids=[comparison["id"]]))
    report = assess(packages, identifier)
    assert report["evidence"]["artifact_counts"] == {
        "references": 1,
        "evaluations": 2,
        "reviews": 4,
        "comparisons": 1,
    }
    assert report["release_qualified"] is False
    assert "calibration" in report["unmet_gates"]
    assert "independent_references" in report["unmet_gates"]
    for forbidden in ("fixture-a", "fixture-b", "grades", "assertions", "result", "reviewer"):
        assert forbidden not in json.dumps(report)


def test_readiness_routes_recheck_download_and_reject_external_access(archive):
    c, _, packages, identifier = archive
    app = FastAPI()
    app.include_router(build_router({}, campaigns=c))
    path = f"/api/owner/benchmark/packages/{identifier}/readiness"
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 41000)) as client:
        report = client.get(path)
        download = client.get(path + "/download")
        assert report.status_code == download.status_code == 200
        assert report.content == download.content
        assert report.headers["cache-control"] == download.headers["cache-control"] == "no-store"
        assert download.headers["content-disposition"].startswith("attachment;")
        assert client.get(path, headers={"Origin": "https://external.invalid"}).status_code == 403
        packages.forget(identifier)
        assert client.get(path + "/download").status_code == 404
    with TestClient(app, base_url="http://localhost", client=("203.0.113.1", 41000)) as client:
        assert client.get(path).status_code == 403
