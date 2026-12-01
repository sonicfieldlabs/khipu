"""Fixed owner routes for primary inscriptions and scoped LISTENING.md use.

Oída owns execution and profile custody. Khipu admits the enclosing workspace,
classifies every mutation and forwards exact bytes without hosting credentials.
"""

import asyncio
import json
import re
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

from fastapi import APIRouter, HTTPException, Query, Request

from .owners import checked_origins
from .source_inputs import owner_request

MAX_BODY = 2 * 1024 * 1024


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,255}", value):
        raise HTTPException(422, "Invalid owner identity")
    return quote(value, safe="")


def build_router(origins, *, workspace_context=None):
    origins = checked_origins(origins)
    router = APIRouter(prefix="/api/owner")

    def call(path, body=None, *, method=None, timeout=60):
        if "oida" not in origins:
            raise HTTPException(503, "Connect Oída for primary inscriptions")
        return owner_request(
            origins["oida"],
            path,
            data=None if body is None else json.dumps(body, ensure_ascii=False).encode(),
            method=method,
            timeout=timeout,
            response_limit=16 * 1024 * 1024,
        )

    async def body(request, fields, *, required=()):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Same-origin owner controls are required")
        raw = bytearray()
        try:
            async with asyncio.timeout(30):
                async for chunk in request.stream():
                    if len(raw) + len(chunk) > MAX_BODY:
                        raise HTTPException(413, "Inscription request exceeds 2 MiB")
                    raw.extend(chunk)
        except TimeoutError as exc:
            raise HTTPException(408, "Inscription request timed out") from exc
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(422, "Inscription request must be JSON") from exc
        if not isinstance(value, dict) or set(value) - set(fields) or set(required) - set(value):
            raise HTTPException(422, "Unexpected or missing inscription fields")
        return value

    def capabilities():
        value = call("/representations/capabilities")
        if (
            value.get("contract") != "oida/representation-execution/v1"
            or not value.get("workspace_ref")
            or not value.get("actor_ref")
        ):
            raise HTTPException(409, "Oída has not supplied the current inscription interface")
        if workspace_context is not None and value["workspace_ref"] != workspace_context.id:
            raise HTTPException(409, "Inscription owner belongs to another workspace")
        return value

    def scope(value):
        from akouo_contract.listening_profiles import _scope

        current = capabilities()
        path = value.get("scope_path")
        if (
            not isinstance(path, list)
            or not path
            or path[0] != dict(kind="workspace", ref=current["workspace_ref"])
        ):
            raise HTTPException(409, "Use the current authenticated inscription workspace")
        try:
            _scope(path)
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid inscription scope path") from None
        if any(item["kind"] not in {"workspace", "workflow"} for item in path):
            raise HTTPException(
                422,
                "Run and swarm scopes need an authenticated coordinator adapter; invocations are owner assigned",
            )
        if "party_refs" in value and value["party_refs"] != [current["actor_ref"]]:
            raise HTTPException(
                403, "This host has no authenticated multi-party participant roster"
            )
        return value

    async def send(request, path, fields, required=(), *, method="POST", scoped=False, timeout=60):
        value = await body(request, fields, required=required)
        if scoped:
            await asyncio.to_thread(scope, value)
        return await asyncio.to_thread(call, path, value, method=method, timeout=timeout)

    @router.get("/inscriptions/capabilities")
    def current_capabilities():
        return capabilities()

    @router.get("/inscriptions/providers")
    def providers():
        return call("/representations/providers")

    @router.get("/inscriptions/providers/{provider_id}/models")
    def models(provider_id: str):
        identifier(provider_id)
        return call("/reasoning/models?" + urlencode({"provider_id": provider_id}))

    @router.post("/inscriptions/execute")
    async def execute(request: Request):
        from akousma import new_id

        value = await body(
            request,
            {
                "source",
                "source_ref",
                "intent",
                "provider_id",
                "model_id",
                "scope_path",
                "authority_ref",
                "remember",
                "selection",
                "context_inputs",
                "context_selections",
                "return_to",
                "expected_profile_generation",
            },
            required={"intent", "provider_id", "model_id", "scope_path"},
        )
        await asyncio.to_thread(scope, value)
        expected = value.get("expected_profile_generation")
        if expected is not None:
            if type(expected) is not int or expected < 0:
                raise HTTPException(422, "Invalid inspected profile generation")
            current = await asyncio.to_thread(call, "/listening/profiles")
            if current["generation"] != expected:
                raise HTTPException(
                    409, "Adoption state changed; re-inspect LISTENING.md before execution"
                )
        value["operation_ref"] = new_id("opr")
        return await asyncio.to_thread(call, "/representations/execute", value, timeout=180)

    @router.get("/inscriptions/executions/{operation_ref}")
    def execution(operation_ref: str):
        return call("/representations/executions/" + identifier(operation_ref))

    @router.get("/history/inscriptions")
    def records(
        limit: int = Query(50, ge=1, le=200),
        output_kind: str | None = None,
        form: str | None = None,
        query: str | None = Query(None, max_length=200),
        cursor: str | None = Query(None, max_length=43),
    ):
        params = {
            "limit": limit,
            **{
                k: v
                for k, v in dict(
                    output_kind=output_kind, form=form, query=query, cursor=cursor
                ).items()
                if v is not None
            },
        }
        return call("/representations/records?" + urlencode(params))

    @router.get("/history/inscriptions/{record_id}")
    def detail(record_id: str):
        return call("/representations/records/" + identifier(record_id))

    @router.post("/history/inscriptions/{record_id}/revisit")
    async def revisit(record_id: str, request: Request):
        return await send(
            request,
            "/representations/records/" + identifier(record_id) + "/revisit",
            {"representation_ref", "context_basis", "account_refs"},
            {"representation_ref"},
        )

    @router.get("/listening-profiles")
    def profiles(scope_path: str | None = Query(None, max_length=4096)):
        from akouo_contract.listening_profiles import active_adoptions

        caps = capabilities()
        try:
            selected = (
                json.loads(scope_path)
                if scope_path
                else [dict(kind="workspace", ref=caps["workspace_ref"])]
            )
            scope(dict(scope_path=selected))
            state = call("/listening/profiles")
            active = active_adoptions(state, selected, datetime.now(UTC).isoformat())
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid authenticated profile scope") from None
        return dict(
            contract="khipu/listening-profiles/v1",
            state=state,
            scope_path=selected,
            active_adoptions=active,
            actor_ref=caps["actor_ref"],
        )

    @router.get("/listening-profiles/presets")
    def presets():
        return call("/listening/profiles/presets")

    @router.post("/listening-profiles/presets/{name}")
    async def import_preset(name: str, request: Request):
        await body(request, set())
        if name not in {"minimal", "research", "phantom-acoustics", "covenant", "swarm"}:
            raise HTTPException(404, "Unknown canonical LISTENING.md preset")
        return await asyncio.to_thread(call, "/listening/profiles/presets/" + name, {})

    @router.put("/listening-profiles/drafts")
    async def save_draft(request: Request):
        return await send(
            request,
            "/listening/profiles/drafts",
            {"document_id", "text", "expected_sha256"},
            {"document_id", "text"},
            method="PUT",
        )

    @router.get("/listening-profiles/drafts/{document_id}")
    def draft(document_id: str):
        return call("/listening/profiles/drafts/" + identifier(document_id))

    @router.post("/listening-profiles/revisions")
    async def freeze(request: Request):
        return await send(
            request,
            "/listening/profiles/revisions",
            {
                "document_id",
                "expected_sha256",
                "authors",
                "terms_ref",
                "purpose",
                "previous_revision",
                "fork",
            },
            {"document_id", "expected_sha256", "authors", "terms_ref"},
        )

    @router.get("/listening-profiles/revisions/{revision_ref}")
    def revision(revision_ref: str):
        return call("/listening/profiles/revisions/" + identifier(revision_ref))

    @router.post("/listening-profiles/authorities")
    async def authority(request: Request):
        return await send(
            request,
            "/listening/profiles/authorities",
            {"scope_path", "party_refs", "actions", "basis"},
            {"scope_path", "party_refs", "actions", "basis"},
            scoped=True,
        )

    @router.delete("/listening-profiles/authorities/{authority_ref}")
    async def revoke_authority(authority_ref: str, request: Request):
        await body(request, set())
        return await asyncio.to_thread(
            call,
            "/listening/profiles/authorities/" + identifier(authority_ref),
            {},
            method="DELETE",
        )

    @router.post("/listening-profiles/adoptions")
    async def adopt(request: Request):
        return await send(
            request,
            "/listening/profiles/adoptions",
            {
                "revision_ref",
                "scope_path",
                "party_refs",
                "authority_ref",
                "expected_generation",
                "replace_ref",
                "expires_at",
            },
            {"revision_ref", "scope_path", "party_refs", "authority_ref", "expected_generation"},
            scoped=True,
        )

    @router.post("/listening-profiles/adoptions/{adoption_ref}/revoke")
    async def revoke_adoption(adoption_ref: str, request: Request):
        return await send(
            request,
            "/listening/profiles/adoptions/" + identifier(adoption_ref) + "/revoke",
            {"authority_ref", "expected_generation"},
            {"authority_ref", "expected_generation"},
        )

    @router.get("/inscriptions/terms/{terms_ref}")
    def terms(terms_ref: str):
        return call("/representations/terms/" + identifier(terms_ref))

    @router.put("/inscriptions/terms/{terms_ref}")
    async def declare_terms(terms_ref: str, request: Request):
        return await send(
            request,
            "/representations/terms/" + identifier(terms_ref),
            {"actions", "basis", "expected_revision", "active", "expires_at"},
            {"actions", "basis"},
            method="PUT",
        )

    return router
