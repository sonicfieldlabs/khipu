"""Private, explicit evaluation and processing of owner-admitted sound identities."""

import json
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import processing as jobs
from .generation import admitted_library_path
from .listening import resolved_digest
from .operation_policy import agent_of
from .owners import checked_origin
from .source_inputs import owner_request
from .specialists import listening_options

Asset = Annotated[str, Field(pattern=r"^(library:[a-f0-9]{64}|record:[A-Za-z0-9_:.-]{1,140})$")]
Identifier = Annotated[str, Path(pattern=jobs.REQUEST)]


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    task: Literal["aesthetics", "speech_quality"]
    asset_id: Asset
    consent_granted: bool
    model_id: str = Field(min_length=1, max_length=120)
    prompt: str | None = Field(default=None, min_length=1, max_length=500)
    threshold: float | None = Field(default=None, ge=0, le=5)
    metrics: list[Literal["snr", "si_sdr"]] = Field(default_factory=list, max_length=2)
    reference_asset_id: Asset | None = None
    aligned: bool = False

    @model_validator(mode="after")
    def check(self):
        if not self.consent_granted:
            raise ValueError("Evaluation requires consent")
        if self.task == "aesthetics" and (
            self.metrics or self.reference_asset_id or self.aligned or self.threshold is not None
        ):
            raise ValueError("Reference metrics and triage require speech quality")
        if self.prompt is not None and (self.task != "aesthetics" or not self.prompt.strip()):
            raise ValueError("Prompt similarity requires an aesthetics prompt")
        if self.metrics or self.reference_asset_id or self.aligned:
            if not (
                self.aligned
                and self.metrics
                and self.reference_asset_id
                and self.reference_asset_id != self.asset_id
                and len(self.metrics) == len(set(self.metrics))
            ):
                raise ValueError("Select metrics and confirm a separate aligned reference")
        return self


def private(request: Request):
    if request.headers.get("origin") not in {None, str(request.base_url).rstrip("/")} or agent_of(
        request
    ):
        raise HTTPException(403, "Analysis requires an explicit local operator")


def build_router(origins):
    router = APIRouter(prefix="/api/owner/analysis", dependencies=[Depends(private)])
    owners = {
        owner: checked_origin(origins[owner]) for owner in ("oida", "germ") if origins.get(owner)
    }

    def call(owner, path, body=None, timeout=30):
        if owner not in owners:
            raise HTTPException(503, f"{owner} is not connected")
        return owner_request(
            owners[owner],
            path,
            data=json.dumps(body).encode() if body is not None else None,
            timeout=timeout,
        )

    def source(key, expected=None):
        location = call("germ", f"/library/audio/{key}/resolve")
        path = admitted_library_path(location)
        sha = resolved_digest(location, expected)
        return path, dict(
            key=key, sha256=sha, sound_id=location["sound_id"], duration=location["duration"]
        )

    def check_account(req, item):
        """A named parent must identify this sound and this interval in the current archive."""
        if not req.source_record_id:
            return
        if "oida" not in owners:
            raise HTTPException(503, "Oída is unavailable")
        projection = owner_request(
            owners["oida"],
            "/reasoning/workspace/routing/archive/" + req.source_record_id,
            response_limit=16 * 1024 * 1024,
        )
        record = projection.get("record") or {}
        if (projection.get("view") or {}).get("state") != "available" or record.get(
            "akousma_id"
        ) != req.source_record_id:
            raise HTTPException(423, "Source listening is no longer readable")
        payload = ((record.get("listening") or {}).get("oida.listen") or {}).get("payload") or {}
        window = payload.get("file_window") or {}
        if (
            window.get("source_sha256") != req.sha256
            or window.get("declared_parent_sound_id") != item["sound_id"]
            or abs(window.get("start_seconds", -1) - req.start) > 1 / 8000
            or abs(window.get("duration_seconds", -1) - req.seconds) > 1 / 8000
        ):
            raise HTTPException(409, "Source listening does not match the selected interval")

    @router.get("/catalog")
    def catalog():
        options = listening_options(call("oida", "/listening/options"))
        models = []
        error = None
        if "germ" in owners:
            try:
                models = call("germ", "/process/models")["models"]
            except HTTPException:
                error = "GERM processing catalog unavailable"
        return dict(
            contract="khipu/analysis/v1",
            evaluations=options["specialist_registry"]["evaluations"],
            handoff=bool(options.get("processing_handoff") and "germ" in owners),
            processing=models,
            processing_error=error,
            limits=jobs.LIMITS,
        )

    @router.post("/evaluate")
    def evaluate(req: Evaluation):
        body = req.model_dump(exclude_none=True, exclude={"task"})
        if req.task == "aesthetics":
            body.pop("aligned")
            body.pop("metrics")
        body["operation_id"] = "judge_" + uuid4().hex
        return call("oida", "/judge/" + req.task.replace("_", "-"), body, 330)

    @router.get("/embeddings/status")
    def embedding_status(
        model_id: str | None = Query(None, max_length=120), catalog_only: bool = False
    ):
        params = dict(model_id=model_id) if model_id else {}
        if catalog_only:
            params["catalog_only"] = "true"
        return call("oida", "/embeddings/status" + ("?" + urlencode(params) if params else ""))

    @router.post("/embeddings/jobs/{job_id}/cancel")
    def cancel_index(
        job_id: Annotated[str, Path(pattern="^[a-f0-9]{32}$")],
        model_id: str | None = Query(None, max_length=120),
    ):
        return call(
            "oida",
            "/embeddings/jobs/"
            + job_id
            + "/cancel"
            + ("?" + urlencode(dict(model_id=model_id)) if model_id else ""),
            {},
        )

    @router.post("/embeddings/{action}")
    def embeddings(action: Literal["index", "search", "cluster"], body: dict):
        if "audio_path" in body or len(json.dumps(body)) > 10000:
            raise HTTPException(422, "Select a bounded set of eligible asset identities")
        return call("oida", "/embeddings/" + action, body, 330)

    @router.get("/sources/{key}")
    def offers(key: Annotated[str, Path(pattern=jobs.KEY)]):
        _, item = source(key)
        with jobs.ledger() as db:
            root, depth, remaining = jobs.allowance(db, key, item["sha256"], None, item["sound_id"])
        return dict(
            **item,
            root=root,
            depth=depth,
            remaining=remaining,
            grant="derive-and-retain",
            cost_per_output_mib=128,
            worker_seconds=600,
        )

    @router.get("/processing")
    def recent():
        return dict(jobs=jobs.recent())

    def receipt(identifier, group=None, cancel=False):
        with jobs.ledger() as db:
            row = jobs.lookup(db, identifier)
        if not row:
            raise HTTPException(404, "No such processing request in this workspace")
        req, state, depth, root = row
        path = "/process/results/" + identifier
        if group is None and state != "refused":
            try:
                group = call("germ", path)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
        if group is None:
            return dict(
                id=identifier,
                status="refused" if state == "refused" else "needs_review",
                outputs=[],
            )
        result = jobs.verified_group(req, group)
        if cancel and result["status"] == "running":
            call("germ", path + "/cancel", {})
            result = jobs.verified_group(req, call("germ", path))
        if state != result["status"]:
            jobs.remember(req, result["status"], result["outputs"])
        # A stop remains possible even if the original is no longer available.
        if cancel and result["status"] != "done":
            return result
        _, original = source(req.source_key, req.sha256)
        check_account(req, original)
        for output in result["outputs"]:
            _, current = source(output["key"], output["sha256"])
            if (
                current["sound_id"] != output["sound_id"]
                or original["sound_id"] not in output["parents"]
            ):
                raise HTTPException(409, "Derivative provenance changed")
            output["duration"] = current["duration"]
        return dict(
            **result,
            request=req.model_dump(),
            original=original,
            depth=depth,
            root=root,
            cost=req.cost(),
        )

    @router.get("/processing/{identifier}")
    def read(identifier: Identifier):
        return receipt(identifier)

    @router.post("/processing/{identifier}/cancel")
    def cancel(identifier: Identifier):
        return receipt(identifier, cancel=True)

    @router.post("/process")
    def process(req: jobs.Processing):
        with jobs.ledger() as db:
            prior = jobs.lookup(db, req.request_id)
        if prior:
            if prior[0] != req:
                raise HTTPException(
                    409, "Processing request ID already bound to different parameters"
                )
            return receipt(req.request_id)
        path, item = source(req.source_key, req.sha256)
        if req.start + req.seconds > item["duration"] + 1e-8:
            raise HTTPException(422, "Interval exceeds the original")
        options = catalog()
        model = next(
            (
                row
                for row in options["processing"]
                if row["operation"] == req.operation
                and row["model"] == req.model
                and row.get("available")
            ),
            None,
        )
        if not options["handoff"] or not model or model["revision"] != req.expected_revision:
            raise HTTPException(409, "Processing handoff or deployment unavailable")
        if req.seconds > (model.get("max_input_seconds") or 60) or (
            req.operation == "stems" and model.get("labels") and len(model["labels"]) != req.count
        ):
            raise HTTPException(422, "Interval or stem count not supported by this deployment")
        check_account(req, item)
        if not jobs.reserve(req, item["sound_id"]):
            return receipt(req.request_id)
        try:
            value = call("oida", "/process/handoff", dict(**req.wire(), source=str(path)), 780)
        except HTTPException as exc:
            # A worker may have persisted a failed receipt even on a 422.
            if 400 <= exc.status_code < 500:
                try:
                    group = call("germ", "/process/results/" + req.request_id)
                except HTTPException as check:
                    if check.status_code == 404:
                        jobs.remember(req, "refused")
                else:
                    return receipt(req.request_id, group)
            raise
        if "group" not in value:
            jobs.remember(req, "refused")
            raise HTTPException(423, "Processing withheld by the active covenant")
        return receipt(req.request_id, value["group"])

    return router
