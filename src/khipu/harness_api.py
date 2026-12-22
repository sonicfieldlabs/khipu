"""Operator-only, content-bound auditions. Retention requires a separate local grant."""

import asyncio
import threading
import time
from types import SimpleNamespace

from fastapi import HTTPException, Request
from pydantic import ValidationError

from .antigravity_harness import AntigravityWorker
from .antigravity_transport import Settings as GoogleSettings
from .codex_harness import CodexWorker
from .codex_transport import Settings
from .harness_listening import MAX_WAV, Audition, prepare
from .harness_runtime import Interrupted, Refused
from .harness_transport import parse
from .operation_policy import agent_of, require_local
from .transport import admission_stopped

ADAPTERS = {
    "codex": (CodexWorker, Settings, "openai"),
    "antigravity": (AntigravityWorker, GoogleSettings, "google"),
}


def configured(workspace, registry):
    if not registry or not workspace:
        return {}
    folder = workspace.trial_root / "khipu-harnesses"
    workers = {}
    for name, (worker, config, _) in ADAPTERS.items():
        try:
            settings = config.read(folder / f"{name}.json")
            if settings.workspace_id == workspace.id:
                workers[name] = worker(settings)
        except Refused:
            continue
    if not workers:
        return {}
    try:
        active = registry.active()
        if (
            not active
            or active["id"] != workspace.id
            or active["generation"] != workspace.generation
        ):
            return {}
        manifest = registry.load(workspace.slug)
        if (
            manifest["id"] == workspace.id
            and not manifest.get("eval_preset")
            and not manifest.get("archived")
        ):
            return workers
    except (OSError, Refused, KeyError, ValueError):
        pass
    return {}


def mount_auditions(app, runtime, workspace, registry):
    for name, (_, config, provider) in ADAPTERS.items():
        _mount(app, runtime, workspace, registry, name, config.label, provider)


def _mount(app, runtime, workspace, registry, name, label, provider):
    def worker(request):
        require_local(request)
        if agent_of(request):
            raise HTTPException(403, "Listening auditions require the local operator")
        current = runtime.workers.get(name) if runtime else None
        if not current or current != configured(workspace, registry).get(name):
            raise HTTPException(409, f"The direct {label} listener is disabled or changed")
        return current

    async def run(request, adapter, body=None):
        disconnected = threading.Event()

        def stopped():
            return (
                disconnected.is_set()
                or admission_stopped()
                or configured(workspace, registry).get(name) != adapter
            )

        def execute():
            limits = runtime.limits(provider)
            if limits.billing != "subscription":
                raise Refused(f"{label} requires subscription limits")
            if body is None:
                return adapter.discover(
                    time.monotonic() + min(30, limits.deadline_seconds), stopped
                )
            source, call, window = prepare(body, adapter.settings.tokens_per_turn, harness_id=name)
            memory = None
            if body.remember:
                from .direct_memory import Retention

                memory = Retention(workspace, app.state.disclosure_origins, call, window, request)
            return runtime.execute(
                SimpleNamespace(source=source), call, window, stopped=stopped, memory=memory
            )

        return await connected(request, execute, disconnected)

    @app.post(f"/api/owner/harnesses/{name}/discover")
    async def discover(request: Request):
        return await run(request, worker(request))

    @app.post(f"/api/owner/harnesses/{name}/listen")
    async def listen(request: Request):
        adapter = worker(request)
        data = bytearray()
        try:
            async with asyncio.timeout(20):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > MAX_WAV * 4 // 3 + 16_384:
                        raise HTTPException(413, f"{label} listening packet too large")
                    data.extend(chunk)
            body = Audition.model_validate(parse(data))
        except TimeoutError:
            raise HTTPException(408, f"{label} listening packet timed out") from None
        except (ValidationError, Refused):
            raise HTTPException(422, f"Invalid {label} listening packet") from None
        return await run(request, adapter, body)


def mount_text(app, service):
    """Explicitly selected local accounts, in their submitted order. No model retrieval."""
    from pydantic import Field

    from .direct_memory import digest
    from .direct_text import read
    from .external_access import ExternalAccess
    from .harness_listening import Effort, Text
    from .listening import Selection
    from .model_contracts import Contract, HarnessTarget

    class Record(Contract):
        id: str = Field(pattern=r"^[a-zA-Z0-9_:-]{1,100}$")
        sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    class Inquiry(Contract):
        operation: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,159}$")
        target: HarnessTarget
        effort: Effort
        question: Text
        records: list[Record] = Field(min_length=1, max_length=9)
        allow_external_text: bool = False
        allow_external_memory: bool = False
        allow_external_speech: bool = False

    def operator(request):
        require_local(request)
        if agent_of(request):
            raise HTTPException(403, "Direct text requires the local operator")

    @app.get("/api/owner/harnesses/jobs/{operation}/answer")
    def answer(operation: str, request: Request):
        operator(request)
        return read(service.workspace, service.origins, operation, request)

    async def run(request, task):
        operator(request)
        raw = bytearray()
        try:
            async with asyncio.timeout(20):
                async for chunk in request.stream():
                    if len(raw) + len(chunk) > 16384:
                        raise HTTPException(413, "Text request too large")
                    raw.extend(chunk)
            body = Inquiry.model_validate(parse(raw))
        except TimeoutError:
            raise HTTPException(408, "Text request timed out") from None
        except (ValidationError, Refused):
            raise HTTPException(422, "Invalid direct text request") from None
        if body.target.role != "reasoning" or body.target.harness_id == "oida":
            raise HTTPException(422, "Select a direct reasoning target")
        records = {r.id: r.sha256 for r in body.records}
        if len(records) != len(body.records) or (task == "synthesis" and len(records) < 2):
            raise HTTPException(422, "Choose distinct accounts for the comparison")
        ref = "sha256:" + digest(body.model_dump()["records"])
        source = Selection(
            kind="file",
            ref=ref,
            label="Selected accounts",
            external=ExternalAccess(
                kind="file",
                ref=ref,
                text=body.allow_external_text,
                memory=body.allow_external_memory,
                speech=body.allow_external_speech,
            ),
        )
        disconnected = threading.Event()

        def execute():
            info, _, _ = service.invoke(
                source,
                body.target,
                body.effort,
                body.operation,
                list(records),
                task=task,
                question=body.question,
                expected=records,
                stopped=disconnected.is_set,
            )
            return {**info, **read(service.workspace, service.origins, body.operation, request)}

        return await connected(request, execute, disconnected)

    @app.post("/api/owner/harnesses/inquire")
    async def inquire(request: Request):
        return await run(request, "inquiry")

    @app.post("/api/owner/harnesses/synthesize")
    async def synthesize(request: Request):
        return await run(request, "synthesis")


async def connected(request, execute, disconnected):
    task = asyncio.create_task(asyncio.to_thread(execute))
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=0.2)
            if not task.done() and await request.is_disconnected():
                disconnected.set()
        return task.result()
    except (Refused, Interrupted) as exc:
        raise HTTPException(409, str(exc)) from None
    finally:
        disconnected.set()
