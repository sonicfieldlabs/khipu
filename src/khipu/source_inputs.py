"""Fixed acquisition routes for Sources. No route invokes inference."""

import asyncio
import http.client
import json
import logging
import queue
import re
import select
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import ProxyHandler, build_opener
from urllib.request import Request as URLRequest

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from .owners import NoRedirect, checked_origin
from .public_fetch import PublicFetcher

_DEFAULT_BUILD_OPENER = build_opener
_POOL_LOCK = threading.Lock()
_POOLS: dict[tuple[str, int], queue.LifoQueue] = {}
_POOL_MAX_PER_ORIGIN = 8


def _pool_for(host: str, port: int) -> queue.LifoQueue:
    key = (host, port)
    with _POOL_LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            pool = queue.LifoQueue(maxsize=_POOL_MAX_PER_ORIGIN)
            _POOLS[key] = pool
        return pool


def _idle_connection(pool):
    # An idle HTTP/1.1 connection must have no unread bytes. Readability
    # between requests usually means the owner closed its keep-alive socket.
    for _ in range(_POOL_MAX_PER_ORIGIN):
        try:
            conn = pool.get_nowait()
        except queue.Empty:
            break
        try:
            if conn.sock is not None and not select.select([conn.sock], [], [], 0)[0]:
                return conn
        except (OSError, ValueError):
            pass
        conn.close()
    return None


def _pooled_http_request(
    origin: str,
    path: str,
    method: str,
    headers: dict[str, str],
    data: bytes | None,
    timeout: float,
    limit: int,
) -> tuple[int, bytes]:
    parsed = urlsplit(origin)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    pool = _pool_for(host, port)
    idempotent = method.upper() in {"GET", "HEAD"}
    attempts = 2 if idempotent else 1
    for attempt in range(attempts):
        # A close can race the readiness check. A safe read gets one
        # fresh connection, never a second socket from the same stale pool.
        conn = _idle_connection(pool) if attempt == 0 else None
        reused = conn is not None
        if not reused:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            conn.timeout = timeout
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
            req_headers = {"Connection": "keep-alive", **headers}
            conn.request(method, path, body=data, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read(limit + 1)
            status = resp.status
            keep_alive = (
                len(raw) <= limit
                and conn.sock is not None
                and resp.version == 11
                and (resp.getheader("connection") or "").lower() != "close"
            )
            if keep_alive:
                try:
                    pool.put_nowait(conn)
                    conn = None
                except queue.Full:
                    pass
            return status, raw
        except (http.client.HTTPException, OSError):
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
                conn = None
            if reused and attempt + 1 < attempts:
                continue
            raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
    raise OSError("Loopback connection pool exhausted")


def _conditions(source):
    from .source_registry import allowed

    if source.rights is None:
        return "Terms not read: local analysis only; nothing is kept or published."
    ok, reason = allowed(source, "analysis")
    if not ok:
        return reason
    return source.rights.conditions or f"Terms read on {source.rights.checked_at} allow analysis."


def _load_radios():
    """Khipu's stations, as they were shaped before the shared registry, from the registry.

    Every station of Khipu's catalogue with a fixed stream is listed, each with what its terms allow (`terms`) and
    whether Khipu may analyse it (`analysis`). A source whose terms were read and do not allow
    analysis is listed and refused (`refusal`).
    """
    from .source_registry import allowed, khipu_catalogue, terms_summary

    stations = []
    for source in khipu_catalogue():
        if source.stream != "direct" or not source.url:
            continue
        stations.append(
            {
                "id": source.id,
                "name": source.name,
                "location": f"{source.place.city}, {source.place.country}",
                "country": source.place.country,
                "region": source.place.region,
                "url": source.url,
                "website": source.website,
                "codec": None,
                "checked_at": source.rights.checked_at if source.rights else None,
                "check_status": "unchecked",
                "content_type": None,
                "final_url": None,
                "rights_ref": source.policy_url or source.website,
                "source_conditions": _conditions(source),
                "notes": source.notes or "",
                "provider": source.provider,
                "kind": source.kind,
                "terms": terms_summary(source),
                "analysis": allowed(source, "analysis")[0],
            }
        )
    return stations


RADIOS = _load_radios()
ANALYSABLE = [station for station in RADIOS if station["analysis"]]


def _registered(ref, url=None):
    from .source_registry import find, load

    source = find(ref) if ref else None
    if source is None and url:
        wanted = normalized_public_url(url)
        source = next(
            (s for s in load().sources if s.url and normalized_public_url(s.url) == wanted),
            None,
        )
    return source


def refusal(ref, url=None):
    """Why Khipu may not analyse this radio, or None. Matched by id, a former id, or stream URL."""
    from .source_registry import allowed

    source = _registered(ref, url)
    if source is None:
        return None
    ok, reason = allowed(source, "analysis")
    return None if ok else reason


def lease_refusal(ref, capture_source):
    """Why no window of this radio may be held for a while (a window lease), or None."""
    from .source_registry import allowed

    source = _registered(
        ref, (capture_source or {}).get("url") or (capture_source or {}).get("input")
    )
    if source is None:
        return "This station is not in the source registry, so no window of it is held."
    ok, reason = allowed(source, "temporary_recording")
    if not ok:
        return reason
    if not isinstance((capture_source or {}).get("lease"), dict):
        return (
            "Oída's capture source for this station declares no lease; generate the workspace "
            "capture manifest with leases on an Oída that holds them."
        )
    return None


def normalized_public_url(value):
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        port = parsed.port
        authority = host + (
            f":{port}" if port and port != (443 if parsed.scheme == "https" else 80) else ""
        )
        return urlunsplit((parsed.scheme.lower(), authority, parsed.path or "/", parsed.query, ""))
    except (TypeError, ValueError):
        return None


COSMO_SOURCES = {
    "climate_trace_colombia",
    "noaa_coops_water_level",
    "usgs_water_streamflow",
    "noaa_psl_nino34",
    "noaa_swpc_solar_wind_speed",
    "noaa_swpc_magnetic_field",
    "noaa_swpc_planetary_k_index",
    "nasa_jpl_close_approaches",
    "nasa_jpl_fireballs",
}
UPLOAD_LIMIT = 64 * 1024 * 1024


def _owner_request(
    origin,
    path,
    *,
    data=None,
    content_type="application/json",
    binary=False,
    timeout=60,
    response_limit=None,
    method=None,
):
    from . import owner_timing
    from .owner_binding import admission_headers, owner_name

    started = time.perf_counter()
    binding_headers = admission_headers(origin, path)
    identity_ms = (time.perf_counter() - started) * 1000 if binding_headers else 0.0
    try:
        return _send_owner_request(
            origin,
            path,
            binding_headers,
            data=data,
            content_type=content_type,
            binary=binary,
            timeout=timeout,
            response_limit=response_limit,
            method=method,
        )
    finally:
        owner_timing.observe(owner_name(origin), path, started, identity_ms)


def _send_owner_request(
    origin,
    path,
    binding_headers,
    *,
    data,
    content_type,
    binary,
    timeout,
    response_limit,
    method,
):
    actual_method = method or ("POST" if data is not None else "GET")
    headers = {"Content-Type": content_type, **binding_headers}
    limit = response_limit or (16 * 1024 * 1024 if binary else 2 * 1024 * 1024)
    if build_opener is _DEFAULT_BUILD_OPENER and origin.startswith("http://"):
        try:
            status, raw = _pooled_http_request(
                origin, path, actual_method, headers, data, timeout, limit
            )
        except (http.client.HTTPException, OSError, ValueError) as exc:
            logging.getLogger(__name__).warning(
                "Owner call failed: %s %s %s (%s)", actual_method, origin, path, type(exc).__name__
            )
            raise HTTPException(
                503, "Source service unavailable or returned an invalid response"
            ) from exc
        if 300 <= status < 400:
            raise HTTPException(502, "Source service redirected unexpectedly")
        if status >= 400:
            code = status if status in {400, 403, 404, 405, 409, 413, 422, 423, 429} else 502
            detail = "Source service refused the request"
            try:
                value = json.loads(raw[:4096]).get("detail")
                if isinstance(value, dict):
                    value = value.get("detail")
                if isinstance(value, str):
                    detail = value[:512]
            except (ValueError, AttributeError):
                pass
            raise HTTPException(code, detail)
        if len(raw) > limit:
            raise HTTPException(
                502,
                "Owner response exceeded its size limit; the operation may have completed. Check Memory before retrying.",
            )
        if binary:
            return raw
        try:
            return json.loads(raw)
        except ValueError as exc:
            logging.getLogger(__name__).warning(
                "Owner call failed: %s %s %s (%s)", actual_method, origin, path, type(exc).__name__
            )
            raise HTTPException(
                503, "Source service unavailable or returned an invalid response"
            ) from exc
    req = URLRequest(
        origin + path,
        data=data,
        headers=headers,
        method=actual_method,
    )
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=timeout) as response:
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise HTTPException(
                    502,
                    "Owner response exceeded its size limit; the operation may have completed. Check Memory before retrying.",
                )
            return raw if binary else json.loads(raw)
    except HTTPError as exc:
        status = exc.code if exc.code in {400, 403, 404, 405, 409, 413, 422, 423, 429} else 502
        detail = "Source service refused the request"
        try:
            value = json.loads(exc.read(4096)).get("detail")
            if isinstance(value, dict):
                # An owner that answers a receipt beside its reason: the reason is the sentence.
                value = value.get("detail")
            if isinstance(value, str):
                detail = value[:512]
        except (ValueError, AttributeError):
            pass
        raise HTTPException(status, detail) from exc
    except (URLError, OSError, ValueError) as exc:
        # Say where in the log; the answer stays generic.
        logging.getLogger(__name__).warning(
            "Owner call failed: %s %s %s (%s)", req.get_method(), origin, path, type(exc).__name__
        )
        raise HTTPException(
            503, "Source service unavailable or returned an invalid response"
        ) from exc


def owner_request(origin, path, **kwargs):
    from .transport import tracked_request

    return tracked_request(_owner_request, origin, path, **kwargs)


def build_router(origins):
    origins = {k: checked_origin(v) for k, v in origins.items()}
    router = APIRouter(prefix="/api/owner/sources")
    radio_slots = threading.BoundedSemaphore(8)

    def configured(owner):
        if owner not in origins:
            raise HTTPException(503, f"{owner} source service is not configured")
        return origins[owner]

    def same_origin(request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Sources require the same origin")

    async def body(request, limit):
        same_origin(request)
        data = bytearray()
        try:
            async with asyncio.timeout(120):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > limit:
                        raise HTTPException(
                            413,
                            "Upload exceeds the 64 MiB limit"
                            if limit > 4096
                            else "Source request is too large",
                        )
                    data.extend(chunk)
        except TimeoutError as exc:
            raise HTTPException(408, "Source upload timed out") from exc
        return bytes(data)

    @router.get("/directory/curated")
    def curated_directory():
        from importlib.resources import files

        return json.loads(files("khipu").joinpath("curated_directory.json").read_text())

    @router.get("/directory")
    async def directory_search(
        provider: str = "radio", name: str = "", country: str = "", tag: str = ""
    ):
        from .signal_directory import directory

        try:
            return await asyncio.to_thread(directory.search, provider, name, country, tag)
        except (ValueError, OSError) as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.get("/folders")
    def folder_roots():
        from .folders import roots

        return {"roots": [str(p) for p in roots()]}

    @router.post("/folders/refresh")
    async def folder_refresh(request: Request):
        from .folders import refresh

        raw = await body(request, 4096)
        try:
            value = json.loads(raw)
            return await asyncio.to_thread(refresh, value["directory"])
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/registered")
    async def registered():
        return await asyncio.to_thread(
            owner_request, configured("oida"), "/sources/capture/registered"
        )

    @router.get("/local-observations")
    async def local_observations():
        return await asyncio.to_thread(
            owner_request, configured("cosmoaudition"), "/api/local-observations"
        )

    @router.post("/registered")
    async def register(request: Request):
        data = await body(request, 4096)
        return await asyncio.to_thread(
            owner_request, configured("oida"), "/sources/capture/register", data=data
        )

    @router.get("/radio/{station_id}")
    async def radio(station_id: str, request: Request):
        same_origin(request)
        station = next((s for s in RADIOS if s["id"] == station_id), None)
        if station is None:
            raise HTTPException(404, "Unknown radio station")
        if not radio_slots.acquire(blocking=False):
            raise HTTPException(429, "Too many open radio previews")
        cancel = threading.Event()
        ready = False
        try:
            task = asyncio.create_task(
                asyncio.to_thread(
                    PublicFetcher().get,
                    station["url"],
                    limit=8 * 1024 * 1024,
                    stream_seconds=12,
                    cancel=cancel,
                )
            )
            while not task.done():
                await asyncio.wait({task}, timeout=0.1)
                if await request.is_disconnected():
                    cancel.set()
            retrieved = await task
            content_type = retrieved.content_type
            if content_type not in {
                "audio/mpeg",
                "audio/aac",
                "audio/aacp",
                "audio/x-aac",
                "audio/mp3",
                "audio/ogg",
                "application/ogg",
            }:
                raise ValueError("The station returned an unsupported stream")
            if not retrieved.data or retrieved.data.startswith((b"#EXTM3U", b"[playlist]", b"<")):
                raise ValueError("The station returned a playlist or empty stream")
            ready = True
        except (HTTPError, URLError, OSError, ValueError, InterruptedError) as exc:
            raise HTTPException(503, "Radio station unavailable; choose another station") from exc
        finally:
            if not ready:
                cancel.set()
                radio_slots.release()

        async def stream():
            try:
                for offset in range(0, len(retrieved.data), 32768):
                    if await request.is_disconnected():
                        break
                    yield retrieved.data[offset : offset + 32768]
            finally:
                cancel.set()
                radio_slots.release()

        return StreamingResponse(
            stream(), media_type=content_type, headers={"Cache-Control": "no-store"}
        )

    @router.get("/catalog")
    async def catalog():
        signals = []
        error = None
        if "cosmoaudition" in origins:
            try:
                value = await asyncio.to_thread(
                    owner_request, origins["cosmoaudition"], "/api/signals"
                )
                signals = [s for s in value["signals"] if s["sourceId"] in COSMO_SOURCES]
            except (HTTPException, KeyError, TypeError):
                error = "Cosmoaudition catalog is unavailable. Retry to load signals."
        else:
            error = "Cosmoaudition is not connected."
        configured_sources, registered_sources = [], []
        if "oida" in origins:
            try:
                configured_sources = (
                    await asyncio.to_thread(owner_request, origins["oida"], "/sources/capture")
                ).get("sources", [])
                registered_sources = (
                    await asyncio.to_thread(
                        owner_request, origins["oida"], "/sources/capture/registered"
                    )
                ).get("sources", [])
            except (HTTPException, KeyError, TypeError):
                pass

        def source_for(station):
            source = next(
                (row for row in configured_sources if row.get("id") == station["id"]), None
            )
            if source is None:
                wanted = normalized_public_url(station["url"])
                source = next(
                    (
                        row
                        for row in registered_sources
                        if normalized_public_url(row.get("url") or row.get("input")) == wanted
                    ),
                    None,
                )
            if source is None:
                return None
            return {
                key: source.get(key)
                for key in (
                    "id",
                    "revision",
                    "registration_revision",
                    "consent",
                    "consent_ref",
                    "rights_ref",
                    "source_ref",
                    "retention",
                    "max_seconds",
                )
                if source.get(key) is not None
            }

        enriched_radios = [
            dict(
                station,
                playback_url="/api/owner/sources/radio/" + station["id"],
                oida_source=source_for(station),
                source_type="temporary_stream",
                traffic_type="audio",
                territory=station.get("region") or station.get("country") or "remote_broadcast",
                capture_bounds={"max_window_s": 30.0},
                reacquisition_notice="A public URL is not a capture receipt. Reacquiring the same station later is not same-byte re-listening.",
            )
            for station in RADIOS
        ]
        enriched_signals = [
            dict(
                s,
                source_type="nonacoustic_series",
                traffic_type="context",
                territory="space_environment",
                reacquisition_notice="Nonacoustic observation account; not an acoustic measurement. Supplying data to model provides context, not audio bytes.",
            )
            for s in signals
        ]
        return {
            "radios": enriched_radios,
            "signals": enriched_signals,
            "cosmo_error": error,
            "mac_inputs": "oida" in origins,
            "uploads": "oida" in origins,
        }

    @router.post("/resolve-metadata")
    async def resolve_metadata(request: Request):
        raw = await body(request, 4096)
        try:
            data = json.loads(raw)
            kind = data.get("kind", "file")
            ref = data.get("ref", "")
        except Exception as exc:
            raise HTTPException(422, "Invalid metadata payload") from exc

        if kind == "radio":
            st = next((s for s in RADIOS if s["id"] == ref), None)
            return {
                "identity": ref,
                "label": st["name"] if st else ref,
                "territory": st.get("region", "remote_broadcast") if st else "remote_broadcast",
                "source_type": "temporary_stream",
                "traffic_type": "audio",
                "availability": "available" if st else "unknown",
                "capture_bound_s": 30.0,
                "effective_retention": "temp_buffer",
                "lifecycle_phase": "stream_opened",
                "reacquisition_notice": "A public URL is not a capture receipt. Reacquiring the same station later is not same-byte re-listening.",
            }
        elif kind == "microphone":
            return {
                "identity": ref,
                "label": "Mac audio device",
                "territory": "local_host",
                "source_type": "live_input",
                "traffic_type": "audio",
                "availability": "available",
                "capture_bound_s": 20.0,
                "effective_retention": "temp_buffer",
                "lifecycle_phase": "stream_opened",
                "reacquisition_notice": "Live hardware input via Mac audio ring buffer (20s max).",
            }
        elif kind == "cosmic":
            return {
                "identity": ref,
                "label": ref,
                "territory": "space_environment",
                "source_type": "nonacoustic_series",
                "traffic_type": "context",
                "availability": "available",
                "capture_bound_s": None,
                "effective_retention": "do_not_preserve",
                "lifecycle_phase": "window_captured",
                "reacquisition_notice": "Nonacoustic observation account; not an acoustic measurement. Supplying data to model provides context, not audio bytes.",
            }
        elif kind == "library":
            return {
                "identity": ref,
                "label": ref,
                "territory": "digital_corpus",
                "source_type": "library_asset",
                "traffic_type": "audio",
                "availability": "available",
                "capture_bound_s": None,
                "effective_retention": "preserve",
                "lifecycle_phase": "bytes_retained",
                "reacquisition_notice": "Persistent library asset with immutable sound identity.",
            }
        else:
            return {
                "identity": ref,
                "label": ref,
                "territory": "local_filesystem",
                "source_type": "digital_fixture",
                "traffic_type": "audio",
                "availability": "available",
                "capture_bound_s": None,
                "effective_retention": "temp_buffer",
                "lifecycle_phase": "window_captured",
                "reacquisition_notice": "Digital fixture / local audio file.",
            }

    @router.post("/upload")
    async def upload(request: Request):
        same_origin(request)
        origin = configured("oida")
        content_type = request.headers.get("content-type", "")
        if not content_type.startswith("multipart/form-data;") or len(content_type) > 256:
            raise HTTPException(415, "Choose an audio file to upload")
        data = await body(request, UPLOAD_LIMIT + 65536)
        return await asyncio.to_thread(
            owner_request, origin, "/upload", data=data, content_type=content_type
        )

    @router.get("/cosmo")
    async def cosmo(mode: str = "live", sources: str = ""):
        selected = sources.split(",")
        if mode not in {"live", "fixture"} or not selected or set(selected) - COSMO_SOURCES:
            raise HTTPException(422, "Select a supported space signal and live or fixture mode")
        path = "/api/snapshot?" + urlencode(
            {"mode": mode, "sources": ",".join(sorted(set(selected)))}
        )
        return await asyncio.to_thread(owner_request, configured("cosmoaudition"), path)

    @router.get("/devices")
    async def devices():
        return await asyncio.to_thread(owner_request, configured("oida"), "/inputs/devices")

    @router.post("/mic/start")
    async def start(request: Request):
        data = await body(request, 4096)
        return await asyncio.to_thread(
            owner_request, configured("oida"), "/inputs/start", data=data
        )

    @router.get("/system-output")
    async def system_output():
        return await asyncio.to_thread(owner_request, configured("oida"), "/inputs/system-output")

    @router.post("/system-output/start")
    async def start_system_output(request: Request):
        same_origin(request)
        return await asyncio.to_thread(
            owner_request, configured("oida"), "/inputs/system-output/start", data=b"{}"
        )

    @router.post("/mic/{identity}/{action}")
    async def control(identity: str, action: str, request: Request):
        same_origin(request)
        if not re.fullmatch(r"[a-f0-9]{32}", identity) or action not in {
            "status",
            "stop",
        }:
            raise HTTPException(404, "Unknown input operation")
        return await asyncio.to_thread(
            owner_request,
            configured("oida"),
            f"/inputs/{identity}/{action}",
            data=b"{}",
        )

    @router.get("/mic/{identity}/chunks/{sequence}")
    async def chunk(identity: str, sequence: int):
        if not re.fullmatch(r"[a-f0-9]{32}", identity):
            raise HTTPException(404, "Unknown input session")
        raw = await asyncio.to_thread(
            owner_request,
            configured("oida"),
            f"/inputs/{identity}/chunks/{sequence}",
            binary=True,
        )
        return Response(raw, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    return router
