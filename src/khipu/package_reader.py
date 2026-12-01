"""A separate loopback reader for verified local/editorial package copies.

It has no owner URLs, credentials, private control routes, intake or publisher.
Editorial authority is verified as editorial authority, never as a public licence.
An explicit future public-audience/release contract is required for internet use.
"""

import hashlib
import html
import ipaddress
import json
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from .export_safety import open_regular
from .station_package import PackageError, verify


def build_reader(directory: Path, *, audience="local", lease_seconds=30, clock=time.monotonic):
    if (
        audience not in {"local", "editorial"}
        or type(lease_seconds) is not int
        or not 1 <= lease_seconds <= 300
    ):
        raise ValueError("Reader audience or lease refused")
    if audience == "editorial":
        from .station_publication import verify_publication

        manifest = verify_publication(directory)
    else:
        manifest = verify(directory)
    if sum(row["bytes"] for row in manifest["files"]) > 32 * 1024**2:
        raise PackageError("Reader snapshot exceeds 32 MiB")
    frozen = {}
    for row in manifest["files"]:
        with open_regular(Path(directory) / row["path"]) as stream:
            raw = stream.read(row["bytes"] + 1)
        if len(raw) != row["bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise PackageError("Package changed while the reader was freezing it")
        frozen[row["path"]] = raw
    content = json.loads(frozen["content.json"])
    timeline = json.loads(frozen["timeline.json"])
    audio = json.loads(frozen["audio.json"])
    text = "".join(
        "<article><h2>"
        + html.escape(item["ref"]["kind"])
        + "</h2><p>"
        + html.escape(item.get("text", item["state"]))
        + "</p></article>"
        for item in content["items"]
    )
    assets = {}
    players = []
    for item in audio["items"]:
        if item["state"] != "included":
            continue
        raw = frozen[item["file"]]
        digest = hashlib.sha256(raw).hexdigest()
        assets[digest] = raw
        players.append(
            f'<figure><figcaption>{html.escape(item.get("alias", "Audio"))}</figcaption><audio controls preload="none" src="/audio/{digest}.wav"></audio></figure>'
        )
    document = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Listening package reader</title><style>body{font:18px system-ui;max-width:60rem;margin:auto;padding:1rem;overflow-wrap:anywhere}audio{max-width:100%}article{border-top:1px solid;padding-block:1rem}</style>"
        "<body><main><h1>Listening package reader</h1><p>"
        + html.escape(audience)
        + " copy. This reader establishes no public licence. Later withdrawal cannot recall a copied package.</p>"
        + text
        + "".join(players)
        + f"<p>{len(timeline['events'])} retained timeline events. No operator controls or intake are available here.</p></main></body></html>"
    )
    expires = clock() + lease_seconds
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        nonlocal document
        try:
            local = (
                request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
            )
            host = request.url.hostname
            authority = host == "localhost" or ipaddress.ip_address(host or "").is_loopback
        except ValueError:
            local, authority = False, False
        if not local or not authority:
            return Response(status_code=403)
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"} or (
            origin and origin != str(request.base_url).rstrip("/")
        ):
            return Response(status_code=403)
        if clock() >= expires:
            frozen.clear()
            assets.clear()
            document = ""
            return Response("Reader lease expired", status_code=410)
        if request.method not in {"GET", "HEAD"}:
            return Response(status_code=405)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            }
        )
        return response

    @app.get("/", response_class=HTMLResponse)
    def index():
        return document

    @app.get("/audio/{digest}.wav")
    def sound(digest: str):
        raw = assets.get(digest)
        if raw is None:
            raise HTTPException(404)
        return Response(raw, media_type="audio/wav")

    return app
