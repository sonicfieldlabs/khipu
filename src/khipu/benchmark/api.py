"""Fixed local-owner routes; reads never create stores or run a model."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ..station_api import _admitted, _same_origin
from ..station_feed import OwnerReads
from . import catalog, presets, review_support
from .campaigns import Campaigns, Configuration, Freeze
from .classification import with_coverage
from .collections import Collections
from .comparison_view import evidence
from .dataset_evaluations import DatasetEvaluations
from .datasets import Crop, Datasets, FreezeDataset, Manifest, Upload
from .evaluations import (
    Choice,
    Comparison,
    EvaluationRequest,
    Reference,
    Review,
    Selection,
)
from .imports import MAX_BODY, ImportStore, example, parse
from .operational_studies import CompletePreparation, OperationalStudies
from .owner_adapter import inspect as inspect_adapter
from .portable import ExportRequest, ExportSelection
from .preparation import AUDIO_WIRE_LIMIT, AudioBatch, Preparation, Provision, ReferenceBatch
from .qualification import inspect_deployments
from .readiness import assess
from .retention import RemoveCopies, Retention
from .retrospective import Mapping, Retrospective
from .rubrics import rubric
from .service import BenchmarkService
from .sources import digest
from .studies import FreezeStudy, Matrix, SaveComparison, StudyChoice
from .study_packages import StudyPackages


def build_router(
    origins,
    workspace_context=None,
    service=None,
    transport=None,
    campaigns=None,
    workspace_registry=None,
):
    from ..state_paths import station_root

    root = workspace_context.paths["station"] if workspace_context else station_root()
    service = service or BenchmarkService(
        root, OwnerReads(origins), workspace_context.public() if workspace_context else None
    )
    imports = ImportStore(service.root, service.reads)
    campaigns = campaigns or Campaigns(service.root, service.workspace, transport)
    datasets = Datasets(service.root, campaigns.workspace, service.reads)
    campaigns.datasets = datasets
    retrospective = Retrospective(service, datasets)
    evaluations = DatasetEvaluations(campaigns, retrospective)

    def study_deployments():
        legacy = inspect_deployments(service.reads, service.workspace)
        adapter = inspect_adapter(service.reads, service.workspace)
        rows = {d["id"]: d for d in legacy["registered_deployments"]}
        rows.update(
            {d["id"]: {**d, "qualification": "advertised_only"} for d in adapter["deployments"]}
        )
        rows["khipu-conformance-v1"] = {
            "id": "khipu-conformance-v1",
            "qualification": "synthetic_conformance",
        }
        return {"deployments": list(rows.values()), "adapter": adapter, "inspection": legacy}

    studies = OperationalStudies(evaluations, study_deployments)
    packages = StudyPackages(evaluations, studies)
    collections = Collections(evaluations, studies, packages)
    preparation = Preparation(evaluations, packages)
    retention = Retention(packages)

    def boundary(request: Request):
        if not _admitted(request) or not _same_origin(request):
            raise HTTPException(403, "Eval answers Khipu's local owner pages only")
        if request.method == "POST" and request.headers.get("origin") != str(
            request.base_url
        ).rstrip("/"):
            raise HTTPException(403, "Eval changes require the same browser origin")

    router = APIRouter(prefix="/api/owner/benchmark", dependencies=[Depends(boundary)])

    @router.get("/storage")
    def storage_report():
        from .storage import report

        return report(datasets)

    @router.post("/storage/repair-preview")
    async def storage_preview(request: Request):
        from .storage import RepairPublications, preview_repair

        value = await configuration(request, RepairPublications)
        return await run_in_threadpool(preview_repair, datasets, value)

    @router.post("/storage/repair")
    async def storage_repair(request: Request):
        from .storage import RepairPublications, repair

        value = await configuration(request, RepairPublications)
        return await run_in_threadpool(repair, datasets, value)

    async def body(request, maximum=MAX_BODY):
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > maximum:
                raise HTTPException(413, "Request exceeds its size bound")
            chunks.append(chunk)
        return b"".join(chunks)

    async def configuration(request, model):
        try:
            return model.model_validate(parse(await body(request, 65536)))
        except (ValueError, ValidationError, RecursionError):
            raise HTTPException(422, "Invalid campaign configuration") from None

    async def evaluation_body(request, model):
        try:
            return model.model_validate(parse(await body(request, 262144)))
        except ValidationError as exc:
            raise HTTPException(422, validation_paths(exc)) from None
        except (ValueError, RecursionError):
            raise HTTPException(422, "Invalid evaluation JSON") from None

    def validation_paths(exc):
        # Never include Pydantic input/context/messages or unknown JSON keys.
        fields = {
            "files",
            "references",
            "assertions",
            "dataset_id",
            "name",
            "source",
            "rights",
            "rights_note",
            "content_base64",
            "record_ids",
            "item_id",
            "author",
            "idempotency_key",
            "parents",
            "adjudication",
            "id",
            "criterion",
            "clip_id",
            "text",
            "basis",
            "expected",
            "package_id",
            "rights_attestation",
        }
        paths = [
            ".".join(
                str(part + 1) if isinstance(part, int) else part if part in fields else "field"
                for part in error["loc"]
            )
            for error in exc.errors(include_input=False, include_context=False)[:8]
        ]
        return "Invalid fields (rows numbered from 1): " + ", ".join(paths)

    @router.get("/collections/{kind}")
    def collection_page(
        kind: str,
        offset: int = Query(0, ge=0, le=2000),
        limit: int = Query(20, ge=1, le=20),
        cohort: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
        dataset_id: str | None = Query(None, pattern=r"^[a-f0-9]{32}$"),
        item_id: str | None = Query(None, max_length=80),
        independent: bool = False,
    ):
        return collections.page(
            kind,
            offset=offset,
            limit=limit,
            cohort=cohort,
            dataset_id=dataset_id,
            item_id=item_id,
            independent=independent,
        )

    @router.get("/capacity")
    def eval_capacity():
        return collections.capacity()

    @router.post("/retention/preview")
    async def removal_preview(request: Request):
        return await run_in_threadpool(
            retention.preview, await evaluation_body(request, RemoveCopies)
        )

    @router.post("/retention/remove")
    async def remove_copies(request: Request):
        return await run_in_threadpool(
            retention.remove, await evaluation_body(request, RemoveCopies)
        )

    @router.post("/preparation/audio/preview")
    @router.post("/preparation/audio/save")
    async def audio_batch(request: Request):
        try:
            value = AudioBatch.model_validate(parse(await body(request, AUDIO_WIRE_LIMIT)))
        except ValidationError as exc:
            raise HTTPException(422, validation_paths(exc)) from None
        except (ValueError, RecursionError):
            raise HTTPException(422, "Invalid bounded audio batch JSON") from None
        method = (
            preparation.audio_preview
            if request.url.path.endswith("/preview")
            else preparation.audio_save
        )
        return await run_in_threadpool(method, value)

    @router.post("/preparation/references/preview")
    @router.post("/preparation/references/save")
    async def reference_batch(request: Request):
        value = await evaluation_body(request, ReferenceBatch)
        method = (
            preparation.reference_preview
            if request.url.path.endswith("/preview")
            else preparation.reference_save
        )
        return await run_in_threadpool(method, value)

    @router.post("/preparation/provision/preview")
    @router.post("/preparation/provision/save")
    async def dataset_provision(request: Request):
        value = await evaluation_body(request, Provision)
        method = (
            preparation.provision_preview
            if request.url.path.endswith("/preview")
            else preparation.provision
        )
        return await run_in_threadpool(method, value)

    @router.post("/study-deployments")
    def inspect_study_deployments():
        return study_deployments()

    @router.get("/studies")
    def study_list(
        offset: int = Query(0, ge=0, le=2000),
        comparison_offset: int = Query(0, ge=0, le=2000),
        cohort: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
        comparison_cohort: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    ):
        a = collections.page("studies", offset=offset, cohort=cohort)
        b = collections.page(
            "study_comparisons", offset=comparison_offset, cohort=comparison_cohort
        )
        return dict(
            studies=a["rows"],
            study_comparisons=b["rows"],
            unavailable=a["unavailable"] + b["unavailable"],
            studies_page={k: v for k, v in a.items() if k != "rows"},
            comparisons_page={k: v for k, v in b.items() if k != "rows"},
        )

    @router.post("/studies/preview")
    async def study_preview(request: Request):
        return await run_in_threadpool(studies.preview, await evaluation_body(request, Matrix))

    @router.post("/studies")
    async def study_freeze(request: Request):
        return await run_in_threadpool(studies.freeze, await evaluation_body(request, FreezeStudy))

    @router.get("/studies/{identifier}")
    def study_detail(identifier: str):
        return studies.detail(identifier)

    @router.post("/studies/{identifier}/start")
    def study_start(identifier: str):
        return studies.start(identifier)

    @router.post("/studies/{identifier}/prepare")
    async def study_prepare(identifier: str, request: Request):
        action = await evaluation_body(request, CompletePreparation)
        return await run_in_threadpool(studies.prepare, identifier, action.expected)

    @router.get("/studies/{identifier}/evidence")
    def study_evidence(identifier: str):
        return studies.evidence(identifier)

    @router.post("/study-comparisons/preview")
    async def study_comparison_preview(request: Request):
        value = await run_in_threadpool(
            studies.compare_preview, await evaluation_body(request, StudyChoice)
        )
        return await run_in_threadpool(with_coverage, value, evaluations, studies)

    @router.post("/study-comparisons")
    async def study_comparison_save(request: Request):
        value = await run_in_threadpool(
            studies.compare, await evaluation_body(request, SaveComparison)
        )
        return await run_in_threadpool(with_coverage, value, evaluations, studies)

    @router.get("/study-comparisons/{identifier}")
    def study_comparison_detail(identifier: str):
        return with_coverage(studies.comparison(identifier), evaluations, studies)

    @router.post("/study-comparisons/{identifier}/export/preview")
    def study_export_preview(identifier: str):
        return packages.study_export(identifier)

    @router.post("/study-comparisons/{identifier}/export")
    def study_export(identifier: str, expected: str = Query(pattern=r"^[a-f0-9]{64}$")):
        return packages.study_export(identifier, expected)

    @router.get("/datasets")
    def dataset_list(
        asset_offset: int = Query(0, ge=0, le=2000),
        dataset_offset: int = Query(0, ge=0, le=2000),
        asset_cohort: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
        dataset_cohort: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    ):
        a = collections.page("audio_assets", offset=asset_offset, cohort=asset_cohort)
        d = collections.page("datasets", offset=dataset_offset, cohort=dataset_cohort)
        return dict(
            audio_assets=a["rows"],
            datasets=d["rows"],
            audio_assets_unavailable=a["unavailable"],
            datasets_unavailable=d["unavailable"],
            audio_page={k: v for k, v in a.items() if k != "rows"},
            dataset_page={k: v for k, v in d.items() if k != "rows"},
        )

    @router.post("/datasets/audio")
    async def upload_audio(request: Request):
        try:
            value = Upload.model_validate(parse(await body(request, 12 * 1024 * 1024)))
        except (ValueError, RecursionError):
            raise HTTPException(422, "Invalid audio upload or provenance") from None
        return await run_in_threadpool(datasets.upload, value)

    @router.post("/datasets/crop")
    async def crop_audio(request: Request):
        return await run_in_threadpool(datasets.crop, await evaluation_body(request, Crop))

    @router.post("/datasets/preview")
    async def dataset_preview(request: Request):
        return await run_in_threadpool(datasets.preview, await evaluation_body(request, Manifest))

    @router.post("/datasets")
    async def dataset_freeze(request: Request):
        return await run_in_threadpool(
            datasets.freeze, await evaluation_body(request, FreezeDataset)
        )

    @router.get("/datasets/{identifier}")
    def dataset_detail(identifier: str):
        return datasets.read(identifier)

    @router.get("/datasets/{identifier}/presets/{exercise}")
    def dataset_preset(identifier: str, exercise: str):
        return datasets.preset(identifier, exercise)

    @router.post("/datasets/{identifier}/references")
    async def dataset_reference(identifier: str, request: Request):
        return await run_in_threadpool(
            evaluations.reference_for_dataset, identifier, await evaluation_body(request, Reference)
        )

    @router.get("/audio/datasets/{identifier}/{item}/{clip}")
    def dataset_audio(
        identifier: str, item: str, clip: str, expected: str = Query(pattern=r"^[a-f0-9]{64}$")
    ):
        with datasets.read_scope():
            if datasets.read(identifier)["sha256"] != expected:
                raise HTTPException(409, "Dataset changed; reopen it")
            return audition_response(datasets.input(identifier, item, clip)["audio"])

    @router.get("/retrospective/{key}/responses")
    def retained_responses(key: str, expected: str = Query(pattern=r"^[a-f0-9]{64}$")):
        return retrospective.options(key, expected)

    @router.post("/retrospective/preview")
    async def retrospective_preview(request: Request):
        return await run_in_threadpool(
            retrospective.preview, await evaluation_body(request, Mapping)
        )

    @router.post("/retrospective")
    async def retrospective_freeze(
        request: Request, expected: str = Query(pattern=r"^[a-f0-9]{64}$")
    ):
        mapping = await evaluation_body(request, Mapping)

        def save():
            value = retrospective.preview(mapping)
            if value["sha256"] != expected:
                raise HTTPException(409, "Retrospective mapping changed; preview again")
            source = datasets.store.save("observations", value["plan"], expected)
            prepared = evaluations.observation_preview(source)
            return evaluations.store.save(
                "evaluations", prepared["plan"], "retrospective-" + source["id"]
            )

        return await run_in_threadpool(save)

    @router.post("/datasets/{identifier}/export/preview")
    def dataset_export_preview(identifier: str):
        return packages.data_preview(identifier)

    @router.post("/datasets/{identifier}/export")
    def dataset_export(identifier: str, expected: str = Query(pattern=r"^[a-f0-9]{64}$")):
        return packages.data_export(identifier, expected)

    @router.get("/historical/{identifier}/{kind}")
    def historical_records(
        identifier: str,
        kind: str,
        offset: int = Query(0, ge=0, le=5000),
        limit: int = Query(20, ge=1, le=50),
    ):
        if kind not in {"responses", "scores", "trials"}:
            raise HTTPException(404, "Historical record kind unavailable")
        value = imports.get(identifier)
        rows = value["records"][kind]
        return {
            "records": rows[offset : offset + limit],
            "total": len(rows),
            "offset": offset,
            "has_more": offset + limit < len(rows),
            "origin": "historical_import",
            "quality_eligible": False,
            "schema": value["projection"].get("adapter"),
            "note": "Original historical schema and judgments; not native controlled results",
        }

    @router.post("/exports/preview")
    async def export_preview(request: Request):
        value = await configuration(request, ExportSelection)
        return await run_in_threadpool(packages.preview_export, value)

    @router.post("/exports")
    async def export_save(request: Request):
        value = await configuration(request, ExportRequest)
        return await run_in_threadpool(packages.export, value)

    async def uploaded(request, importing=False):
        try:
            value = parse(await body(request, MAX_BODY * 2 + 4096))
            if set(value) != ({"document", "expected"} if importing else {"document"}):
                raise ValueError()
            raw = value["document"].encode("utf-8")
            if len(raw) > MAX_BODY:
                raise ValueError()
            return raw, value.get("expected")
        except (ValueError, AttributeError, TypeError, RecursionError):
            raise HTTPException(422, "Invalid or oversized package upload") from None

    @router.post("/packages/import/preview")
    async def package_preview(request: Request):
        raw, _ = await uploaded(request)
        return await run_in_threadpool(packages.preview_import, raw)

    @router.post("/packages/import")
    async def package_import(request: Request):
        raw, expected = await uploaded(request, True)
        return await run_in_threadpool(packages.import_copy, raw, expected)

    @router.get("/packages")
    def package_list(
        offset: int = Query(0, ge=0, le=2000),
        cohort: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    ):
        page = collections.page("packages", offset=offset, cohort=cohort)
        return dict(
            packages=page["rows"],
            unavailable=page["unavailable"],
            page={k: v for k, v in page.items() if k != "rows"},
            index=packages.index_status(),
        )

    @router.post("/packages/index/rebuild")
    def package_rebuild():
        return packages.rebuild()

    @router.get("/packages/{identifier}")
    def package_detail(identifier: str):
        return packages.detail(identifier)

    @router.get("/packages/{identifier}/download")
    def package_download(identifier: str):
        return Response(
            packages.download(identifier),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="eval-{identifier}.json"',
                "Cache-Control": "no-store",
            },
        )

    @router.get("/packages/{identifier}/artifact")
    def package_artifact(identifier: str, name: str = Query(max_length=200)):
        return packages.artifact(identifier, name)

    @router.get("/packages/{identifier}/readiness")
    @router.get("/packages/{identifier}/readiness/download")
    def release_readiness(identifier: str, request: Request):
        from .imports import canonical

        if packages.is_data(packages.read(identifier)["raw"]) or packages.is_study(
            packages.read(identifier)["raw"]
        ):
            raise HTTPException(
                409, "Dataset archives support replay only; study qualification is pending"
            )
        report = assess(packages, identifier)
        headers = {"Cache-Control": "no-store"}
        if request.url.path.endswith("/download"):
            headers["Content-Disposition"] = (
                f'attachment; filename="eval-local-review-{identifier}.json"'
            )
        return Response(canonical(report), media_type="application/json", headers=headers)

    @router.post("/packages/{identifier}/remove")
    def package_remove(identifier: str):
        return packages.forget(identifier)

    @router.post("/qualification/deployments")
    def deployment_inspection():
        return inspect_deployments(service.reads, service.workspace)

    @router.get("/presets")
    def preset_catalogue():
        return presets.catalogue()

    @router.get("/presets/current")
    def current_preset():
        if workspace_registry is None or workspace_context is None:
            return {"preset": None}
        binding = workspace_registry.load(workspace_context.slug).get("eval_preset")
        try:
            return {"preset": presets.resolve_saved(binding) if binding is not None else None}
        except ValueError:
            raise HTTPException(409, "Invalid Eval workspace preset") from None

    @router.get("/presets/{identifier}")
    def preset_detail(
        identifier: str, dataset: str | None = Query(None, pattern=r"^[a-f0-9]{32}$")
    ):
        return (
            datasets.preset(dataset, identifier.removesuffix("-v1"))
            if dataset
            else presets.resolve(identifier)
        )

    @router.post("/templates/preview")
    async def template_preview(request: Request):
        return presets.preview_template(await configuration(request, presets.Template))

    @router.post("/templates")
    async def template_create(request: Request):
        value = await configuration(request, presets.CreateTemplate)
        return await run_in_threadpool(presets.create_template, workspace_registry, value)

    @router.get("/rubrics")
    def rubrics():
        return {"rubrics": [rubric(e["id"]) for e in catalog.exercises()["exercises"]]}

    @router.get("/reference-annotations")
    def reference_annotations():
        return review_support.listing(evaluations, "references")

    @router.get("/reference-annotations/{identifier}")
    def reference_annotation(identifier: str):
        row = evaluations.store.read("references", identifier)
        if row["body"].get("dataset_id"):
            datasets.read(row["body"]["dataset_id"])
        return row

    @router.post("/reference-annotations")
    async def annotate(request: Request):
        value = await evaluation_body(request, Reference)
        return await run_in_threadpool(evaluations.reference, value)

    @router.post("/evaluations/preview")
    async def evaluation_preview(request: Request):
        value = await evaluation_body(request, Selection)
        return await run_in_threadpool(evaluations.preview, value)

    @router.post("/evaluations")
    async def evaluate(request: Request):
        value = await evaluation_body(request, EvaluationRequest)
        return await run_in_threadpool(evaluations.create, value)

    @router.get("/evaluations")
    def evaluation_list():
        return review_support.listing(evaluations, "evaluations")

    @router.get("/evaluations/{identifier}")
    def evaluation_detail(identifier: str):
        return evaluations.read(identifier)

    def audition_response(raw):
        return Response(
            raw,
            media_type="audio/wav",
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": 'inline; filename="eval-audition.wav"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/audio/tasks/{identifier}")
    def task_audition(identifier: str, expected: str = Query(pattern=r"^[a-f0-9]{64}$")):
        return audition_response(review_support.task_audio(evaluations, identifier, expected))

    @router.get("/audio/references/{item}/{clip}")
    def reference_audition(item: str, clip: str, expected: str = Query(pattern=r"^[a-f0-9]{64}$")):
        return audition_response(review_support.reference_audio(item, clip, expected))

    @router.get("/evaluations/{identifier}/task")
    def review_task(identifier: str):
        return evaluations.task(identifier)

    @router.post("/evaluations/{identifier}/resolve")
    async def resolve_reviews(identifier: str, request: Request):
        value = await evaluation_body(request, Choice)
        if value.evaluation_id != identifier:
            raise HTTPException(409, "Evaluation identity mismatch")
        return await run_in_threadpool(evaluations.resolution, identifier, value.review_ids)

    @router.post("/evaluations/{identifier}/adjudication-preview")
    async def adjudication_preview(identifier: str, request: Request):
        value = await evaluation_body(request, Choice)
        if value.evaluation_id != identifier:
            raise HTTPException(409, "Evaluation identity mismatch")
        return await run_in_threadpool(evaluations.adjudication_task, identifier, value.review_ids)

    @router.get("/reviews")
    def review_list():
        return review_support.listing(evaluations, "reviews")

    @router.get("/reviews/{identifier}")
    def review_detail(identifier: str):
        row = evaluations.store.read("reviews", identifier)
        evaluations.read(row["body"]["evaluation_id"])
        return row

    @router.post("/reviews")
    async def review(request: Request):
        value = await evaluation_body(request, Review)
        return await run_in_threadpool(evaluations.review, value)

    @router.post("/comparisons")
    async def compare(request: Request):
        value = await evaluation_body(request, Comparison)
        row = await run_in_threadpool(evaluations.compare, value)
        return await run_in_threadpool(with_coverage, row, evaluations)

    @router.get("/comparisons")
    def comparisons():
        return review_support.listing(evaluations, "comparisons")

    @router.get("/comparisons/{identifier}")
    def comparison(identifier: str):
        return with_coverage(evaluations.comparison(identifier), evaluations)

    @router.get("/comparisons/{identifier}/evidence")
    def comparison_evidence(identifier: str):
        return evidence(evaluations, identifier)

    @router.get("/qualification")
    def qualification():
        return campaigns.qualification()

    @router.post("/campaigns/preview")
    async def campaign_preview(request: Request):
        value = await configuration(request, Configuration)
        return await run_in_threadpool(campaigns.preview, value)

    @router.post("/campaigns/freeze")
    async def campaign_freeze(request: Request):
        value = await configuration(request, Freeze)
        return await run_in_threadpool(campaigns.freeze, value)

    @router.get("/campaigns")
    def campaign_list():
        return review_support.campaign_listing(campaigns)

    @router.get("/campaigns/{identifier}")
    def campaign_detail(identifier: str):
        return campaigns.detail(identifier)

    @router.get("/campaigns/{identifier}/trials/{trial_id}")
    def trial_detail(identifier: str, trial_id: str):
        return campaigns.trial(identifier, trial_id)

    @router.post("/campaigns/{identifier}/start", status_code=202)
    def campaign_start(identifier: str):
        return campaigns.start(identifier)

    @router.post("/campaigns/{identifier}/{action}")
    def campaign_control(identifier: str, action: str):
        return campaigns.command(identifier, action)

    @router.get("/exercises")
    def exercises():
        return catalog.exercises()

    @router.get("/suites")
    def suites():
        value = imports.list()
        return {"suites": [catalog.corpus(), *value["suites"]], "withheld": value["withheld"]}

    @router.get("/items")
    def items(suite: str = Query("builtin", max_length=64)):
        value = catalog.corpus() if suite == "builtin" else imports.get(suite)["projection"]
        return {"suite": suite, "items": value["items"], "sha256": value.get("sha256")}

    @router.get("/references/{suite}/{item}")
    def references(suite: str, item: str):
        if suite == "builtin":
            try:
                value = catalog.reference(item)
            except StopIteration:
                raise HTTPException(404, "Reference not found") from None
        else:
            rows = imports.get(suite)["records"]["references"]
            value = next((r for r in rows if r["item_id"] == item), None)
            if value is None:
                raise HTTPException(404, "Reference not found")
        return {"projection": "evaluator_only", "reference": value, "quality_eligible": False}

    @router.get("/import/example")
    def import_example():
        return example()

    @router.post("/import/preview")
    async def import_preview(request: Request):
        raw = await body(request)
        value = await run_in_threadpool(imports.preview, raw)
        return dict(value["projection"], file_sha256=digest(raw))

    @router.post("/import")
    async def import_package(
        request: Request,
        expected: str = Query(pattern="^[a-f0-9]{64}$"),
        file_sha256: str | None = Query(None, pattern="^[a-f0-9]{64}$"),
    ):
        raw = await body(request)
        if file_sha256 is not None and digest(raw) != file_sha256:
            raise HTTPException(409, "Import bytes changed; preview the file again")
        return await run_in_threadpool(imports.save, raw, expected)

    @router.post("/imports/{key}/forget")
    def forget_import(key: str):
        return imports.forget(key)

    @router.get("/status")
    def status():
        return service.status()

    @router.get("/coverage")
    def coverage():
        _, value = service.collect()
        return dict(contract="khipu/benchmark-coverage/v1", workspace=service.workspace, **value)

    @router.get("/activity")
    def activity(
        source: str = Query("", max_length=40),
        kind: str = Query("", max_length=40),
        status: str = Query("", max_length=80),
        model: str = Query("", max_length=64),
        text: str = Query("", max_length=200),
        offset: int = Query(0, ge=0, le=50000),
        limit: int = Query(50, ge=1, le=200),
        cohort: str | None = Query(None, pattern="^[a-f0-9]{64}$"),
    ):
        return service.activity(
            source=source,
            kind=kind,
            status=status,
            model=model,
            text=text,
            offset=offset,
            limit=limit,
            cohort=cohort,
        )

    @router.get("/activity/{key}")
    def detail(key: str, sha256: str | None = Query(None, pattern="^[a-f0-9]{64}$")):
        if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
            raise HTTPException(404, "Receipt not found")
        return service.detail(key, sha256)

    @router.post("/index/rebuild", status_code=202)
    def rebuild(tasks: BackgroundTasks):
        job = service.prepare_rebuild()
        tasks.add_task(service.rebuild, job)
        return {k: v for k, v in job.items() if k != "instance"}

    router.campaigns = campaigns
    return router
