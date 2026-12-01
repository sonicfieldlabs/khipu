"""Generated-only snapshot, recovery and collection regressions."""

import gzip
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from test_eval_phase11 import choice, matrix
from test_eval_phase12 import receiving, reference, services

from khipu.benchmark.data_packages import assemble_dataset, replay_dataset
from khipu.benchmark.evaluations import Reference
from khipu.benchmark.preparation import Provision
from khipu.benchmark.rubrics import rubric
from khipu.benchmark.sources import digest
from khipu.benchmark.study_packages import replay_study


def test_historical_phase12_archives():
    root = Path(__file__).parent / "fixtures"
    expected = json.loads((root / "eval-phase12-baseline.json").read_text())
    for name, hashes in expected["files"].items():
        zipped = (root / name).read_bytes()
        raw = gzip.decompress(zipped)
        assert digest(zipped) == hashes["gzip_sha256"]
        assert digest(raw) == hashes["raw_sha256"]
        if "dataset" in name:
            assert replay_dataset(raw)["report"]
        else:
            result = replay_study(raw)
            assert result["report"]["study_comparison"]["body"] == expected["comparison"]["body"]


def test_saved_dataset_survives_later_curation_but_not_bound_source_loss(tmp_path):
    col, prep, p, ds = services(tmp_path)

    def add(key):
        value = reference(ds, key, key)
        criterion = next(iter(rubric("sound_matter")["criteria"]))
        value["assertions"][0].update(id=criterion, criterion=criterion)
        return prep.evaluations.reference_for_dataset(ds["id"], Reference(**value))

    first = add("first")
    saved = p.data_export(ds["id"], p.data_preview(ds["id"])["sha256"])
    raw = p.download(saved["id"])
    add("later")
    assert p.download(saved["id"]) == raw
    assert p.data_preview(ds["id"])["sha256"] != digest(raw)
    prep.datasets.store.path("references", first["id"]).unlink()
    with pytest.raises(HTTPException):
        p.download(saved["id"])


@pytest.mark.parametrize("kind", ["datasets", "provisions", "audio_publications"])
def test_provision_preflights_all_slots(tmp_path, kind):
    _, prep, _, ds = services(tmp_path / "source")
    raw, _ = assemble_dataset(prep.evaluations, ds["id"])
    _, e, packages, target = receiving(tmp_path / "target")
    archive = packages.import_copy(raw, packages.preview_import(raw)["expected"])
    path = e.store.path(kind)
    path.mkdir(parents=True)
    for n in range(2000):
        (path / f"{n:032x}.json").write_text("{}")
    req = Provision(package_id=archive["id"], name="copy", rights_attestation=True)
    with pytest.raises(HTTPException, match="capacity"):
        target.provision_preview(req)
    assert not e.store.path("audio_assets").exists()


def test_corrupt_archive_has_safe_maintenance_locator(tmp_path):
    col, prep, p, ds = services(tmp_path)
    saved = p.data_export(ds["id"], p.data_preview(ds["id"])["sha256"])
    p.file(saved["id"]).write_text("PRIVATE CORRUPT PAYLOAD")
    page = col.page("packages")
    assert page["rows"] == []
    assert page["maintenance"][0]["id"] == saved["id"]
    assert "PRIVATE" not in json.dumps(page)


def router(prep):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu.benchmark.api import build_router

    app = FastAPI()
    app.include_router(
        build_router(
            {}, service=prep.evaluations.retrospective.service, campaigns=prep.evaluations.campaigns
        )
    )
    return TestClient(app, client=("127.0.0.1", 1))


BASE = "/api/owner/benchmark"
HEADERS = {"Origin": "http://testserver"}


def test_archive_http_page_has_no_hidden_index_payload_scan(tmp_path, monkeypatch):
    from khipu.benchmark.datasets import FreezeDataset
    from khipu.benchmark.packages import Packages

    col, prep, p, ds = services(tmp_path)
    manifest = {k: ds["body"][k] for k in ("name", "description", "items")}
    for n in range(21):
        manifest["name"] = str(n)
        row = prep.datasets.freeze(
            FreezeDataset(**manifest, expected=prep.datasets.preview(manifest)["sha256"])
        )
        p.data_export(row["id"], p.data_preview(row["id"])["sha256"])
    client = router(prep)
    original, calls = Packages.read, []

    def counted(self, identifier):
        calls.append(identifier)
        return original(self, identifier)

    monkeypatch.setattr(Packages, "read", counted)
    for mode in ("absent", "rebuilt", "stale", "corrupt"):
        if mode == "rebuilt":
            p.rebuild()
        elif mode == "stale":
            p.file(calls[-1]).write_text("{}")
        elif mode == "corrupt":
            p.path("index.sqlite3").write_text("corrupt")
        calls.clear()
        response = client.get(BASE + "/packages")
        assert response.status_code == 200
        page = response.json()["page"]
        assert len(calls) == 20 and len(set(calls)) == 20
        assert response.json()["index"]["state"] in ("missing", "unchecked")
        calls.clear()
        second = client.get(BASE + f"/packages?offset=20&cohort={page['cohort']}")
        assert second.status_code == 200 and len(calls) == 1


def test_healthy_study_ignores_unrelated_corruption_but_rejects_own_and_duplicates(tmp_path):
    from khipu.benchmark.operational_studies import OperationalStudies

    s, row, c, d, ds, e, _ = matrix(tmp_path)
    operational = OperationalStudies(e)
    binding = operational.runs(row["id"])
    bad = e.store.path("study_runs", "f" * 32)
    bad.write_text("{")
    assert operational.detail(row["id"])
    assert operational.compare_preview(choice(operational, row))
    assert operational.evidence(row["id"])["partial"]
    duplicate = e.store.save("study_runs", binding["body"], "duplicate")
    with pytest.raises(HTTPException, match="Ambiguous"):
        operational.runs(row["id"])
    e.store.path("study_runs", duplicate["id"]).unlink()
    e.store.path("study_runs", binding["id"]).write_text("{")
    with pytest.raises(HTTPException):
        operational.runs(row["id"])


@pytest.mark.parametrize("method", ["upload", "crop", "freeze", "receipt"])
def test_provision_recovers_after_each_atomic_write(tmp_path, monkeypatch, method):
    from test_eval_phase10 import upload

    from khipu.benchmark.datasets import Crop, FreezeDataset

    _, prep, _, _ = services(tmp_path / "source")
    original = upload(prep.datasets, 20)
    crop = prep.datasets.crop(Crop(asset_id=original["id"], start_frame=0, end_frame=96000))
    manifest = dict(
        name="crop", items=[dict(id="item", exercise="sound_matter", asset_ids=[crop["id"]])]
    )
    ds = prep.datasets.freeze(
        FreezeDataset(**manifest, expected=prep.datasets.preview(manifest)["sha256"])
    )
    raw, _ = assemble_dataset(prep.evaluations, ds["id"])
    _, e, packages, target = receiving(tmp_path / "target")
    archive = packages.import_copy(raw, packages.preview_import(raw)["expected"])
    req = Provision(package_id=archive["id"], name="copy", rights_attestation=True)
    plan = target.provision_preview(req)
    assert plan["capacity"]["new_artifacts"] == {
        "audio_assets": 2,
        "audio_publications": 2,
        "datasets": 1,
        "provisions": 1,
    }
    req.expected = plan["sha256"]
    obj, attr = (e.store, "save") if method == "receipt" else (target.datasets, method)
    real = getattr(obj, attr)

    def interrupted(*args, **kwargs):
        result = real(*args, **kwargs)
        if method != "receipt" or args[0] == "provisions":
            raise OSError("after atomic write")
        return result

    monkeypatch.setattr(obj, attr, interrupted)
    partial = target.provision(req)
    assert partial["execution_started"] is False
    if method == "receipt":
        assert partial["status"] == "complete" and partial["receipt"]
    else:
        assert partial["status"] == "partial"
        assert len(partial["completed"]) == (1 if method == "upload" else 2)
        assert (partial["dataset"] is not None) == (method == "freeze")
    monkeypatch.setattr(obj, attr, real)
    assert target.provision_preview(req)["sha256"] == req.expected
    result = target.provision(req)
    assert result["status"] == "complete"
    assert target.provision(req) == result
    assert len(e.store.list("datasets")[0]) == len(e.store.list("provisions")[0]) == 1


def test_maximum_audio_batch_crosses_http_and_safe_validation_paths(tmp_path):
    import base64
    import io
    import wave

    from test_eval_phase12 import file_request

    _, prep, _, _ = services(tmp_path)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0" * (8 * 1024 * 1024 - 44))
    assert len(buffer.getvalue()) == 8 * 1024 * 1024
    files = [
        dict(file_request(str(n)), content_base64=base64.b64encode(buffer.getvalue()).decode())
        for n in range(3)
    ]
    client = router(prep)
    response = client.post(
        BASE + "/preparation/audio/preview", headers=HEADERS, json={"files": files}
    )
    assert response.status_code == 200, response.text
    files.append(file_request("over decoded maximum"))
    assert client.post(
        BASE + "/preparation/audio/preview", headers=HEADERS, json={"files": files}
    ).status_code in (409, 413)
    files = [dict(file_request(), rights="SECRET_INVALID_VALUE")]
    response = client.post(
        BASE + "/preparation/audio/preview", headers=HEADERS, json={"files": files}
    )
    assert response.status_code == 422 and "files.1.rights" in response.text
    assert "SECRET" not in response.text
    assert (
        client.post(
            BASE + "/preparation/audio/preview",
            headers=HEADERS,
            content=b" " * (33 * 1024 * 1024 + 1),
        ).status_code
        == 413
    )


def test_filtered_reference_page_checks_dataset_once_and_reports_partial(tmp_path, monkeypatch):
    col, prep, _, ds = services(tmp_path)
    criterion = next(iter(rubric("sound_matter")["criteria"]))
    for n in range(25):
        r = reference(ds, str(n), str(n))
        r["assertions"][0].update(id=criterion, criterion=criterion)
        prep.evaluations.reference_for_dataset(ds["id"], Reference(**r))
    prep.evaluations.store.path("references", "f" * 32).write_text("broken")
    reads, real = [], prep.datasets.read

    def counted(identifier):
        reads.append(identifier)
        return real(identifier)

    monkeypatch.setattr(prep.datasets, "read", counted)
    page = col.page("references", dataset_id=ds["id"], item_id="item", independent=True)
    assert page["total"] == 25 and len(page["rows"]) == 20
    assert page["discovery_unavailable"] == 1 and reads == [ds["id"]]
    second = col.page(
        "references",
        dataset_id=ds["id"],
        item_id="item",
        independent=True,
        offset=20,
        cohort=page["cohort"],
    )
    assert len(second["rows"]) == 5
    assert not set(r["id"] for r in page["rows"]) & set(r["id"] for r in second["rows"])


def test_batch_receipt_recovers_row_when_write_response_is_lost(tmp_path, monkeypatch):
    from test_eval_phase12 import file_request

    from khipu.benchmark.preparation import AudioBatch

    _, prep, _, _ = services(tmp_path)
    req = AudioBatch(files=[file_request("first"), file_request("second")])
    req.expected = prep.audio_preview(req)["sha256"]
    real = prep.datasets.upload

    def interrupted(value):
        real(value)
        raise OSError("response lost after write")

    monkeypatch.setattr(prep.datasets, "upload", interrupted)
    result = prep.audio_save(req)
    assert result["status"] == "partial" and len(result["rows"]) == result["remaining"] == 1
    monkeypatch.setattr(prep.datasets, "upload", real)
    req.expected = prep.audio_preview(req)["sha256"]
    assert prep.audio_save(req)["status"] == "complete"


@pytest.mark.parametrize(
    "exercise", ["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]
)
def test_four_exercise_history_extension_and_provision(tmp_path, exercise):
    from test_eval_evaluations import review
    from test_eval_phase11 import reviewed_choices, save_comparison

    from khipu.benchmark.preparation import Preparation
    from khipu.benchmark.study_packages import StudyPackages, assemble_study

    s, row, _, _, ds, e, _ = matrix(tmp_path / "source", exercise)
    selected = reviewed_choices(s, row)
    comparison = save_comparison(s, selected)
    packages = StudyPackages(e, s)
    archive = packages.data_export(ds["id"], packages.data_preview(ds["id"])["sha256"])
    raw = packages.download(archive["id"])
    study_raw, _ = assemble_study(s, comparison["id"])
    # Extend the same dataset after saving both snapshots.
    ref = e.store.list("references")[0][0]["body"]
    extra = {k: ref[k] for k in ("item_id", "assertions")}
    e.reference_for_dataset(
        ds["id"], Reference(**extra, author="later-curator", idempotency_key="later")
    )
    review(
        e,
        selected.choices[0].evaluation_id,
        reviewer="later-reviewer",
        value=3,
        **({"prediction": "undetermined"} if exercise == "fart" else {}),
    )
    assert packages.download(archive["id"]) == raw
    assert packages.detail(archive["id"])["quality_eligible"] is False
    assert packages.data_preview(ds["id"])["sha256"] != digest(raw)
    assert assemble_study(s, comparison["id"])[0] == study_raw
    local = Preparation(e, packages)
    req = Provision(package_id=archive["id"], name="local copy", rights_attestation=True)
    req.expected = local.provision_preview(req)["sha256"]
    assert local.provision(req)["status"] == "complete"
    _, _, target_packages, target = receiving(tmp_path / "target")
    imported = target_packages.import_copy(raw, target_packages.preview_import(raw)["expected"])
    req = Provision(package_id=imported["id"], name="new workspace", rights_attestation=True)
    req.expected = target.provision_preview(req)["sha256"]
    result = target.provision(req)
    assert result["status"] == "complete" and result["execution_started"] is False
    assert target_packages.download(imported["id"]) == raw
    assert replay_study(study_raw)["report"]["study_comparison"]["body"] == comparison["body"]
