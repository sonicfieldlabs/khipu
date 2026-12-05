"""Generated inputs and retained fixture receipts; no live owners or personal audio."""

import base64
import io
import sys
import wave

import pytest
from fastapi import HTTPException
from test_benchmark import Reads, put, run
from test_eval_campaigns import engine, freeze, settle
from test_eval_evaluations import evaluation, review, selected

from khipu.benchmark.data_packages import DataPackages, assemble_dataset, replay_dataset
from khipu.benchmark.dataset_evaluations import DatasetEvaluations
from khipu.benchmark.datasets import Crop, Datasets, FreezeDataset, Upload
from khipu.benchmark.evaluations import Reference
from khipu.benchmark.retrospective import Mapping, Retrospective
from khipu.benchmark.service import BenchmarkService
from khipu.benchmark.sources import digest


def audio(seconds=12, sample=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(sample.to_bytes(2, "little", signed=True) * (8000 * seconds))
    return out.getvalue()


def upload(d, seconds=12, sample=1, records=None):
    return d.upload(
        Upload(
            name="Generated test",
            content_base64=base64.b64encode(audio(seconds, sample)).decode(),
            source="test generator",
            rights="generated_fixture",
            rights_note="Synthetic local test bytes",
            record_ids=records or [],
        )
    )


def setup(root, exercise="sound_matter", records=None):
    c = engine(root)
    reads = Reads()
    d = Datasets(root, c.workspace, reads)
    c.datasets = d
    assets = [
        upload(
            d,
            20 if exercise == "soundscape_to_text" else 2 if exercise == "fart" else 12,
            n,
            records,
        )
        for n in range(1, 4 if exercise == "acousmatic_contract" else 2)
    ]
    request = dict(
        name="Generated corpus",
        items=[
            dict(
                id="item",
                exercise=exercise,
                asset_ids=[a["id"] for a in assets],
                roles=["authentic", "constructed", "near_foil"] if len(assets) == 3 else [],
            )
        ],
    )
    p = d.preview(request)
    dataset = d.freeze(FreezeDataset(**request, expected=p["sha256"]))
    retro = Retrospective(BenchmarkService(root, reads, c.workspace), d)
    return c, d, dataset, DatasetEvaluations(c, retro), reads


def test_native_dataset_review_replay(tmp_path):
    c, d, dataset, e, _ = setup(tmp_path)
    preset = d.preset(dataset["id"], "sound_matter")
    cid = freeze(c, preset["configuration"])
    c.start(cid)
    settle(c)
    s = selected(c, cid, "sound_matter")
    task = e.preview(s)["plan"]
    ref = e.reference_for_dataset(
        dataset["id"],
        Reference(
            item_id="item",
            author="curator",
            assertions=[
                dict(
                    id=k,
                    clip_id=task["spec"]["clip_id"],
                    criterion=k,
                    text="Synthetic assertion",
                    basis="synthetic_generator",
                    source="test generator",
                )
                for k in task["task"]["rubric"]["criteria"]
            ],
            idempotency_key="ref",
        ),
    )
    s.reference_id = ref["id"]
    ev = evaluation(e, s)
    r = review(e, ev["id"], value=4)
    assert r["body"]["evidence_class"] == "fixture"
    assert r["body"]["result"]["score"] == 100
    raw, report = assemble_dataset(e, dataset["id"])
    assert report["counts"]["reviews"] == 1
    assert replay_dataset(raw)["report"]["reviews"][0] == r
    other, _, _, other_e, _ = setup(tmp_path / "other")
    archive = DataPackages(other_e)
    p = archive.preview_import(raw)
    saved = archive.import_copy(raw, p["expected"])
    assert archive.download(saved["id"]) == raw
    assert not other.store.path(cid, "events.jsonl").exists()
    d.blob_path(task["spec"]["input_sha256"]).unlink()
    with pytest.raises(HTTPException):
        e.read(ev["id"])


def test_retrospective_revocation_and_reimport(tmp_path):
    c, d, dataset, e, reads = setup(tmp_path, records=["owner-a"])
    payload = run("retained", record_id="owner-a")
    payload["results"]["summary"] = "Generated retained response"
    payload["results"]["pass_provenance"][0]["api_key"] = "not retained"
    put(tmp_path, "runs", "retained", payload)
    receipt = e.retrospective.service.activity()["rows"][0]
    options = e.retrospective.options(receipt["key"], receipt["sha256"])
    mapping = Mapping(
        dataset_id=dataset["id"],
        item_id="item",
        clip_id=dataset["body"]["items"][0]["asset_ids"][0],
        receipt_key=receipt["key"],
        receipt_sha256=receipt["sha256"],
        response_path=options["responses"][0]["path"],
        binding_note="Generated test association only",
    )
    preview = e.retrospective.preview(mapping)
    assert "not retained" not in str(preview)
    observation = d.store.save("observations", preview["plan"], preview["sha256"])
    p = e.observation_preview(observation)
    ev = e.store.save("evaluations", p["plan"], "retro")
    result = review(e, ev["id"])
    assert result["body"]["evidence_class"] == "observational"
    assert result["body"]["result"]["score"] is None
    raw, report = assemble_dataset(e, dataset["id"])
    assert report["campaigns"] == 0 and report["counts"]["observations"] == 1
    assert replay_dataset(raw, reads)["report"]["reviews"][0] == result
    reads.denied = True
    for action in (
        lambda: e.read(ev["id"]),
        lambda: replay_dataset(raw, reads),
        lambda: assemble_dataset(e, dataset["id"]),
    ):
        with pytest.raises(HTTPException):
            action()
    reads.denied = False
    payload["results"]["summary"] = "changed"
    put(tmp_path, "runs", "retained", payload)
    with pytest.raises(HTTPException):
        e.read(ev["id"])


def test_crop_membership_and_owner_identity(tmp_path):
    c, d, dataset, _, _ = setup(tmp_path)
    source = upload(d, 20)
    crop = d.crop(Crop(asset_id=source["id"], start_frame=8000, end_frame=104000))
    assert crop["body"]["duration_seconds"] == 12
    request = dict(
        name="Cropped", items=[dict(id="crop", exercise="sound_matter", asset_ids=[crop["id"]])]
    )
    p = d.preview(request)
    ds = d.freeze(FreezeDataset(**request, expected=p["sha256"]))
    raw, _ = assemble_dataset(DatasetEvaluations(c), ds["id"])
    assert replay_dataset(raw)["report"]["counts"]["audio_assets"] == 2
    assert Datasets(tmp_path, {**c.workspace, "generation": "next"}).read(dataset["id"]) == dataset
    with pytest.raises(HTTPException):
        Datasets(tmp_path, {"id": "foreign"}).read(dataset["id"])
    d.blob_path(source["body"]["sha256"]).unlink()
    with pytest.raises(HTTPException):
        d.read(ds["id"])


@pytest.mark.parametrize(
    "exercise", ["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]
)
def test_exercise_dataset_bounds(tmp_path, exercise):
    c, d, dataset, e, _ = setup(tmp_path, exercise)
    preset = d.preset(dataset["id"], exercise)
    cid = freeze(c, preset["configuration"])
    c.start(cid)
    settle(c)
    assert c.detail(cid)["status"] == "complete"
    ev = evaluation(e, selected(c, cid, exercise))
    assert review(e, ev["id"])["body"]["result"]["score"] is None
    raw, _ = assemble_dataset(e, dataset["id"])
    assert replay_dataset(raw)["report"]["counts"]["evaluations"] == 1
    assert d.preset(dataset["id"], exercise)["configuration"]["suite"] == "dataset-" + dataset["id"]
    request = {k: dataset["body"][k] for k in ("name", "description", "items")}
    request["items"][0]["asset_ids"].append(request["items"][0]["asset_ids"][0])
    with pytest.raises((HTTPException, ValueError)):
        d.preview(request)
    with pytest.raises(HTTPException):
        d.upload(
            Upload(
                name="bad",
                content_base64=base64.b64encode(b"bad").decode(),
                source="test",
                rights="generated_fixture",
                rights_note="fixture",
            )
        )


def test_api_dataset_audio_retrospective_and_historical(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu.benchmark.api import build_router
    from khipu.benchmark.imports import ImportStore, example
    from khipu.playback import install_playback_gate

    c, d, dataset, e, reads = setup(tmp_path)
    svc = e.retrospective.service
    app = FastAPI()
    install_playback_gate(app, "/api/owner")
    app.include_router(build_router({}, service=svc, campaigns=c))
    client = TestClient(app, client=("127.0.0.1", 1))
    base = "/api/owner/benchmark"
    headers = {"Origin": "http://testserver"}
    raw = audio()
    request = dict(
        name="API generated",
        source="test generator",
        rights="generated_fixture",
        rights_note="Test only",
        content_base64=base64.b64encode(raw).decode(),
    )
    assert client.post(base + "/datasets/audio", json=request).status_code == 403
    assert client.post(base + "/datasets/audio", json=request, headers=headers).status_code == 200
    assert (
        client.post(
            base + "/datasets/audio", json={**request, "rights": "unknown"}, headers=headers
        ).status_code
        == 422
    )
    item = dataset["body"]["items"][0]
    url = f"{base}/audio/datasets/{dataset['id']}/{item['id']}/{item['asset_ids'][0]}?expected={dataset['sha256']}"
    assert client.get(url).status_code == 403
    client.post("/api/owner/playback-session", headers=headers)
    assert client.get(url).content == raw
    assert client.get(url.replace(dataset["sha256"], "0" * 64)).status_code == 409
    payload = run("observed")
    payload["results"]["summary"] = "Generated response for API test"
    put(tmp_path, "runs", "observed", payload)
    row = svc.activity()["rows"][0]
    options = client.get(
        f"{base}/retrospective/{row['key']}/responses?expected={row['sha256']}"
    ).json()
    mapping = dict(
        dataset_id=dataset["id"],
        item_id=item["id"],
        clip_id=item["asset_ids"][0],
        receipt_key=row["key"],
        receipt_sha256=row["sha256"],
        response_path=options["responses"][0]["path"],
        binding_note="Synthetic association",
    )
    p = client.post(base + "/retrospective/preview", json=mapping, headers=headers)
    assert p.status_code == 200, p.text
    ev = client.post(
        base + "/retrospective?expected=" + p.json()["sha256"], json=mapping, headers=headers
    )
    assert ev.status_code == 200, ev.text
    task = client.get(f"{base}/evaluations/{ev.json()['id']}/task").json()
    assert task["text"] == payload["results"]["summary"]
    assert (
        client.get(f"{base}/audio/tasks/{ev.json()['id']}?expected={task['sha256']}").content == raw
    )
    exp = client.post(f"{base}/datasets/{dataset['id']}/export/preview", headers=headers)
    assert exp.status_code == 200, exp.text
    saved = client.post(
        f"{base}/datasets/{dataset['id']}/export?expected={exp.json()['sha256']}", headers=headers
    )
    assert saved.status_code == 200, saved.text
    assert client.get(f"{base}/packages/{saved.json()['id']}/readiness").status_code == 409
    source = example()
    imports = ImportStore(tmp_path, reads)
    from khipu.benchmark.imports import canonical

    p = imports.preview(canonical(source))["projection"]
    imports.save(canonical(source), p["key"])
    result = client.get(f"{base}/historical/{p['key']}/responses?limit=1")
    assert result.status_code == 200, result.text
    assert len(result.json()["records"]) <= 1 and result.json()["quality_eligible"] is False
    assert client.get(f"{base}/historical/{p['key']}/bad").status_code == 404


def test_dataset_package_rejects_rehashed_score_tamper_and_paths(tmp_path):
    import json

    from khipu.benchmark.imports import canonical

    c, _, dataset, e, _ = setup(tmp_path)
    cid = freeze(c, dict(suite="dataset-" + dataset["id"], exercises=["sound_matter"]))
    c.start(cid)
    settle(c)
    ev = evaluation(e, selected(c, cid, "sound_matter"))
    review(e, ev["id"])
    raw, _ = assemble_dataset(e, dataset["id"])
    for change in ("score", "path", "resources"):
        package = json.loads(raw)
        if change == "score":
            artifact = next(a for a in package["artifacts"] if a["name"].startswith("reviews/"))
            row = json.loads(base64.b64decode(artifact["content_base64"]))
            row["body"]["result"]["score"] = 100
            row["sha256"] = digest(canonical({k: v for k, v in row.items() if k != "sha256"}))
            content = canonical(row)
            artifact.update(
                sha256=digest(content), content_base64=base64.b64encode(content).decode()
            )
        elif change == "path":
            package["artifacts"][0]["name"] = "../../unsafe"
        else:
            package["artifacts"] = [
                a for a in package["artifacts"] if not a["name"].startswith("resources/")
            ]
        package["sha256"] = digest(canonical({k: v for k, v in package.items() if k != "sha256"}))
        with pytest.raises(HTTPException):
            replay_dataset(canonical(package))


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox qualification")
def test_real_worker_uses_custom_input_without_curator_metadata(tmp_path):
    from khipu.benchmark.executor import ConformanceExecutor

    c, d, dataset, e, _ = setup(tmp_path)
    c.executor = ConformanceExecutor(tmp_path)
    cid = freeze(
        c,
        dict(
            suite="dataset-" + dataset["id"],
            exercises=["sound_matter"],
            conditions=["native", "guided", "instrumented"],
        ),
    )
    c.start(cid)
    settle(c)
    assert c.detail(cid)["status"] == "complete"
    state, _ = c.store.read(cid)
    for trial in state["trials"].values():
        request = str(trial["spec"]["envelope"])
        assert "Generated corpus" not in request and "test generator" not in request
        assert trial["spec"]["input_sha256"] == digest(audio())
    ev = evaluation(e, selected(c, cid, "sound_matter"))
    assert e.task(ev["id"])["text"]


def test_retrospective_transitive_dependencies_survive_archive(tmp_path):
    import sqlite3

    c, d, dataset, e, reads = setup(tmp_path)
    parent = run("parent", run_ids=["child"])
    parent["results"]["summary"] = "Generated text dependent on a linked receipt"
    put(tmp_path, "runs", "parent", parent)
    put(tmp_path, "runs", "child", run("child", record_id="indirect-owner"))
    source = next(r for r in e.retrospective.service.activity()["rows"] if r["id"] == "parent")
    mapping = Mapping(
        dataset_id=dataset["id"],
        item_id="item",
        clip_id=dataset["body"]["items"][0]["asset_ids"][0],
        receipt_key=source["key"],
        receipt_sha256=source["sha256"],
        response_path=["results", "summary"],
        binding_note="Software test",
    )
    p = e.retrospective.preview(mapping)
    assert p["plan"]["record_ids"] == ["indirect-owner"]
    assert p["plan"]["linked_receipt_bindings"][0]["id"] == "child"
    observation = d.store.save("observations", p["plan"], p["sha256"])
    e.store.save("evaluations", e.observation_preview(observation)["plan"], "dependent")
    raw, _ = assemble_dataset(e, dataset["id"])
    reads.denied = True
    with pytest.raises(HTTPException):
        replay_dataset(raw, reads)
    with pytest.raises(HTTPException):
        e.retrospective.read(observation["id"])
    reads.denied = False
    from khipu.benchmark.sources import SOURCES

    spec = next(s for s in SOURCES if s.name == "runs")
    with sqlite3.connect(tmp_path / spec.path) as db:
        db.execute(f'DELETE FROM "{spec.table}" WHERE id=?', ("child",))
    with pytest.raises(HTTPException):
        e.retrospective.read(observation["id"])
