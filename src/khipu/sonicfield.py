"""Private host forwarding for Oída's public research primitives; no inference."""

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request

from .owners import checked_origin
from .source_inputs import owner_request


def build_router(origins):
    origin = checked_origin(origins["oida"]) if origins.get("oida") else None
    router = APIRouter(prefix="/api/owner/sonicfield")

    def call(path, data=None):
        if origin is None:
            raise HTTPException(503, "Oída public research is not connected")
        return owner_request(
            origin, "/sonicfield/" + path, data=data, timeout=30, response_limit=2 * 1024 * 1024
        )

    @router.get("/status")
    def status():
        return call("public/status")

    @router.post("/{action}")
    async def retrieve(action: str, request: Request):
        if action not in {"search", "record", "page", "relations"}:
            raise HTTPException(404, "Unknown public research action")
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 65536:
                raise HTTPException(413, "Public research request exceeds 64 KiB")
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError()
        except (ValueError, UnicodeError) as exc:
            raise HTTPException(400, "Expected a public research request object") from exc
        # The owner validates family/query/URL and rejects event/private-input fields.
        # Forward bytes, with existing workspace admission headers, to that owner only.
        return await asyncio.to_thread(call, action, bytes(raw))

    return router
