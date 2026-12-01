"""Separately scoped visitor intake; execution belongs to a local operator worker."""

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager, suppress

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .intake import MAX_BYTES, Inbox, Refused

BODY_TIMEOUT_SECONDS = 30


def mount(app, inbox: Inbox):
    router = APIRouter()

    @app.middleware("http")
    async def intake_boundary(request, call_next):
        if request.url.path.startswith(
            (
                "/api/public/",
                "/api/sent",
                "/api/appeal",
                "/api/receipts",
                "/api/covenant",
            )
        ):
            try:
                await asyncio.to_thread(
                    inbox.rate, request.client.host if request.client else "unknown"
                )
                if request.method == "POST" and request.headers.get("origin") not in (
                    None,
                    str(request.base_url).rstrip("/"),
                ):
                    raise Refused("Submission requires the same origin", 403)
                await asyncio.to_thread(inbox.sweep)
            except Refused as exc:
                return JSONResponse(
                    {"detail": str(exc)},
                    status_code=exc.status,
                    headers={"Cache-Control": "no-store"},
                )
        return await call_next(request)

    def token(request):
        return request.headers.get("authorization", "").removeprefix("Bearer ")

    async def receive(request, kind):
        limit = MAX_BYTES if kind == "sound" else 8192
        expected = "audio/wav" if kind == "sound" else "text/plain"
        if request.headers.get("content-type", "").split(";")[0] != expected:
            raise HTTPException(415, "Choose the declared WAV or UTF-8 text encoding")
        try:
            # Check credentials and covenant before reading or decoding the body.
            inbox.admission(
                token(request),
                request.headers.get("idempotency-key"),
                request.headers.get("x-artifact-covenant"),
            )
            data = bytearray()
            try:
                async with asyncio.timeout(BODY_TIMEOUT_SECONDS):
                    async for chunk in request.stream():
                        data.extend(chunk)
                        if len(data) > limit:
                            raise HTTPException(413, "Submission exceeds its byte limit")
            except TimeoutError as exc:
                raise HTTPException(408, "Submission body timed out") from exc
            return await asyncio.to_thread(
                inbox.submit,
                token(request),
                request.headers.get("idempotency-key"),
                kind,
                bytes(data),
                request.headers.get("x-artifact-covenant"),
            )
        except Refused as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.get("/api/covenant")
    def covenant():
        return inbox.covenant()

    @router.post("/api/sent", status_code=202)
    async def sent(request: Request):
        return await receive(request, "sound")

    @router.post("/api/appeal", status_code=202)
    async def appeal(request: Request):
        return await receive(request, "appeal")

    @router.get("/api/receipts/{identifier}")
    def receipt(identifier: str, request: Request):
        try:
            return inbox.get(identifier, token(request))
        except Refused as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.post("/api/receipts/{identifier}/withdraw")
    def withdraw(identifier: str, request: Request):
        try:
            return inbox.get(identifier, token(request), cancel=True)
        except Refused as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    task = None

    async def cleanup():
        while True:
            await asyncio.sleep(5)
            try:
                await asyncio.to_thread(inbox.sweep)
            except (OSError, sqlite3.Error):
                logging.getLogger(__name__).warning(
                    "Intake cleanup failed; retrying on the next sweep"
                )

    async def start():
        nonlocal task
        task = asyncio.create_task(cleanup())

    async def stop():
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await asyncio.to_thread(inbox.sweep)

    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original_lifespan(application) as state:
            await start()
            try:
                yield state
            finally:
                await stop()

    app.router.lifespan_context = lifespan
    app.include_router(router)
