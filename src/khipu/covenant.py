"""Private editor for Oída's canonical listening orientation.

Oída owns ``LISTENING.md``: it stores the document under its own data directory,
which Khipu points at the active workspace, so every workspace keeps its
own revision and Oída records the digest with the passes that used it. The
Khipu never writes that file. When Oída is unreachable Khipu may show
the workspace copy read-only, so an operator can still see which orientation is
in place, but no edit is accepted and nothing is created on disk.
"""

import asyncio
import hashlib
import json
from importlib.resources import files
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from .owners import checked_origin
from .source_inputs import owner_request

MAX_LISTENING_CHARACTERS = 4000


def packaged_listening_document() -> str:
    """Khipu's own listening identity, offered as a starting revision."""
    return files("khipu").joinpath("LISTENING.md").read_text(encoding="utf-8")


def build_router(origins, workspace_context=None):
    router = APIRouter(prefix="/api/owner/covenant")
    origin = checked_origin(origins["oida"]) if origins.get("oida") else None
    starter = packaged_listening_document()

    def workspace_document_path() -> Path | None:
        """Where Oída keeps this workspace's document, for read-only display."""
        if not workspace_context:
            return None
        directory = workspace_context.paths.get("oida")
        return Path(directory) / "LISTENING.md" if directory else None

    def workspace_label() -> str | None:
        return getattr(workspace_context, "slug", None) if workspace_context else None

    def offline_mirror(reason: str) -> dict:
        """Read the workspace copy without creating, changing or locking anything."""
        path = workspace_document_path()
        text = ""
        if path is not None:
            try:
                with path.open("r", encoding="utf-8") as stream:
                    raw = stream.read(MAX_LISTENING_CHARACTERS + 1)
                text = raw[:MAX_LISTENING_CHARACTERS]
            except (OSError, UnicodeDecodeError):
                raise HTTPException(503, reason)
        else:
            raise HTTPException(503, reason)
        return {
            "contract": "oida/listening-identity/v0.1",
            "filename": "LISTENING.md",
            "text": text,
            "active": bool(text.strip()),
            "characters": len(text),
            "max_characters": MAX_LISTENING_CHARACTERS,
            "truncated": len(raw) > len(text),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "role": ("situated orientation; never evidence, apparatus, permission, or covenant"),
            "starter": starter,
            "workspace": workspace_label(),
            "editable": False,
            "source": "workspace_mirror",
            "offline_reason": reason,
        }

    def call(**kwargs):
        if not origin:
            raise HTTPException(503, "Connect Oída to edit LISTENING.md")
        value = owner_request(origin, "/listening", **kwargs)
        return {
            **value,
            "starter": starter,
            "workspace": workspace_label(),
            "editable": True,
            "source": "oida",
        }

    @router.get("")
    def read():
        try:
            return call()
        except HTTPException as exc:
            # Oída owns the document. If it cannot answer, the operator may still
            # read the workspace copy, but nothing is written and no edit is open.
            return offline_mirror(f"Oída is unavailable ({exc.detail}); showing the workspace copy")

    @router.put("")
    async def save(request: Request):
        source = request.headers.get("origin")
        if source and source != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Editing requires the same origin")
        raw = bytearray()
        async with asyncio.timeout(20):
            async for part in request.stream():
                raw.extend(part)
                if len(raw) > 24000:
                    raise HTTPException(413, "Listening document is too large")
        try:
            body = json.loads(raw)
            if (
                set(body) != {"text", "expected_sha256"}
                or not isinstance(body["text"], str)
                or not isinstance(body["expected_sha256"], str)
            ):
                raise ValueError()
        except (ValueError, TypeError):
            raise HTTPException(400, "Text and the loaded revision are required")
        return await asyncio.to_thread(call, data=json.dumps(body).encode(), method="PUT")

    return router
