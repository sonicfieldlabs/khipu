"""Bounded owner JSON responses with a fresh final disclosure check.

Ordinary typed routes retain their original value until the final check, avoiding
middleware reparsing and a second successful serialization. Explicit/streamed
JSON responses use the bounded fallback. Binary media keeps its route's policy.
"""

import asyncio
import json

from fastapi import HTTPException
from starlette.responses import JSONResponse, Response

from .disclosure import _partial_monitor, ensure_routing_ids, routing_decision_ids


def response_limit(path):
    if path.startswith("/api/owner/history/executions/"):
        return 1024 * 1024
    if path == "/api/owner/monitoring/state":
        return 16 * 1024 * 1024
    return 32 * 1024 * 1024


def is_owner_json(scope, status):
    return (
        scope.get("path", "").startswith("/api/owner/")
        and scope.get("method") != "HEAD"
        and status < 400
    )


async def checked(value, scope, origins):
    identifiers = routing_decision_ids(value) | set(
        scope.get("state", {}).get("routing_dependencies", ())
    )
    try:
        # Slow owner reads can occupy every worker. Only a nonempty set
        # of decisions needs a final round trip to Oída.
        if identifiers:
            await asyncio.to_thread(ensure_routing_ids, identifiers, origins)
    except HTTPException:
        if scope["path"] == "/api/owner/monitoring/state":
            return _partial_monitor(value)
        raise
    if refs := scope.get("state", {}).get("text_records"):
        from .direct_text import ensure_current as check_accounts

        await asyncio.to_thread(check_accounts, origins, refs)
    if records := scope.get("state", {}).get("direct_records"):
        from starlette.requests import Request

        from .direct_memory import ensure_current, reader

        await asyncio.to_thread(ensure_current, reader(Request(scope)), origins, records)
    if scope["path"] == "/api/owner/monitoring/state" and not value.get("disclosure"):
        return {
            **value,
            "disclosure": {"state": "complete", "unavailable_sections": [], "reason": None},
        }
    return value


class OwnerJSONResponse(JSONResponse):
    def __init__(self, content, **kwargs):
        self._content = content
        self._rendered = False
        # Defer JSON serialization until __call__ so owner routes checked by
        # disclosure serialize once instead of twice.
        super().__init__(None, **kwargs)

    def _serialize(self, value, *, limit: int | None = None) -> None:
        self.body = self.render(value)
        if limit is not None and len(self.body) > limit:
            raise HTTPException(413, "Owner JSON response exceeds its declared size bound")
        self.headers["content-length"] = str(len(self.body))
        self._rendered = True

    async def __call__(self, scope, receive, send):
        value, self._content = self._content, None
        if is_owner_json(scope, self.status_code):
            try:
                limit = response_limit(scope["path"])
                origins = getattr(scope["app"].state, "disclosure_origins", {})
                if origins:
                    value = await checked(value, scope, origins)
                self._serialize(value, limit=limit)
                scope.setdefault("state", {})["response_disclosure_done"] = True
            except HTTPException as exc:
                scope.setdefault("state", {})["response_disclosure_done"] = True
                return await JSONResponse({"detail": exc.detail}, status_code=exc.status_code)(
                    scope, receive, send
                )
        elif not self._rendered:
            self._serialize(value)
        return await super().__call__(scope, receive, send)


async def finalize_response(response, request, origins):
    """Fallback for explicit JSON/streaming responses; never send a partial body."""
    raw = bytearray()
    try:
        maximum = response_limit(request.url.path)
        async for part in response.body_iterator:
            if len(raw) + len(part) > maximum:
                raise HTTPException(413, "Owner JSON response exceeds its declared size bound")
            raw.extend(part)
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(502, "Owner returned invalid or excessively nested JSON") from exc
        projected = await checked(value, request.scope, origins)
        body = (
            bytes(raw) if projected is value else json.dumps(projected, ensure_ascii=False).encode()
        )
        headers = dict(response.headers)
        headers["content-length"] = str(len(body))
        return Response(
            body, status_code=response.status_code, headers=headers, background=response.background
        )
    except HTTPException as exc:
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, background=response.background
        )
    finally:
        await response.body_iterator.aclose()
