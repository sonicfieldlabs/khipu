"""Phase 12 collection/preparation checks use generated local fixtures only."""

import base64
from pathlib import Path

import pytest
from fastapi import HTTPException
from test_eval_phase10 import audio, setup, upload
from test_eval_phase11 import choice, matrix, save_comparison

from khipu.benchmark.collections import Collections, measure
from khipu.benchmark.data_packages import assemble_dataset
from khipu.benchmark.datasets import Crop, Datasets, FreezeDataset, Upload
from khipu.benchmark.preparation import AudioBatch, Preparation, Provision, ReferenceBatch
from khipu.benchmark.retention import RemoveCopies, Retention
from khipu.benchmark.studies import Studies
from khipu.benchmark.study_packages import StudyPackages


def services(root):
    c, d, ds, e, reads = setup(root)
    s = Studies(e)
    p = StudyPackages(e, s)
    return Collections(e, s, p), Preparation(e, p), p, ds


def file_request(name="generated"):
    return dict(
        name=name,
        source="test generator",
        rights="generated_fixture",
        rights_note="test only",
        content_base64=base64.b64encode(audio()).decode(),
    )


def test_page_reads_only_selected_sources_and_rejects_stale_cohort(tmp_path, monkeypatch):
    col, prep, p, ds = services(tmp_path)
    for n in range(45):
        prep.datasets.upload(Upload(**file_request(str(n))))
    calls = []
    original = prep.datasets.asset_summary

    def read(identifier):
        calls.append(identifier)
        return original(identifier)

    monkeypatch.setattr(prep.datasets, "asset_summary", read)
    first = col.page("audio_assets", limit=10)
    assert first["total"] == 46 and len(calls) == 10 and first["has_more"]
    second = col.page("audio_assets", offset=10, limit=10, cohort=first["cohort"])
    assert not {r["id"] for r in first["rows"]} & {r["id"] for r in second["rows"]}
    prep.datasets.upload(Upload(**file_request("new")))
    with pytest.raises(HTTPException, match="Collection changed"):
        col.page("audio_assets", offset=20, cohort=first["cohort"])
    with pytest.raises(HTTPException):
        col.page("audio_assets", limit=21)


def test_page_withholds_missing_source_and_capacity_never_reads_audio(tmp_path, monkeypatch):
    col, prep, p, ds = services(tmp_path)
    row, raw = prep.datasets.asset(ds["body"]["items"][0]["asset_ids"][0])
    original = Path.read_bytes

    def metadata_only(path):
        raise AssertionError("Capacity must not read file contents")

    monkeypatch.setattr(Path, "read_bytes", metadata_only)
    report = col.capacity()
    assert next(r for r in report["collections"] if r["kind"] == "audio_bytes")["bytes"] == len(raw)
    monkeypatch.setattr(Path, "read_bytes", original)
    prep.datasets.blob_path(row["body"]["sha256"]).unlink()
    page = col.page("datasets")
    assert page["rows"] == [] and page["unavailable"] == 1


def test_locator_and_capacity_skip_symlinks_without_disclosing_target(tmp_path):
    col, prep, p, ds = services(tmp_path)
    external = tmp_path / "secret"
    external.write_text("private canary")
    prep.datasets.store.path("datasets", "a" * 32).symlink_to(external)
    page = col.page("datasets")
    assert page["invalid_locators"] == 1 and page["total"] == 1
    assert col.capacity()["partial"]
    assert external.read_text() == "private canary"


def test_metadata_scan_handles_an_entry_removed_concurrently(tmp_path, monkeypatch):
    col, prep, p, ds = services(tmp_path)

    class Vanished:
        name = "a" * 32 + ".json"

        def stat(self, **kwargs):
            raise FileNotFoundError("removed during scan")

    class Scan:
        def __enter__(self):
            return iter([Vanished()])

        def __exit__(self, *args):
            pass

    monkeypatch.setattr("khipu.benchmark.collections.os.scandir", lambda path: Scan())
    with pytest.raises(HTTPException, match="Collection changed during scan") as error:
        col.inventory("datasets")
    assert error.value.status_code == 409
    report = measure(tmp_path, "datasets", suffix=".json", count_limit=2000)
    assert report["partial"] and report["skipped"] == 1 and report["count"] == 0


def test_audio_batch_validates_every_file_before_writing_and_resumes(tmp_path):
    col, prep, p, ds = services(tmp_path)
    before = col.inventory("audio_assets")
    invalid = AudioBatch(
        files=[file_request("one"), {**file_request("bad"), "content_base64": "not base64"}]
    )
    with pytest.raises(HTTPException):
        prep.audio_preview(invalid)
    assert col.inventory("audio_assets") == before
    request = AudioBatch(files=[file_request("one"), file_request("two")])
    planned = prep.audio_preview(request)
    assert col.inventory("audio_assets") == before
    with pytest.raises(HTTPException):
        prep.audio_save(request)
    request.expected = planned["sha256"]
    result = prep.audio_save(request)
    assert result["status"] == "complete" and len(result["rows"]) == 2
    request.expected = prep.audio_preview(request)["sha256"]
    assert prep.audio_save(request)["rows"] == result["rows"]


def reference(ds, author, key):
    return dict(
        item_id="item",
        author=author,
        assertions=[
            dict(
                id="grounding",
                clip_id=ds["body"]["items"][0]["asset_ids"][0],
                criterion="grounding",
                text="Generated audible source",
                basis="synthetic_generator",
                source="Test",
            )
        ],
        idempotency_key=key,
    )


def test_reference_batch_and_adjudication_keep_independent_lineage(tmp_path):
    col, prep, p, ds = services(tmp_path)
    # Use an actual exercise criterion rather than a fixture's assumed name.
    from khipu.benchmark.rubrics import rubric

    criterion = next(iter(rubric("sound_matter")["criteria"]))
    refs = [reference(ds, name, name) for name in ("curator-a", "curator-b")]
    for r in refs:
        r["assertions"][0].update(id=criterion, criterion=criterion)
    request = ReferenceBatch(dataset_id=ds["id"], references=refs)
    planned = prep.reference_preview(request)
    assert col.page("references")["total"] == 0
    request.expected = planned["sha256"]
    saved = prep.reference_save(request)
    parents = [r["id"] for r in saved["rows"]]
    adjudication = {
        **refs[0],
        "author": "curator-c",
        "idempotency_key": "adjudication",
        "parents": parents,
        "adjudication": "Reconciled the two independent generated assertions",
    }
    req = ReferenceBatch(dataset_id=ds["id"], references=[adjudication])
    req.expected = prep.reference_preview(req)["sha256"]
    result = prep.reference_save(req)
    assert result["rows"][0]["body"]["parents"] == parents
    adjudication["author"] = "curator-a"
    with pytest.raises(HTTPException, match="Independent"):
        prep.reference_preview(ReferenceBatch(dataset_id=ds["id"], references=[adjudication]))


def test_reference_batch_invalid_tail_writes_nothing(tmp_path):
    col, prep, p, ds = services(tmp_path)
    request = ReferenceBatch(
        dataset_id=ds["id"], references=[reference(ds, "a", "a"), reference(ds, "b", "b")]
    )
    request.references[-1].assertions[0].clip_id = "foreign"
    with pytest.raises(HTTPException):
        prep.reference_preview(request)
    assert col.page("references")["total"] == 0


def receiving(root, identifier="destination"):
    from test_benchmark import Reads
    from test_eval_campaigns import engine

    from khipu.benchmark.dataset_evaluations import DatasetEvaluations

    c = engine(root, workspace={"id": identifier, "generation": "one"})
    c.datasets = Datasets(root, c.workspace, Reads())
    e = DatasetEvaluations(c)
    s = Studies(e)
    p = StudyPackages(e, s)
    return c, e, p, Preparation(e, p)


def test_cross_workspace_provision_is_explicit_preserves_crops_and_never_copies_scores(tmp_path):
    col, prep, packages, ds = services(tmp_path / "source")
    origin = upload(prep.datasets, 20)
    cropped = prep.datasets.crop(Crop(asset_id=origin["id"], start_frame=0, end_frame=96000))
    manifest = dict(
        name="Cropped source",
        items=[dict(id="crop", exercise="sound_matter", asset_ids=[cropped["id"]])],
    )
    ds = prep.datasets.freeze(
        FreezeDataset(**manifest, expected=prep.datasets.preview(manifest)["sha256"])
    )
    raw, _ = assemble_dataset(prep.evaluations, ds["id"])
    c, e, p, target = receiving(tmp_path / "target")
    archive = p.import_copy(raw, p.preview_import(raw)["expected"])
    assert not target.datasets.store.path("datasets").exists()
    request = Provision(package_id=archive["id"], name="Provisioned pilot", rights_attestation=True)
    preview = target.provision_preview(request)
    assert not target.datasets.store.path("datasets").exists()
    assert preview["plan"]["source_workspace"]["id"] != preview["plan"]["target_workspace"]["id"]
    request.expected = preview["sha256"]
    result = target.provision(request)
    made = result["dataset"]
    assert made["workspace"]["id"] == "destination"
    assert not result["execution_started"] and c.list()["campaigns"] == []
    assert e.store.list("reviews")[0] == [] and e.store.list("references")[0] == []
    asset = target.datasets.asset(made["body"]["items"][0]["asset_ids"][0])[0]
    assert asset["body"]["transform"] == cropped["body"]["transform"]
    assert len(asset["body"]["parents"]) == 1
    assert target.provision(request) == result
    assert (
        target.datasets.preset(made["id"], "sound_matter")["configuration"]["suite"]
        == "dataset-" + made["id"]
    )


def test_provision_requires_current_preview_and_rights(tmp_path):
    col, prep, p, ds = services(tmp_path / "source")
    raw, _ = assemble_dataset(prep.evaluations, ds["id"])
    c, e, target, op = receiving(tmp_path / "target")
    archive = target.import_copy(raw, target.preview_import(raw)["expected"])
    req = Provision(package_id=archive["id"], name="Copy", rights_attestation=False)
    with pytest.raises(HTTPException):
        op.provision_preview(req)
    req.rights_attestation = True
    req.expected = op.provision_preview(req)["sha256"]
    req.name = "Changed"
    with pytest.raises(HTTPException, match="changed"):
        op.provision(req)
    assert not e.store.path("datasets").exists()


def test_retention_stale_preview_never_deletes_sources_or_other_copies(tmp_path):
    col, prep, p, ds = services(tmp_path)
    report = p.data_preview(ds["id"])
    saved = p.data_export(ds["id"], report["sha256"])
    retention = Retention(p)
    req = RemoveCopies(package_ids=[saved["id"]])
    planned = retention.preview(req)
    source = prep.datasets.asset(ds["body"]["items"][0]["asset_ids"][0])[1]
    p.file(saved["id"]).write_bytes(p.file(saved["id"]).read_bytes() + b" ")
    req.expected = planned["sha256"]
    with pytest.raises(HTTPException, match="changed"):
        retention.remove(req)
    assert p.file(saved["id"]).exists()
    req.expected = retention.preview(req)["sha256"]
    result = retention.remove(req)
    assert not result["original_sources_removed"] and not p.file(saved["id"]).exists()
    assert prep.datasets.asset(ds["body"]["items"][0]["asset_ids"][0])[1] == source


def test_study_policy_remains_compatible_with_new_collections(tmp_path):
    s, row, c, d, ds, e, _ = matrix(tmp_path)
    comparison = save_comparison(s, choice(s, row))
    p = StudyPackages(e, s)
    col = Collections(e, s, p)
    page = col.page("study_comparisons")
    assert page["rows"][0]["id"] == comparison["id"]
    assert set(page["rows"][0]["body"]) == {"configuration"}
    assert s.comparison(comparison["id"]) == comparison


def test_api_capacity_pages_batches_and_unsafe_origin(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu.benchmark.api import build_router

    col, prep, p, ds = services(tmp_path)
    app = FastAPI()
    app.include_router(
        build_router(
            {}, service=prep.evaluations.retrospective.service, campaigns=prep.evaluations.campaigns
        )
    )
    client = TestClient(app, client=("127.0.0.1", 1))
    base = "/api/owner/benchmark"
    headers = {"Origin": "http://testserver"}
    assert client.get(base + "/capacity").json()["configured"]
    assert client.get(base + "/datasets").json()["dataset_page"]["total"] == 1
    assert client.get(base + "/collections/audio_assets?limit=21").status_code == 422
    assert client.get(base + "/collections/../secrets").status_code == 404
    request = dict(files=[file_request("api fixture")])
    path = base + "/preparation/audio"
    assert client.post(path + "/preview", json=request).status_code == 403
    preview = client.post(path + "/preview", json=request, headers=headers).json()
    assert (
        client.post(
            path + "/save", json={**request, "expected": "0" * 64}, headers=headers
        ).status_code
        == 409
    )
    result = client.post(
        path + "/save", json={**request, "expected": preview["sha256"]}, headers=headers
    ).json()
    assert result["status"] == "complete"
    assert prep.evaluations.campaigns.list()["campaigns"] == []


def test_partial_batch_is_explicit_and_safe_to_retry(tmp_path, monkeypatch):
    col, prep, p, ds = services(tmp_path)
    request = AudioBatch(files=[file_request("first"), file_request("second")])
    request.expected = prep.audio_preview(request)["sha256"]
    original = prep.datasets.upload

    def fail_second(value):
        if value.name == "second":
            raise OSError("fixture write interruption")
        return original(value)

    monkeypatch.setattr(prep.datasets, "upload", fail_second)
    result = prep.audio_save(request)
    assert result["status"] == "partial" and len(result["rows"]) == 1 and result["remaining"] == 1
    monkeypatch.setattr(prep.datasets, "upload", original)
    request.expected = prep.audio_preview(request)["sha256"]
    complete = prep.audio_save(request)
    assert complete["status"] == "complete" and complete["rows"][0] == result["rows"][0]


def test_provision_retains_permission_boundary_for_owner_linked_audio(tmp_path):
    from test_eval_phase10 import setup as linked_setup

    c, d, ds, e, reads = linked_setup(tmp_path / "source", records=["visible"])
    raw, _ = assemble_dataset(e, ds["id"])
    tc, te, target, prep = receiving(tmp_path / "target")
    saved = target.import_copy(raw, target.preview_import(raw)["expected"])
    request = Provision(package_id=saved["id"], name="No laundering", rights_attestation=True)
    with pytest.raises(HTTPException, match="Owner-linked"):
        prep.provision_preview(request)
    assert not te.store.path("datasets").exists()


def test_receipt_survives_source_generation_change_without_copying_owner_evidence(tmp_path):
    col, prep, p, ds = services(tmp_path / "source")
    raw, _ = assemble_dataset(prep.evaluations, ds["id"])
    c, e, target, op = receiving(tmp_path / "target")
    saved = target.import_copy(raw, target.preview_import(raw)["expected"])
    r = Provision(package_id=saved["id"], name="Reactivation", rights_attestation=True)
    r.expected = op.provision_preview(r)["sha256"]
    op.datasets.workspace["generation"] = "changed"
    with pytest.raises(HTTPException, match="changed"):
        op.provision(r)


def test_unconfigured_capacity_does_not_create_storage(tmp_path):
    from khipu.benchmark.campaigns import Campaigns
    from khipu.benchmark.dataset_evaluations import DatasetEvaluations

    e = DatasetEvaluations(Campaigns(None))
    s = Studies(e)
    p = StudyPackages(e, s)
    col = Collections(e, s, p)
    assert col.capacity()["configured"] is False
    assert col.page("datasets")["rows"] == []


def test_acousmatic_reference_adjudication_requires_three_independent_curators(tmp_path):
    from khipu.benchmark.rubrics import rubric

    c, d, ds, e, reads = setup(tmp_path, "acousmatic_contract")
    op = Preparation(e, StudyPackages(e, Studies(e)))
    criterion = next(iter(rubric("acousmatic_contract")["criteria"]))
    rows = []
    for name in ("one", "two", "three"):
        r = reference(ds, name, name)
        r["assertions"][0].update(id=criterion, criterion=criterion)
        batch = ReferenceBatch(dataset_id=ds["id"], references=[r])
        batch.expected = op.reference_preview(batch)["sha256"]
        rows.append(op.reference_save(batch)["rows"][0])
    r = {
        **r,
        "author": "four",
        "idempotency_key": "four",
        "parents": [x["id"] for x in rows[:2]],
        "adjudication": "Generated reconciliation rationale",
    }
    with pytest.raises(HTTPException, match="independent parents"):
        op.reference_preview(ReferenceBatch(dataset_id=ds["id"], references=[r]))
    r["parents"] = [x["id"] for x in rows]
    assert op.reference_preview(ReferenceBatch(dataset_id=ds["id"], references=[r]))["sha256"]


def test_repeated_provision_run_review_export_workflows_keep_prior_evidence(tmp_path):
    from test_eval_phase11 import reviewed_choices

    from khipu.benchmark.studies import FreezeStudy
    from khipu.benchmark.study_packages import assemble_study, replay_study

    col, prep, original, source = services(tmp_path / "origin")
    raw, _ = assemble_dataset(prep.evaluations, source["id"])
    retained = []
    for n in (1, 2):
        c, e, p, op = receiving(tmp_path / str(n), "destination-" + str(n))
        archive = p.import_copy(raw, p.preview_import(raw)["expected"])
        req = Provision(package_id=archive["id"], name="Pilot " + str(n), rights_attestation=True)
        req.expected = op.provision_preview(req)["sha256"]
        dataset = op.provision(req)["dataset"]
        assert c.list()["campaigns"] == [] and e.store.list("reviews")[0] == []
        s = p.studies
        config = dict(
            name="Repeated study",
            dataset_id=dataset["id"],
            comparison_type="process",
            exercises=["sound_matter"],
            seed=n,
            arms=[
                dict(id="a", name="Native", condition="native"),
                dict(id="b", name="Guided", condition="guided"),
            ],
        )
        row = s.freeze(FreezeStudy(**config, expected=s.preview(config)["sha256"]))
        s.start(row["id"])
        s.worker.join(10)
        result = save_comparison(s, reviewed_choices(s, row))
        raw, report = assemble_study(s, result["id"])
        assert replay_study(raw)["report"]["study_comparison"] == result
        retained.append((s, result))
    for s, result in retained:
        assert s.comparison(result["id"]) == result
    assert prep.datasets.read(source["id"]) == source
