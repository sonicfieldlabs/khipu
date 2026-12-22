"""Private Khipu proxy for Oída's decision-routing owner stage (T3).

Exposes the proposed routing endpoints and reuses the same checks as the
reasoning proxy: checked loopback origins, same-origin requests, revision
compare-and-swap on the saved settings, and bounded request bodies. Decisions
are proposals; Khipu's admission path stays authoritative.
"""

import asyncio
import hashlib
import json
import threading
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request

from .operation_policy import require_local
from .owners import checked_origin
from .source_inputs import owner_request


def revision(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def build_router(origins, situated=None):
    origin = checked_origin(origins["oida"]) if origins.get("oida") else None
    router = APIRouter(prefix="/api/owner/routing")
    config_lock = threading.RLock()

    def call(path, data=None, timeout=150):
        if origin is None:
            raise HTTPException(503, "The Oída routing service is not connected")
        return owner_request(
            origin,
            "/reasoning/workspace/routing/" + path,
            data=data,
            timeout=timeout,
            response_limit=4 * 1024 * 1024,
        )

    async def body(request: Request, limit=65536) -> bytes:
        header = request.headers.get("origin")
        if header and header != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Routing requires the same origin")
        raw = bytearray()
        async with asyncio.timeout(20):
            async for part in request.stream():
                raw.extend(part)
                if len(raw) > limit:
                    raise HTTPException(413, "Routing request is too large")
        return bytes(raw)

    @router.get("/options")
    def options():
        return call("options", timeout=60)

    @router.get("/config")
    def config():
        with config_lock:
            value = call("config")
            return {**value, "_revision": revision(value)}

    @router.post("/config")
    async def save_config(request: Request):
        raw = await body(request)
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError()
        except ValueError as exc:
            raise HTTPException(400, "Invalid routing configuration") from exc

        def update():
            with config_lock:
                expected = payload.get("_revision")
                if expected is not None and expected != revision(call("config")):
                    raise HTTPException(
                        409,
                        "Decision settings changed elsewhere. Reload saved settings before saving your changes.",
                    )
                result = call("config", json.dumps(payload).encode())
                return {**result, "_revision": revision(result)}

        return await asyncio.to_thread(update)

    async def decision_body(request):
        from .external_access import remote_text

        raw = await body(request, limit=262144)
        try:
            payload = json.loads(raw)
            # Oída uses its saved configuration if the request omits settings.
            # Validate and forward the same snapshot, even if it changes meanwhile.
            settings = payload.get("settings")
            if settings is None:
                settings = await asyncio.to_thread(call, "config")
                if not isinstance(settings, dict):
                    raise HTTPException(409, "Decision settings unavailable")
                payload["settings"] = settings
                raw = json.dumps(payload).encode()
            for prefix in ("", "fallback_"):
                provider = settings.get(prefix + "provider_id")
                if provider and remote_text(provider, settings.get(prefix + "model_id")):
                    raise HTTPException(403, "Use a source-authorized run for external decisions")
            if settings.get("allow_external_text"):
                raise HTTPException(403, "Unbound routing requests cannot grant text sharing")
        except (ValueError, AttributeError, TypeError):
            raise HTTPException(422, "Invalid routing request") from None
        return raw

    @router.post("/decide")
    async def decide(request: Request):
        raw = await decision_body(request)
        return await asyncio.to_thread(call, "decide", raw)

    @router.post("/qualify/typesafe")
    async def qualify_typesafe(request: Request):
        require_local(request)
        await body(request, limit=0)
        return await asyncio.to_thread(call, "qualify/typesafe", b"", 55)

    @router.get("/qualify/typesafe")
    def qualification_status():
        return call("qualify/typesafe", timeout=10)

    @router.post("/jobs", status_code=202)
    async def submit(request: Request):
        return await asyncio.to_thread(call, "jobs", await decision_body(request), 30)

    @router.get("/jobs/{identifier}")
    def job(identifier: str):
        return call("jobs/" + quote(identifier, safe=""), timeout=30)

    @router.post("/jobs/{identifier}/cancel")
    async def cancel(identifier: str, request: Request):
        await body(request, limit=0)
        return await asyncio.to_thread(
            call, "jobs/" + quote(identifier, safe="") + "/cancel", b"", 30
        )

    @router.get("/queue")
    def queue():
        return call("queue", timeout=30)

    @router.get("/costs")
    def costs():
        return call("costs", timeout=30)

    @router.post("/costs/config")
    async def cost_config(request: Request):
        require_local(request)
        return await asyncio.to_thread(call, "costs/config", await body(request), 30)

    @router.post("/costs/{identifier}/reconcile")
    async def reconcile_cost(identifier: str, request: Request):
        require_local(request)
        return await asyncio.to_thread(
            call, "costs/" + quote(identifier, safe="") + "/reconcile", await body(request), 30
        )

    return router
