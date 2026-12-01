"""Private host forwarding for explicit selected local research; Oída owns use."""

import asyncio
import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .owners import checked_origin
from .source_inputs import owner_request


class PrivateResponse(JSONResponse):
    def __init__(self, content, **kwargs):
        super().__init__(content, **kwargs)
        self.headers["Cache-Control"] = "no-store"


def build_router(origins):
    origin = checked_origin(origins["oida"]) if origins.get("oida") else None
    router = APIRouter(prefix="/api/owner/research/local", default_response_class=PrivateResponse)

    def call(path, data=None):
        if origin is None:
            raise HTTPException(503, "Oída local research is not connected")
        return owner_request(origin, path, data=data, timeout=60, response_limit=4 * 1024 * 1024)

    @router.get("/status")
    def status():
        return call("/research/local/status")

    @router.get("/catalog")
    def catalog():
        return call("/research/local/catalog")

    @router.get("/recipes")
    def recipes():
        return call("/reasoning/workspace/recipes")

    @router.get("/records/{identifier}")
    def record(identifier: str):
        if not re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", identifier):
            raise HTTPException(422, "Invalid retained account identity")
        return call("/reasoning/workspace/records/" + identifier)

    @router.get("/relations/{identifier}")
    def relations(identifier: str, cursor: str | None = None):
        from urllib.parse import urlencode

        if not re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", identifier) or (
            cursor is not None and len(cursor) > 32768
        ):
            raise HTTPException(422, "Invalid retained relationship selection")
        if not origins.get("akousmata"):
            raise HTTPException(503, "Canonical relationship owner is not connected")
        # The anchor's current policy still governs a canonical relationship view.
        call("/reasoning/workspace/records/" + identifier)
        target = checked_origin(origins["akousmata"])
        query = urlencode({"limit": 50, **({"cursor": cursor} if cursor else {})})
        return owner_request(
            target,
            "/api/records/" + identifier + "/listening-relations?" + query,
            timeout=30,
            response_limit=2 * 1024 * 1024,
        )

    @router.get("/sessions/{identifier}")
    def session(identifier: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
            raise HTTPException(422, "Invalid session identity")
        return call("/reasoning/workspace/sessions/" + identifier)

    @router.get("/jobs/{identifier}")
    def job(identifier: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
            raise HTTPException(422, "Invalid inquiry identity")
        return call("/reasoning/workspace/jobs/" + identifier)

    @router.post("/jobs/{identifier}/cancel")
    def cancel(identifier: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
            raise HTTPException(422, "Invalid inquiry identity")
        return call("/reasoning/workspace/jobs/" + identifier + "/cancel", b"{}")

    @router.post("/jobs/{identifier}/abandon")
    def abandon(identifier: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", identifier):
            raise HTTPException(422, "Invalid inquiry identity")
        return call("/reasoning/workspace/jobs/" + identifier + "/abandon", b"{}")

    async def body(request):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 65536:
                raise HTTPException(413, "Local research request exceeds 64 KiB")
        try:
            if not isinstance(json.loads(raw), dict):
                raise ValueError()
        except (ValueError, UnicodeError) as exc:
            raise HTTPException(400, "Expected a selected local research object") from exc
        return bytes(raw)

    @router.post("/read")
    async def read(request: Request):
        return await asyncio.to_thread(call, "/research/local/read", await body(request))

    @router.post("/ask")
    async def ask(request: Request):
        return await asyncio.to_thread(call, "/reasoning/workspace/ask", await body(request))

    @router.post("/recipes/preview")
    async def recipe_preview(request: Request):
        return await asyncio.to_thread(
            call, "/reasoning/workspace/recipes/preview", await body(request)
        )

    return router
