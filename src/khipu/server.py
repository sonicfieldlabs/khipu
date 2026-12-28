"""A loopback reader; existing Akousmata owns disclosure and public counts."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import tomllib
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse

from .build_identity import AssetVerification
from .compatibility import (
    CompatibilityConflict,
    environment_value,
    legacy_environment_names,
    workspace_header_values,
    workspace_headers,
)

_TAILSCALE_IPV4 = ipaddress.ip_network("100.64.0.0/10")
_TAILSCALE_IPV6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def _trusted_tailnet_peer(peer: ipaddress._BaseAddress | None) -> bool:
    """Accept loopback or a source-preserved Tailscale Serve client."""
    return bool(
        peer is not None
        and (peer.is_loopback or peer in _TAILSCALE_IPV4 or peer in _TAILSCALE_IPV6)
    )


# Hosts admitted only under test: the suite's client calls itself "testserver", a single-label name
# a hostile local resolver could point at loopback, so it is never admitted in a running Khipu.
# tests/conftest.py sets it.
TEST_HOSTS: tuple[str, ...] = ()


class TailnetIngressMiddleware:
    """Accept one exact HTTPS origin from a trusted Tailscale Serve proxy."""

    def __init__(self, app, allowed_origins: tuple[str, ...]):
        self.app = app
        self.allowed = {}
        for value in allowed_origins:
            authority, origin = _tailnet_origin(value)
            host = urlsplit(origin).hostname or ""
            if not host.endswith(".ts.net"):
                raise ValueError("Tailnet origins must use an exact ts.net host")
            self.allowed[authority] = origin

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = scope.get("headers", [])
        hosts = [v for k, v in headers if k.lower() == b"host"]
        origins = [v for k, v in headers if k.lower() == b"origin"]
        if len(hosts) != 1 or len(origins) > 1:
            response = PlainTextResponse("Ambiguous request authority", status_code=400)
            return await response(scope, receive, send)

        try:
            authority = hosts[0].decode("ascii").lower()
            parsed_host = urlsplit("//" + authority)
            if (
                not parsed_host.hostname
                or parsed_host.username
                or parsed_host.password
                or parsed_host.path
                or parsed_host.query
                or parsed_host.fragment
            ):
                raise ValueError()
            normalized = parsed_host.hostname.lower()
            if parsed_host.port and parsed_host.port != 443:
                normalized += f":{parsed_host.port}"
        except (UnicodeDecodeError, ValueError):
            response = PlainTextResponse("Invalid request authority", status_code=400)
            return await response(scope, receive, send)

        external_origin = self.allowed.get(normalized)
        if external_origin:
            try:
                peer = ipaddress.ip_address(scope.get("client", ("", 0))[0])
            except ValueError:
                peer = None
            if not _trusted_tailnet_peer(peer):
                response = PlainTextResponse("Tailnet proxy is not trusted", status_code=403)
                return await response(scope, receive, send)
            method = str(scope.get("method", "GET")).upper()
            origin = origins[0].decode("ascii") if origins else None
            try:
                normalized_origin = _tailnet_origin(origin)[1] if origin is not None else None
            except (TypeError, UnicodeError, ValueError):
                normalized_origin = None
            if origin is not None and normalized_origin != external_origin:
                response = PlainTextResponse("Same-origin access required", status_code=403)
                return await response(scope, receive, send)
            if method in {"POST", "PUT", "PATCH", "DELETE"} and origin is None:
                response = PlainTextResponse("Mutation requires an Origin", status_code=403)
                return await response(scope, receive, send)
            server_port = scope.get("server", ("", 80))[1] if scope.get("server") else 80
            local_host = f"127.0.0.1:{server_port}"
            filtered_headers = [
                (k, v)
                for k, v in headers
                if k.lower() not in {b"host", b"origin", b"forwarded"}
                and not k.lower().startswith(b"x-forwarded-")
            ]
            filtered_headers.append((b"host", local_host.encode()))
            if origins:
                filtered_headers.append((b"origin", f"http://{local_host}".encode()))

            scope = dict(
                scope,
                scheme="http",
                headers=filtered_headers,
                state={**scope.get("state", {}), "ingress": "tailnet"},
            )

            async def boundary(message):
                if message["type"] == "http.response.start":
                    hs = []
                    for k, v in message.get("headers", []):
                        if k.lower() == b"location":
                            try:
                                location = urlsplit(v.decode("latin1"))
                                if location.scheme == "http" and location.netloc.lower() in {
                                    local_host,
                                    f"localhost:{server_port}",
                                }:
                                    v = urlunsplit(
                                        (
                                            "https",
                                            normalized,
                                            location.path,
                                            location.query,
                                            location.fragment,
                                        )
                                    ).encode()
                            except (UnicodeError, ValueError):
                                pass
                        if k.lower() not in {b"cache-control", b"x-robots-tag"}:
                            hs.append((k, v))
                    hs.extend(
                        [
                            (b"x-robots-tag", b"noindex, nofollow, noarchive"),
                            (b"cache-control", b"no-store"),
                        ]
                    )
                    message = dict(message, headers=hs)
                await send(message)

            return await self.app(scope, receive, boundary)

        return await self.app(scope, receive, send)


def _tailnet_origin(value: str) -> tuple[str, str]:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Tailnet origins must be exact HTTPS origins")
    host = parsed.hostname.lower()
    if not host.endswith(".ts.net"):
        raise ValueError("Tailnet origins must use an exact ts.net host")
    port = parsed.port
    authority = host + (f":{port}" if port and port != 443 else "")
    return authority, urlunsplit(("https", authority, "", "", ""))


def _checkout_static() -> Path | None:
    """Use source assets only when this module is inside this project's checkout."""
    root = Path(__file__).parents[2]
    metadata = root / "pyproject.toml"
    candidate = root / "dist"
    try:
        project = tomllib.loads(metadata.read_text(encoding="utf-8"))["project"]
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError):
        return None
    return (
        candidate
        if project.get("name") in {"sonicfield-khipu", "sonicfield-telar", "listeningstackweb"}
        and candidate.is_dir()
        else None
    )


def create_app(
    static_dir: Path | None = None,
    *,
    with_store: bool = False,
    public_only: bool = False,
    owner_urls: dict[str, str] | None = None,
    intake=None,
    tailnet_origins: tuple[str, ...] = (),
    workspace_registry=None,
    workspace_context=None,
) -> FastAPI:
    from .runtime_identity import snapshot

    identity = snapshot()
    default_static = Path(__file__).parent / "static"
    if not default_static.is_dir() and (checkout_static := _checkout_static()) is not None:
        default_static = checkout_static
    effective_static = static_dir or default_static
    if intake is not None and intake.root.is_relative_to(effective_static.resolve()):
        raise ValueError("Private intake cannot be stored inside the served static tree")
    if public_only and owner_urls:
        raise ValueError("Public-only mode cannot enable owner controls")
    if workspace_context is not None and not owner_urls:
        raise ValueError("Workspace mode requires owner controls")
    from .response_disclosure import OwnerJSONResponse, finalize_response

    app = FastAPI(
        title="Khipu",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        default_response_class=OwnerJSONResponse,
    )
    allowed_hosts = ["127.0.0.1", "localhost", "[::1]", *TEST_HOSTS]
    allowed_hosts.extend(_tailnet_origin(value)[0] for value in tailnet_origins)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    if intake is not None:
        from .delivery import mount

        mount(app, intake)
    if owner_urls:
        from .playback import install_playback_gate

        install_playback_gate(app, "/api/owner")
        from .owners import checked_origins

        owner_urls = checked_origins(owner_urls)
        app.state.disclosure_origins = owner_urls
        from .harness_runtime import mount as mount_harnesses

        mount_harnesses(app, workspace_context, workspace_registry)
        from .owner_binding import configure as configure_owner_binding

        configure_owner_binding(owner_urls, workspace_context)
        from .covenant import build_router as covenant_router

        app.include_router(covenant_router(owner_urls, workspace_context=workspace_context))
        from .owners import build_router
        from .source_inputs import build_router as source_router

        app.include_router(source_router(owner_urls))
        from .arrivals import build_router as arrivals_router

        arrivals = arrivals_router()
        app.include_router(arrivals)
        from .pools import build_router as pools_router

        app.include_router(pools_router())
        from .inscriptions import build_router as inscription_router

        app.include_router(inscription_router(owner_urls, workspace_context=workspace_context))
        from .listening import build_router as listening_router

        listener = listening_router(owner_urls)
        app.include_router(listener)
        arrivals.link_note = listener.link_note
        from .situated import SituatedRunner

        def situated_request(owner, path, payload=None, **kwargs):
            return listener.call(path, payload, owner=owner, **kwargs)

        situated = SituatedRunner(
            owner_urls,
            listener.execute_selection,
            request=situated_request,
        )
        situated.direct_text = app.state.direct_text
        listener.after_listen = situated.after_listen
        listener.situated = situated
        from .control import build_router as control_router

        control = control_router(owner_urls, listener.execute_selection, situated)
        app.include_router(control)
        from .acoustics import build_router as acoustics_router

        app.include_router(
            acoustics_router(owner_urls, control_getter=getattr(control, "get_service", None))
        )
        from .programs import build_router as programs_router

        programs = programs_router(control.get_service)
        app.include_router(programs)
        from .modulation_router import build_router as modulation_router

        app.include_router(modulation_router(owner_urls, control.get_service, programs.get_service))
        from .monitoring import build_router as monitoring_router

        app.include_router(
            monitoring_router(
                owner_urls,
                control.get_service,
                programs.get_service,
                situated,
                lambda: app.state.transport(),
                lambda: (
                    workspace_context is None
                    or bool(
                        workspace_registry
                        and (active := workspace_registry.active())
                        and active.get("id") == workspace_context.id
                        and active.get("generation") == workspace_context.generation
                    )
                ),
            )
        )
        from .discovery import build_router as discovery_router
        from .history import build_router as history_router
        from .local_research import build_router as local_research_router
        from .sonicfield import build_router as sonicfield_router

        app.include_router(sonicfield_router(owner_urls))
        app.include_router(local_research_router(owner_urls))

        discovery = discovery_router(
            owner_urls, listener.execute_selection, situated, control.get_service
        )
        app.include_router(discovery)
        from .transport import mount as mount_transport

        mount_transport(
            app,
            owner_urls,
            control.get_service,
            programs.get_service,
            discovery.get_service,
            situated,
        )
        from .sessions import build_router as sessions_router

        sessions = sessions_router(control.get_service)
        app.include_router(sessions)
        app.include_router(sessions.decisions)
        app.include_router(sessions.direction)
        app.state.sessions = sessions.get_service

        from contextlib import asynccontextmanager

        previous_sessions_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def _sessions_lifespan(application):
            async with previous_sessions_lifespan(application):
                from .state_paths import station_root

                if station_root() is not None:
                    try:
                        sessions.get_service()
                    except HTTPException:
                        pass
                yield

        app.router.lifespan_context = _sessions_lifespan
        from .listening_queue import build_router as queue_router
        from .monitoring_brief import build_router as brief_router

        queue = queue_router(
            control.get_service,
            programs.get_service,
            app.state.transport,
            workspace=workspace_context,
        )
        app.include_router(queue)
        from .line import build_router as line_router

        app.include_router(
            line_router(
                queue,
                sessions.get_service,
                app.state.transport,
                control.get_service,
                programs.get_service,
                workspace=workspace_context,
                workspace_registry=workspace_registry,
            )  # fmt: skip
        )
        app.include_router(
            brief_router(control.get_service, programs.get_service, app.state.transport)
        )
        app.include_router(
            history_router(
                owner_urls,
                control.get_service,
                programs.get_service,
                situated,
                discovery.get_service,
                app.state.transport,
            )
        )
        from .benchmark.api import build_router as benchmark_router
        from .observatory import build_router as observatory_router

        benchmark = benchmark_router(
            owner_urls,
            workspace_context=workspace_context,
            transport=app.state.transport,
            workspace_registry=workspace_registry,
        )
        app.state.transport_participants.append(benchmark.campaigns)
        app.include_router(benchmark)
        from .train.api import build_router as train_router

        train = train_router(owner_urls, workspace_context=workspace_context)
        app.state.train = train.service
        # A transport stop cancels a running Train attempt; close waits for its worker.
        app.state.transport_participants.append(train.service)
        # A transport stop reaches a running session too; close waits for its worker.
        app.state.transport_participants.append(sessions.participant)
        app.include_router(train)

        obs_router = observatory_router(
            owner_urls,
            control.get_service,
            programs.get_service,
            situated,
            discovery.get_service,
            app.state.transport,
        )
        app.include_router(obs_router)
        from .memory import build_router as memory_router

        app.include_router(memory_router(owner_urls))
        from .evidence import build_router as evidence_router

        app.include_router(evidence_router(owner_urls))
        from .acoustic import build_router as acoustic_router

        app.include_router(acoustic_router(owner_urls))
        from .analysis import build_router as analysis_router

        app.include_router(analysis_router(owner_urls))
        from .reasoning import build_router as reasoning_router

        app.include_router(reasoning_router(owner_urls, situated))
        from .routing import build_router as khipu_routing_router

        app.include_router(khipu_routing_router(owner_urls, situated))
        from .federation import build_router as federation_router

        app.include_router(federation_router(owner_urls, app.state.harness_runtime))
        from .generation import build_router as generation_router

        app.include_router(generation_router(owner_urls))
        from .updates import build_router as updates_router

        app.include_router(updates_router())
        app.include_router(build_router(owner_urls))
        from .station_api import build_router as station_router

        # Read-only routes for the Listening Station, and the Station section's settings.
        station = station_router(owner_urls, workspace_context=workspace_context)
        app.include_router(station)
        from .relay import build_router as relay_router
        from .runtime_identity import snapshot as runtime_identity

        # The relay hands a closed session's publication to a receiver on this computer.
        relay = relay_router(
            station.station_service, workspace_context=workspace_context, identity=runtime_identity
        )
        app.include_router(relay)
        app.state.relay = relay.relay_service
    if with_store:
        configured = os.environ.get("AKOUSMATA_PATH")
        if not configured or not Path(configured).is_absolute():
            raise ValueError("An explicit absolute AKOUSMATA_PATH is required")
        # Only the upstream read-only router is exposed. Never mount its owner app.
        from akousmata_app.server import public_router

        app.include_router(public_router)
        from .journal import PublicJournal, ResetRequired

        journal = PublicJournal(Path(configured))

        @app.get("/api/public/journal")
        @app.get("/api/public/snapshot")
        def public_journal(
            request: Request,
            epoch: str | None = None,
            after: int = Query(0, ge=0),
            limit: int = Query(100, ge=1, le=200),
            at: int | None = Query(None, ge=0),
        ):
            try:
                return journal.read(
                    epoch=epoch,
                    after=after,
                    limit=limit,
                    at=at,
                    snapshot=request.url.path.endswith("/snapshot"),
                )
            except ResetRequired as exc:
                raise HTTPException(409, str(exc)) from exc

    else:

        @app.get("/api/public/{path:path}")
        def store_unavailable(path: str):
            return JSONResponse(
                {"detail": "No public store is configured"},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )

    from .operation_policy import ingress, operation_for

    @app.middleware("http")
    async def response_boundary(request: Request, call_next):
        if (
            request.method.upper() in {"GET", "HEAD"}
            and request.url.path.startswith(("/api/owner/", "/api/station/"))
            and request.headers.get("sec-fetch-site", "").lower() in {"cross-site", "same-site"}
        ):
            # Another site's page may not read owner state or load owner media, not even
            # as a no-cors <audio> or <img>. Non-browser callers send no such header.
            return JSONResponse(
                {"detail": "Khipu's owner routes answer its own pages only"},
                status_code=403,
                headers={"Cache-Control": "no-store"},
            )
        operation = operation_for(request.method, request.url.path)
        if workspace_context is not None and (
            request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
            or (operation is not None and operation.admission)
            or request.url.path == "/api/owner/monitoring/events"
            or request.url.path.startswith("/api/owner/station/auditum/")
        ):
            try:
                expected_id, expected_generation = workspace_header_values(request.headers)
            except CompatibilityConflict as exc:
                return JSONResponse(
                    {"detail": str(exc)},
                    status_code=409,
                    headers={
                        "Cache-Control": "no-store",
                        **workspace_headers(workspace_context.id, workspace_context.generation),
                    },
                )
            active = workspace_registry.active() if workspace_registry else None
            if (
                expected_id != workspace_context.id
                or expected_generation != workspace_context.generation
                or not active
                or active.get("id") != workspace_context.id
                or active.get("generation") != workspace_context.generation
            ):
                return JSONResponse(
                    {
                        "detail": "This browser belongs to another workspace generation; reload before changing state"
                    },
                    status_code=409,
                    headers={
                        "Cache-Control": "no-store",
                        **workspace_headers(workspace_context.id, workspace_context.generation),
                    },
                )
        response = await call_next(request)
        if (
            owner_urls
            and request.method.upper() != "HEAD"
            and request.url.path.startswith("/api/owner/")
            and "application/json" in response.headers.get("content-type", "")
            and response.status_code < 400
        ):
            if not getattr(request.state, "response_disclosure_done", False):
                response = await finalize_response(response, request, owner_urls)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        if request.url.path.startswith(("/api/", "/demo/")):
            response.headers["Cache-Control"] = "no-store"
        if workspace_context is not None:
            for name, value in workspace_headers(
                workspace_context.id, workspace_context.generation
            ).items():
                response.headers[name] = value
        return response

    @app.get("/api/status")
    def status():
        return {
            "contract": "listeningstackweb/status/v1",
            "public_store": with_store,
            "mode": "local-owner" if owner_urls else "read-only",
            "execution": "owner-services" if owner_urls else "not_connected",
        }

    asset_verification = AssetVerification(effective_static)

    @app.get("/runtime.json")
    def runtime(request: Request):
        return JSONResponse(
            {
                "dashboard": not public_only,
                "owner_controls": bool(owner_urls),
                "intake": intake is not None,
                "ingress": ingress(request),
                "workspace": workspace_context.public() if workspace_context else None,
                "workspace_mode": "workspace" if workspace_context else "legacy",
                "identity": identity,
                "served_artifact": asset_verification.receipt(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/build-status.json")
    def build_status():
        return JSONResponse(asset_verification.check(), headers={"Cache-Control": "no-store"})

    if workspace_registry is not None and not public_only:
        from .workspace import build_router as workspace_router

        app.include_router(workspace_router(workspace_registry, workspace_context))

    # Reject unknown API paths rather than serving the SPA over an owner route.
    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unknown_api(path: str):
        raise HTTPException(404, "route not available")

    static_dir = effective_static
    if static_dir.is_dir():

        @app.get("/")
        def landing():
            # Khipu opens at Now (DESIGN.md §6); a read-only Khipu opens at History.
            return RedirectResponse("/history" if public_only else "/now", status_code=307)

        @app.get("/cached-example")
        def old_cached_example():
            return RedirectResponse("/history", status_code=307)

        @app.get("/history")
        def cached_example():
            return FileResponse(static_dir / "index.html")

        @app.get("/dashboard")
        def legacy_dashboard(request: Request):
            dashboard(request)
            return RedirectResponse("/stack", status_code=307)

        @app.get("/control")
        def legacy_control(request: Request):
            dashboard(request)
            return RedirectResponse("/stack#listening-run", status_code=307)

        @app.get("/now")
        @app.get("/sessions")
        @app.get("/line")
        @app.get("/connections")
        @app.get("/observatory")
        @app.get("/monitor")
        @app.get("/eval")
        @app.get("/train")
        @app.get("/station")
        @app.get("/remote")
        @app.get("/workspaces")
        @app.get("/settings")
        @app.get("/stack")
        def dashboard(request: Request):
            try:
                local = ipaddress.ip_address(
                    request.client.host if request.client else ""
                ).is_loopback
            except ValueError:
                local = False
            ingress = getattr(request.state, "ingress", "loopback")
            if public_only or (not local and ingress != "tailnet"):
                raise HTTPException(404, "route not available")
            return FileResponse(static_dir / "index.html")

        @app.get("/stack/{section}")
        def stack_section(request: Request, section: str):
            # Stack's sections are views of the one page (design plan U5); the app picks the
            # section from the path, and an unknown one shows Quick Setup.
            return dashboard(request)

        @app.get("/benchmark")
        def legacy_benchmark(request: Request):
            dashboard(request)
            query = request.url.query
            return RedirectResponse("/eval" + ("?" + query if query else ""), status_code=307)

        from fastapi.exception_handlers import http_exception_handler
        from starlette.exceptions import HTTPException as StarletteHTTPException

        @app.exception_handler(StarletteHTTPException)
        async def page_not_found(request: Request, exc: StarletteHTTPException):
            # K-17: a browser asking for a page that does not exist gets the app, whose own
            # "Page not found" says so, with the same 404. API paths and files keep JSON.
            path = request.url.path
            if (
                exc.status_code == 404
                and exc.detail == "Not Found"
                and request.method == "GET"
                and "text/html" in request.headers.get("accept", "")
                and not path.startswith(("/api/", "/demo/"))
                and "." not in path.rsplit("/", 1)[-1]
            ):
                return FileResponse(static_dir / "index.html", status_code=404)
            return await http_exception_handler(request, exc)

        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    if tailnet_origins:
        app.add_middleware(TailnetIngressMiddleware, allowed_origins=tailnet_origins)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5188)
    parser.add_argument("--static-dir", type=Path)
    parser.add_argument("--store", type=Path)
    parser.add_argument("--workspace")
    parser.add_argument("--workspace-root", type=Path)
    parser.add_argument("--trial-root", type=Path)
    parser.add_argument(
        "--arrivals-root",
        type=Path,
        help="Operator-level folder for delivered audio (default: arrivals/ beside the workspaces)",
    )
    parser.add_argument("--workspace-generation")
    parser.add_argument(
        "--workspace-migration-plan",
        action="store_true",
        help="Print a read-only Khipu workspace migration plan and exit",
    )
    parser.add_argument("--public-only", action="store_true")
    parser.add_argument(
        "--owner-controls",
        action="store_true",
        help="Enable fixed local-owner operations from KHIPU_OWNER_<NAME> origins",
    )
    parser.add_argument("--intake-root", type=Path)
    parser.add_argument("--human-operator")
    parser.add_argument("--operator-contact")
    parser.add_argument(
        "--tailnet-origin",
        action="append",
        default=[],
        help="Exact private HTTPS origin accepted from a loopback Tailnet Serve proxy",
    )
    args = parser.parse_args()
    if args.workspace_migration_plan:
        from .workspace import workspace_migration_plan

        print(json.dumps(workspace_migration_plan(args.workspace_root), indent=2))
        return
    if args.store and args.workspace:
        parser.error("--store and --workspace are mutually exclusive")
    workspace_registry = None
    workspace_context = None
    if args.workspace:
        from .workspace import WorkspaceRegistry

        workspace_registry = WorkspaceRegistry(args.workspace_root, args.trial_root)
        try:
            workspace_context = workspace_registry.context(args.workspace)
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
        if args.workspace_generation:
            # The supervisor verifies the new process group before publishing it.
            # Middleware and owner dispatch stay closed until that publication.
            workspace_context = replace(workspace_context, generation=args.workspace_generation)
        elif workspace_context.generation == "pending":
            parser.error("workspace is not the verified active generation")
        os.environ["AKOUSMATA_PATH"] = str(workspace_context.paths["akousmata"])
        os.environ["OIDA_DATA_DIR"] = str(workspace_context.paths["oida"])
        os.environ["OIDA_AUDIO_DIR"] = str(workspace_context.paths["oida_audio"])
        os.environ["OIDA_TRIAL_DIR"] = str(workspace_context.trial_root)
        os.environ["GERM_OUTPUT_DIR"] = str(workspace_context.paths["germ"])
        for name, value in (
            ("KHIPU_STATION_ROOT", str(workspace_context.paths["station"])),
            ("KHIPU_WORKSPACE_ID", workspace_context.id),
            ("KHIPU_WORKSPACE_SLUG", workspace_context.slug),
            ("KHIPU_WORKSPACE_GENERATION", workspace_context.generation),
        ):
            os.environ[name] = value
            # A former spelling inherited from the launcher names the same workspace;
            # keep it equal so no reader sees a conflicting pair.
            for legacy in legacy_environment_names(name):
                if legacy in os.environ:
                    os.environ[legacy] = value
    elif args.owner_controls:
        from .workspace import WorkspaceRegistry

        workspace_registry = WorkspaceRegistry(args.workspace_root, args.trial_root)
    if workspace_registry is not None:
        # Delivered audio belongs to the operator, beside the workspaces and outside all of them.
        arrivals_root = (args.arrivals_root or workspace_registry.root / "arrivals").expanduser()
        if not arrivals_root.is_absolute():
            parser.error("--arrivals-root must be an absolute path")
        os.environ["KHIPU_ARRIVALS_ROOT"] = str(arrivals_root.resolve())
    intake = None
    if args.intake_root:
        from .intake import Inbox

        if not args.human_operator or not args.operator_contact:
            parser.error("Intake needs --human-operator and --operator-contact")
        served = (args.static_dir or Path(__file__).parent / "static").resolve()
        if args.intake_root.expanduser().resolve().is_relative_to(served):
            parser.error("Private intake cannot be stored inside the served static tree")
        intake = Inbox(
            args.intake_root.expanduser(),
            operator=args.human_operator,
            contact=args.operator_contact,
        )
    if args.store:
        os.environ["AKOUSMATA_PATH"] = str(args.store.expanduser().resolve())
    os.environ["AKOUSMATA_WATCHER"] = "0"
    import uvicorn

    owners = (
        {
            name: value
            for name in ("oida", "germ", "akousmata", "cosmoaudition")
            if (value := environment_value("KHIPU_OWNER_" + name.upper()))
        }
        if args.owner_controls
        else None
    )
    uvicorn.run(
        create_app(
            args.static_dir,
            with_store=args.store is not None,
            public_only=args.public_only,
            owner_urls=owners,
            intake=intake,
            tailnet_origins=tuple(
                args.tailnet_origin
                or filter(
                    None,
                    (environment_value("KHIPU_TAILNET_ORIGINS", default="") or "").split(","),
                )
            ),
            workspace_registry=workspace_registry,
            workspace_context=workspace_context,
        ),
        host="127.0.0.1",
        port=args.port,
    )


if __name__ == "__main__":
    main()
