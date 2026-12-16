"""Private, fixed routes to GERM's model gateway, jobs and shared Petri library."""

import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from .generator_selection import recheck
from .owners import checked_origin
from .source_inputs import owner_request

# Socket deadlines, not cancellation guarantees for owner work already dispatched.
CAPABILITIES_TIMEOUT = 10
MODEL_CONTROL_TIMEOUT = 60

AUDIO_SUFFIXES = {".wav", ".flac", ".mp3", ".aif", ".aiff", ".m4a", ".ogg", ".opus", ".webm"}


def resolve_library_audio(call, key: str, expected: str | None = None) -> Path:
    """The file GERM names for a library key, only inside the configured audio roots.

    Shared by the owner audio route and the Listening Station's audio route, so
    both refuse the same things.
    """
    if not re.fullmatch(r"[a-f0-9]{64}", key or ""):
        raise HTTPException(400, "Invalid sound selection")
    location = call(f"/library/audio/{key}/resolve")
    if expected and location.get("sha256") != expected:
        raise HTTPException(409, "Selected audio changed")
    return admitted_library_path(location)


def admitted_library_path(location: dict) -> Path:
    path = Path(location["path"]).resolve()
    # A compromised upstream cannot turn an audio response into arbitrary file disclosure.
    roots = [os.getenv("GERM_OUTPUT_DIR") or os.getenv("GERMINATOR_OUTPUT_DIR", "")]
    roots += os.getenv("GERM_LIBRARY_AUDIO_ROOTS", "").split(",")
    allowed = [
        Path(root).expanduser().resolve()
        for root in roots
        if root.strip() and Path(root).expanduser().is_absolute()
    ]
    if (
        not any(path.is_relative_to(root) for root in allowed)
        or path.suffix.lower() not in AUDIO_SUFFIXES
        or not path.is_file()
    ):
        raise HTTPException(404, "Audio is outside the configured library")
    return path


def build_router(origins):
    origin = checked_origin(origins["germ"]) if origins.get("germ") else None
    router = APIRouter(prefix="/api/owner/generation")

    def call(path, data=None, **kwargs):
        if not origin:
            raise HTTPException(503, "The GERM generation gateway is not connected")
        return owner_request(origin, path, data=data, **kwargs)

    def same_origin(request):
        origin_header = request.headers.get("origin")
        if origin_header and origin_header != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Generation requires the same origin")

    async def payload(request):
        same_origin(request)
        raw = bytearray()
        async with asyncio.timeout(30):
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > 32768:
                    raise HTTPException(413, "Generation request is too large")
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError()
        except ValueError as exc:
            raise HTTPException(400, "Expected a generation request") from exc
        return value

    @router.get("/options")
    def options():
        catalog = call("/models")
        catalog["runner"] = call("/jobs/status")
        catalog.update(call("/workspace/capabilities"))
        return catalog

    @router.get("/library")
    def library(
        offset: int = Query(0, ge=0, le=50000),
        limit: int = Query(5000, ge=1, le=5000),
        text: str = Query("", max_length=256),
        kind: str = Query("", max_length=80),
        sort: Literal["recent", "oldest", "title"] = "recent",
        compact: bool = False,
        key: str = Query("", max_length=64),
        sound_id: str = Query("", max_length=500),
        parent: str = Query("", max_length=500),
        sha256: str = Query("", max_length=64),
        revision: str = Query("", max_length=64),
        known_revision: str = Query("", max_length=64),
    ):
        filters = dict(
            offset=offset,
            limit=limit,
            text=text,
            kind=kind,
            sort=sort,
            compact=compact,
            key=key,
            sound_id=sound_id,
            parent=parent,
            sha256=sha256,
            revision=revision,
            known_revision=known_revision,
        )
        query = urlencode({k: v for k, v in filters.items() if v})
        return call("/workspace/library?" + query, response_limit=8 * 1024 * 1024)

    @router.get("/memory-context")
    def memory_context():
        return call("/workspace/memory-context")

    @router.get("/audio/{key}")
    def audio(key: str, sha256: str | None = Query(None, pattern="^[a-f0-9]{64}$")):
        return FileResponse(
            resolve_library_audio(call, key, sha256), headers={"Cache-Control": "private, no-store"}
        )

    @router.post("/render")
    async def render(request: Request):
        value = await payload(request)
        from uuid import uuid4

        value.setdefault("request_id", uuid4().hex)

        def submit():
            recheck(lambda path: call(path, timeout=CAPABILITIES_TIMEOUT), value)
            return call("/workspace/render", json.dumps(value).encode())

        try:
            return await asyncio.to_thread(submit)
        except InterruptedError as exc:
            raise HTTPException(409, "Transport stopped this generation request") from exc

    @router.post("/models/{action}")
    async def model(action: str, request: Request):
        if action not in {"load", "reboot"}:
            raise HTTPException(404, "Unknown model control")
        value = await payload(request)
        if set(value) != {"model"}:
            raise HTTPException(400, "Select a generation model")

        def control():
            # Both owner calls run off the event loop. to_thread carries the admission
            # context so a stop during the lookup still prevents the later mutation.
            try:
                entry = recheck(
                    lambda path: call(path, timeout=CAPABILITIES_TIMEOUT), value, control=True
                )
            except HTTPException as exc:
                if exc.status_code == 409:
                    raise HTTPException(400, exc.detail) from exc
                raise
            return call(
                "/models/" + action,
                json.dumps(
                    dict(provider=entry["provider"], model=entry["model"], device="auto")
                ).encode(),
                timeout=MODEL_CONTROL_TIMEOUT,
            )

        try:
            return await asyncio.to_thread(control)
        except InterruptedError as exc:
            raise HTTPException(409, "Khipu transport stopped this model request") from exc

    @router.get("/requests/{identifier}")
    def retained_request(identifier: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
            raise HTTPException(400, "Invalid generation request")
        return call("/jobs/requests/" + identifier)

    @router.get("/jobs/{identifier}")
    def job(identifier: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
            raise HTTPException(400, "Invalid generation job")
        from .job_status import read_generation_job

        value = read_generation_job(call, identifier)
        # Job metadata remains in GERM. Poll lightweight status rather than transporting
        # the whole conditioning context repeatedly.
        return {
            key: value.get(key)
            for key in ("job_id", "status", "error", "metrics", "created_at", "model")
        }

    @router.post("/jobs/{identifier}/cancel")
    async def cancel(identifier: str, request: Request):
        await payload(request)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identifier):
            raise HTTPException(400, "Invalid generation job")
        return await asyncio.to_thread(call, "/jobs/" + identifier + "/cancel", b"{}")

    @router.get("/simulated/sources")
    def simulated_sources():
        return call("/workspace/simulated/sources", response_limit=2 * 1024 * 1024)

    @router.post("/simulated/render")
    async def simulated_render(request: Request):
        value = await payload(request)
        return await asyncio.to_thread(
            call, "/workspace/simulated/render", json.dumps(value).encode()
        )

    @router.get("/spectral/sources")
    def spectral_sources():
        return call("/workspace/spectral/sources", response_limit=2 * 1024 * 1024)

    @router.post("/native-relisten")
    async def native_relisten(request: Request):
        value = await payload(request)
        value["route_preset"] = "agent-native"
        return await asyncio.to_thread(
            call,
            "/listener/relisten",
            json.dumps(value).encode(),
            response_limit=2 * 1024 * 1024,
        )

    @router.post("/spectral/{action}")
    async def spectral_render(action: str, request: Request):
        if action not in {"audify", "frame"}:
            raise HTTPException(404, "Unknown spectral operation")
        value = await payload(request)
        return await asyncio.to_thread(
            call, "/workspace/spectral/" + action, json.dumps(value).encode()
        )

    @router.get("/research/options")
    def research_options():
        return call("/research/options", response_limit=8 * 1024 * 1024)

    @router.post("/research/run")
    async def research_run(request: Request):
        value = await payload(request)
        return await asyncio.to_thread(call, "/research/run", json.dumps(value).encode())

    def research_id(identifier):
        if not re.fullmatch(
            r"(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})", identifier
        ):
            raise HTTPException(400, "Invalid research job")

    @router.get("/research/jobs/{identifier}")
    def research_detail(identifier: str):
        research_id(identifier)
        return call(f"/research/jobs/{identifier}")

    @router.get("/research/jobs/{identifier}/artifacts/{name}")
    def research_artifact(identifier: str, name: str):
        research_id(identifier)
        media = {
            "transform.wav": "audio/wav",
            "notes.json": "application/json",
            "notes.mid": "audio/midi",
        }
        if name not in media:
            raise HTTPException(404, "Unknown research artifact")
        location = call(f"/research/jobs/{identifier}/artifacts/{name}/resolve")
        configured = os.getenv("GERM_OUTPUT_DIR") or os.getenv("GERMINATOR_OUTPUT_DIR", "")
        if not configured or not Path(configured).is_absolute():
            raise HTTPException(404, "Research storage is not configured")
        root = Path(configured).resolve() / "metadata" / "research" / identifier
        path = Path(location["path"]).resolve()
        if path != root / name or not path.is_file():
            raise HTTPException(404, "Artifact is outside the research store")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != location.get("sha256"):
            raise HTTPException(409, "Artifact changed since receipt")
        return FileResponse(
            path,
            media_type=media[name],
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    return router
