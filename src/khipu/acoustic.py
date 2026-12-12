"""Private Khipu proxy for Akousmata's acoustic retrieval owner."""

import asyncio
import json
import re
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request

from .owners import checked_origin
from .source_inputs import owner_request


def build_router(origins):
    origin = checked_origin(origins["akousmata"]) if origins.get("akousmata") else None
    router = APIRouter(prefix="/api/owner/acoustic")

    def call(path, body=None):
        if not origin:
            raise HTTPException(503, "Local Akousmata is not connected")
        return owner_request(
            origin,
            "/api/acoustic" + path,
            data=json.dumps(body).encode() if body is not None else None,
            timeout=330,
            response_limit=2 * 1024 * 1024,
        )

    @router.get("/status")
    def status(model_id: str | None = Query(None, max_length=120)):
        return call("/status" + ("?" + urlencode({"model_id": model_id}) if model_id else ""))

    @router.post("/{operation}")
    async def action(operation: str, request: Request):
        if operation not in {"query", "backfill"}:
            raise HTTPException(404)
        if request.headers.get("origin") not in {None, str(request.base_url).rstrip("/")}:
            raise HTTPException(403, "Acoustic controls require the same origin")
        raw = bytearray()
        async with asyncio.timeout(20):
            async for data in request.stream():
                raw.extend(data)
                if len(raw) > 10000:
                    raise HTTPException(413, "Acoustic request too large")
        try:
            body = json.loads(raw)
        except ValueError:
            raise HTTPException(400, "Invalid JSON")
        return await asyncio.to_thread(call, "/" + operation, body)

    @router.post("/jobs/{job_id}/cancel")
    def cancel(job_id: str, request: Request, model_id: str | None = Query(None, max_length=120)):
        if request.headers.get("origin") not in {None, str(request.base_url).rstrip("/")}:
            raise HTTPException(403, "Acoustic controls require the same origin")
        if not re.fullmatch("[a-f0-9]{32}", job_id):
            raise HTTPException(400, "Invalid job")
        return call(
            "/jobs/"
            + job_id
            + "/cancel"
            + ("?" + urlencode({"model_id": model_id}) if model_id else ""),
            {},
        )

    return router
