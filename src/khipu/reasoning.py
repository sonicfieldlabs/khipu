"""Private situated-listener configuration; legacy conversations remain owner archives."""

import asyncio
import hashlib
import json
import re
import threading
from urllib.parse import quote, urlencode
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request

from .operation_policy import require_local
from .owners import checked_origin
from .source_inputs import owner_request

PROVIDER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


def _checked_provider_id(provider_id: str) -> str:
    if not PROVIDER_ID.fullmatch(provider_id):
        raise HTTPException(400, "Invalid provider identifier")
    return quote(provider_id, safe="")


def build_router(origins, situated=None):
    origin = checked_origin(origins["oida"]) if origins.get("oida") else None
    router = APIRouter(prefix="/api/owner/reasoning")
    config_lock = threading.RLock()

    def revision(value):
        return hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def read_config():
        value = call("situated/config")
        return {**value, "_revision": revision(value)}

    def call(path, data=None):
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        return owner_request(
            origin,
            "/reasoning/workspace/" + path,
            data=data,
            timeout=60,
            response_limit=4 * 1024 * 1024,
        )

    @router.get("/options")
    def options():
        return call("options")

    @router.get("/config")
    def config():
        with config_lock:
            return read_config()

    @router.get("/models")
    def models(provider_id: str):
        return call("models?" + urlencode({"provider_id": provider_id}))

    @router.get("/chains")
    def chains(
        limit: int = Query(25, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100000),
        record: str | None = Query(None, min_length=1, max_length=100),
    ):
        return (
            situated.summaries(limit=limit, offset=offset, record=record)
            if situated
            else {"chains": [], "has_more": False, "offset": offset}
        )

    @router.get("/chains/{identifier}")
    def chain(identifier: str):
        if not situated:
            raise HTTPException(404, "Reasoning path not found")
        return situated.get(identifier)

    @router.get("/chains/{identifier}/circuit")
    def chain_circuit(identifier: str):
        """What a chain kept of its circuit, as History reads it; 404 for a chain no circuit shaped."""
        from .circuit_view import chain_circuit as view

        if not situated:
            raise HTTPException(404, "Reasoning path not found")
        value = view(situated.get(identifier))
        if value is None:
            raise HTTPException(404, "No circuit shaped this path")
        return value

    @router.get("/chains/{identifier}/comparison")
    def comparison(identifier: str):
        if not situated:
            raise HTTPException(503, "Situated listening unavailable")
        manifest = situated.comparison_manifest(identifier)
        if not manifest:
            raise HTTPException(404, "Comparison manifest not found")
        return manifest

    @router.post("/chains/{identifier}/synthesize")
    def synthesize(identifier: str):
        if not situated:
            raise HTTPException(503, "Situated listening unavailable")
        return situated.synthesize(identifier)

    @router.post("/chains/{identifier}/intervene")
    async def intervene(identifier: str, request: Request):
        raw = await body(request)
        try:
            data = json.loads(raw)
            if set(data) - {"action", "attention", "record_id"}:
                raise ValueError()
            attention = data.get("attention")
            if attention is not None and (
                set(attention)
                != {
                    "follow_patterns",
                    "seek_contrast",
                    "trace_recurrence",
                    "widen_field",
                }
                or any(type(v) is not bool for v in attention.values())
            ):
                raise ValueError()
            if data["action"] == "redirect" and attention is None:
                raise ValueError()
            if not situated:
                raise HTTPException(503, "Situated listening unavailable")
            return await asyncio.to_thread(
                situated.intervene,
                identifier,
                data["action"],
                attention,
                data.get("record_id"),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, "Choose a valid attention intervention") from exc

    async def body(request):
        header = request.headers.get("origin")
        if header and header != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Reasoning requires the same origin")
        raw = bytearray()
        async with asyncio.timeout(20):
            async for part in request.stream():
                raw.extend(part)
                if len(raw) > 65536:
                    raise HTTPException(413, "Reasoning request is too large")
        return bytes(raw)

    @router.post("/chains/{identifier}/stop")
    async def stop(identifier: str, request: Request):
        await body(request)
        if not situated:
            return {"stop_requested": False}
        return await asyncio.to_thread(situated.stop, identifier)

    @router.post("/{operation}")
    async def mutate(operation: str, request: Request):
        if operation not in {"config", "enable"}:
            raise HTTPException(404, "Unknown reasoning operation")
        raw = await body(request)
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError()
        except ValueError as exc:
            raise HTTPException(400, "Invalid reasoning configuration") from exc

        def update():
            with config_lock:
                value = dict(payload)
                expected = value.pop("_revision", None)
                if operation == "config":
                    if expected is not None and expected != revision(call("situated/config")):
                        raise HTTPException(
                            409,
                            "Reasoning settings changed elsewhere. Reload saved settings before saving your changes.",
                        )
                    result = call("situated/config", json.dumps(value).encode())
                    return {**result, "_revision": revision(result)}
                return call("enable", json.dumps(value).encode())

        return await asyncio.to_thread(update)

    @router.get("/budget")
    def get_budget():
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        return owner_request(
            origin,
            "/reasoning/budget",
            timeout=10,
        )

    @router.put("/budget")
    async def update_budget(request: Request):
        raw = await body(request)
        require_local(request)
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        return await asyncio.to_thread(
            owner_request, origin, "/reasoning/budget", data=raw, method="PUT", timeout=10
        )

    @router.get("/audio-decisions")
    def get_audio_decisions():
        """Oída's audio decision model: whether it answers, and the owner's switches."""
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        return owner_request(origin, "/listening/audio-decisions", timeout=10)

    @router.put("/audio-decisions")
    async def update_audio_decisions(request: Request):
        from .operation_policy import agent_of

        if agent_of(request):
            raise HTTPException(403, "Audio decisions are the owner's to switch")
        raw = await body(request)
        require_local(request)
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        return await asyncio.to_thread(
            owner_request, origin, "/listening/audio-decisions", data=raw, method="PUT", timeout=10
        )

    @router.post("/providers/{provider_id}/probe-audio")
    async def probe_audio(provider_id: str, request: Request):
        safe_provider = _checked_provider_id(provider_id)
        raw = await body(request)
        require_local(request)
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        try:
            payload = json.loads(raw or b"{}")
            if not isinstance(payload, dict) or set(payload) - {"model_id", "operation_id"}:
                raise ValueError()
            payload.setdefault("operation_id", "probe_" + uuid4().hex)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "Invalid provider probe") from exc
        return await asyncio.to_thread(
            owner_request,
            origin,
            f"/reasoning/providers/{safe_provider}/probe-audio",
            data=json.dumps(payload).encode(),
            method="POST",
            timeout=135,
        )

    @router.put("/providers/{provider_id}/credential")
    async def set_credential(provider_id: str, request: Request):
        safe_provider = _checked_provider_id(provider_id)
        raw = await body(request)
        require_local(request)
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        return await asyncio.to_thread(
            owner_request,
            origin,
            f"/reasoning/providers/{safe_provider}/credential",
            data=raw,
            method="PUT",
            timeout=10,
        )

    @router.delete("/providers/{provider_id}/credential")
    async def delete_credential(provider_id: str, request: Request):
        safe_provider = _checked_provider_id(provider_id)
        await body(request)
        require_local(request)
        if origin is None:
            raise HTTPException(503, "The Oída reasoning service is not connected")
        return await asyncio.to_thread(
            owner_request,
            origin,
            f"/reasoning/providers/{safe_provider}/credential",
            method="DELETE",
            timeout=10,
        )

    return router
