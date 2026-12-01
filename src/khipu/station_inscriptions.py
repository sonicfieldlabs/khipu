"""Opt-in Station v2 text projection, independent of the immutable v1 stream."""

import asyncio
import json
import os
import threading
from urllib.parse import urlencode

from fastapi import HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from .inscriptions import identifier
from .source_inputs import owner_request

_lock = threading.Lock()


class SharingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    expected_revision: int = Field(ge=0)


def mount(router, *, service, station, origins):
    def path():
        return service().root / "inscriptions-sharing.json"

    def settings():
        target = path()
        if target.is_symlink():
            raise HTTPException(409, "Inscription sharing state must be a regular owner file")
        try:
            value = json.loads(target.read_bytes())
        except FileNotFoundError:
            return dict(contract="khipu/station-inscription-sharing/v1", enabled=False, revision=0)
        except (OSError, ValueError):
            raise HTTPException(409, "Inscription sharing state is unreadable") from None
        if (
            not isinstance(value, dict)
            or value.get("contract") != "khipu/station-inscription-sharing/v1"
            or type(value.get("enabled")) is not bool
            or type(value.get("revision")) is not int
        ):
            raise HTTPException(409, "Inscription sharing state is invalid")
        return value

    def call(owner_path):
        if "oida" not in origins:
            raise HTTPException(503, "Connect Oída to read Station inscriptions")
        return owner_request(origins["oida"], owner_path, response_limit=16 * 1024 * 1024)

    def admitted(request):
        _svc, shared = station(request)
        if not settings()["enabled"]:
            raise HTTPException(403, "Inscription sharing is off; enable it explicitly in Station")
        if not shared["streams"].get("memory"):
            raise HTTPException(403, "The Station memory stream is not shared")

    @router.get("/api/owner/station/inscriptions/settings")
    def current_settings():
        with _lock:
            return settings()

    @router.put("/api/owner/station/inscriptions/settings")
    def share(body: SharingBody):
        with _lock:
            previous = settings()
            if body.expected_revision != previous["revision"]:
                raise HTTPException(409, "Inscription sharing revision changed; reload it")
            value = dict(previous, enabled=body.enabled, revision=previous["revision"] + 1)
            target = path()
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_suffix(".new")
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as stream:
                json.dump(value, stream)
            os.replace(temp, target)
            return value

    @router.get("/api/station/v2/inscriptions")
    async def records(
        request: Request,
        limit: int = Query(50, ge=1, le=200),
        output_kind: str | None = None,
        form: str | None = None,
        query: str | None = Query(None, max_length=200),
        cursor: str | None = Query(None, max_length=43),
    ):
        admitted(request)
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
        value = await asyncio.to_thread(call, "/representations/station?" + urlencode(params))
        admitted(request)
        return value

    @router.get("/api/station/v2/inscriptions/{record_id}")
    async def detail(record_id: str, request: Request):
        admitted(request)
        value = await asyncio.to_thread(call, "/representations/station/" + identifier(record_id))
        admitted(request)
        return value
