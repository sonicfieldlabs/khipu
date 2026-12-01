"""Every Train mutation has an explicit local/same-origin/workspace boundary."""

import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ..compatibility import workspace_header_values
from ..station_api import _admitted, _same_origin
from ..station_feed import OwnerReads
from .contracts import (
    ExportPreview,
    FamilyRegistry,
    Idea,
    Recipe,
    ResearchExposure,
    Review,
    Session,
    Source,
)
from .service import Train
from .storage import Store, Volume


def build_router(origins, workspace_context=None, *, service=None):
    from ..benchmark.service import BenchmarkService
    from ..state_paths import station_root

    root = workspace_context.paths["station"] if workspace_context else station_root()
    workspace = workspace_context.public() if workspace_context else None
    service = service or Train(
        Store(Volume.environment(), root, workspace),
        BenchmarkService(root, OwnerReads(origins), workspace),
        owners=origins,
    )

    def boundary(request: Request):
        if not _admitted(request) or not _same_origin(request):
            raise HTTPException(403, "Train answers Khipu's local owner pages only")
        if request.method != "GET":
            if request.headers.get("origin") != str(request.base_url).rstrip("/"):
                raise HTTPException(403, "Train changes require the same browser origin")
            try:
                identifier, generation = workspace_header_values(request.headers)
            except ValueError:
                raise HTTPException(
                    409, "Train changes need the current workspace headers"
                ) from None
            if not service.store.workspace or (identifier, generation) != (
                service.store.workspace["id"],
                service.store.workspace["generation"],
            ):
                raise HTTPException(409, "Train changes need the current workspace generation")

    router = APIRouter(prefix="/api/owner/train", dependencies=[Depends(boundary)])
    router.service = service

    async def value(request, model=None):
        chunks, size = [], 0
        async for part in request.stream():
            size += len(part)
            if size > 262144:
                raise HTTPException(413, "Train request exceeds byte allowance")
            chunks.append(part)
        from ..benchmark.imports import parse

        try:
            data = parse(b"".join(chunks))
            key = request.headers.get("idempotency-key", "")
            if not re.fullmatch(r"[a-zA-Z0-9:_-]{1,120}", key):
                raise ValueError()
            return (model.model_validate(data) if model else data), key
        except (ValueError, ValidationError, TypeError, RecursionError):
            raise HTTPException(422, "Invalid bounded Train request or idempotency key") from None

    @router.get("/status")
    def status():
        return service.status()

    @router.get("/corpus")
    def corpus():
        return service.corpus()

    @router.get("/records")
    def records(kind: str = Query(default="", pattern=r"^[a-z-]{0,32}$")):
        return service.records(kind or None)

    @router.get("/records/{identifier}")
    def detail(identifier: str):
        return service.detail(identifier)

    @router.post("/sources")
    async def source(request: Request):
        body, key = await value(request, Source)
        return await run_in_threadpool(service.save_source, body, key)

    @router.post("/families")
    async def family(request: Request):
        body, key = await value(request, FamilyRegistry)
        return await run_in_threadpool(service.family, body, key)

    @router.post("/intake")
    async def intake(request: Request):
        body, key = await value(request)
        if (
            not isinstance(body, dict)
            or set(body) != {"collection", "assets"}
            or not isinstance(body["collection"], str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", body["collection"])
            or not isinstance(body["assets"], list)
        ):
            raise HTTPException(422, "Invalid intake manifest")
        try:
            return await run_in_threadpool(service.intake, body["collection"], body["assets"], key)
        except ValidationError:
            raise HTTPException(422, "Invalid intake source record") from None

    @router.post("/sessions")
    async def start(request: Request):
        body, key = await value(request, Session)
        return await run_in_threadpool(service.start, body, key)

    @router.post("/sessions/{identifier}/turn")
    async def turn(identifier: str, request: Request):
        body, key = await value(request)
        if (
            not isinstance(body, dict)
            or set(body) != {"text"}
            or not isinstance(body["text"], str)
            or not 0 < len(body["text"]) <= 4000
        ):
            raise HTTPException(422, "A bounded text turn is required")
        return await run_in_threadpool(service.dialog, identifier, body["text"], key)

    @router.post("/sessions/{identifier}/cancel")
    async def cancel(identifier: str, request: Request):
        body, key = await value(request)
        if body != {}:
            raise HTTPException(422, "Cancellation body must be empty")
        return await run_in_threadpool(service.session_state, identifier, "cancelled", key)

    @router.post("/sessions/{identifier}/resume")
    async def resume(identifier: str, request: Request):
        body, key = await value(request)
        if body != {}:
            raise HTTPException(422, "Resume preserves the original scope and allowance")
        return await run_in_threadpool(service.session_state, identifier, "active", key)

    @router.post("/ideas")
    async def idea(request: Request):
        body, key = await value(request, Idea)
        return await run_in_threadpool(service.idea, body, key)

    @router.post("/recipes")
    async def recipe(request: Request):
        body, key = await value(request, Recipe)
        return await run_in_threadpool(service.recipe, body, key)

    @router.post("/recipes/{identifier}/start")
    async def cycle(identifier: str, request: Request):
        body, key = await value(request)
        if body != {}:
            raise HTTPException(422, "Start uses the frozen recipe")
        return await run_in_threadpool(service.cycle, identifier, key)

    @router.post("/attempts/{identifier}/cancel")
    async def cancel_cycle(identifier: str, request: Request):
        body, key = await value(request)
        if body != {}:
            raise HTTPException(422, "Cancellation body must be empty")
        return await run_in_threadpool(service.cancel_cycle, identifier, key)

    @router.post("/attempts/{identifier}/reconcile")
    async def reconcile_cycle(identifier: str, request: Request):
        body, key = await value(request)
        if body != {}:
            raise HTTPException(422, "Reconciliation body must be empty")
        return await run_in_threadpool(service.reconcile_cycle, identifier, key)

    @router.post("/reviews")
    async def review(request: Request):
        body, key = await value(request, Review)
        return await run_in_threadpool(service.review, body, key)

    @router.post("/research-exposures")
    async def research_exposure(request: Request):
        body, key = await value(request, ResearchExposure)
        return await run_in_threadpool(service.research_exposure, body, key)

    @router.post("/previews")
    async def preview(request: Request):
        body, key = await value(request, ExportPreview)
        return await run_in_threadpool(service.preview, body, key)

    @router.post("/index/rebuild")
    async def rebuild(request: Request):
        body, _ = await value(request)
        if body != {}:
            raise HTTPException(422, "Rebuild body must be empty")

        def rebuild_index():
            with service.store.writer():
                return service.store.rebuild()

        return await run_in_threadpool(rebuild_index)

    @router.get("/accounts/{identifier}.json")
    def account(identifier: str):
        row = service.detail(identifier)
        if row["kind"] != "tie" or row["body"].get("origin") != "model_generated":
            raise HTTPException(404, "Train listening account unavailable")
        from .storage import safe, sha

        blob = row["body"]["output_sha256"]
        path = safe(service.store.root(), f"objects/{blob[:2]}/{blob}")
        if not path.is_file() or path.stat().st_size > 1048576:
            raise HTTPException(404, "Train listening account unavailable")
        data = path.read_bytes()
        if sha(data) != blob:
            raise HTTPException(409, "Train listening account changed")
        return Response(
            data, media_type="application/json", headers={"Cache-Control": "private, no-store"}
        )

    @router.get("/audio/{identifier}.wav")
    def audio(identifier: str):
        row = service.detail(identifier)
        if (
            row["kind"] != "tie"
            or row["body"].get("origin") != "procedural"
            or not row["body"].get("output_sha256")
        ):
            raise HTTPException(404, "Train audio unavailable")
        from .storage import safe, sha

        blob = row["body"]["output_sha256"]
        path = safe(service.store.root(), f"objects/{blob[:2]}/{blob}")
        if not path.is_file() or path.stat().st_size > 16777216:
            raise HTTPException(404, "Train audio unavailable")
        data = path.read_bytes()
        if sha(data) != blob:
            raise HTTPException(409, "Train audio changed")
        service.visible(row)
        return Response(
            data, media_type="audio/wav", headers={"Cache-Control": "private, no-store"}
        )

    return router
