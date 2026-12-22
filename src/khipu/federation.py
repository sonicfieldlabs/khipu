"""Read-through federation of owner model catalogs into one Khipu view (T1).

The router answers ``GET /api/owner/models`` with every discovered model, tool
and provider row the owners offer right now, tagged with roles, availability,
qualification and exact deployment identity. It is a read of owner catalogs:
no model is loaded, downloaded or invoked, nothing is cached, and a failed
owner read yields an unavailable source marker — never a stale row that still
claims to be available (plan §5.1: code-supported, catalogued, configured,
installed and used are separate facts).
"""

import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import copy_context
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter

from .generator_selection import reason
from .harnesses import OIDA, harness_statuses
from .model_contracts import MODEL_FEDERATION_CONTRACT
from .owners import checked_origin
from .source_inputs import owner_request
from .specialists import deployment_issue

CATALOG_DEADLINE_SECONDS = 40


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _listening_rows(catalog):
    rows = []
    deployments = Counter(
        selector.get("deployment_id")
        for model in catalog.get("models") or []
        if isinstance(model, dict)
        and isinstance(selector := model.get("audio_model"), dict)
        and isinstance(selector.get("deployment_id"), str)
    )
    for model in catalog.get("models") or []:
        if not isinstance(model, dict) or not model.get("id"):
            continue
        deployment = model.get("audio_model") or None
        problem = None
        try:
            offer = OIDA.describe("listening", model)
            if deployment and deployments[deployment["deployment_id"]] != 1:
                problem = "Ambiguous listening deployment"
            elif deployment:
                problem = OIDA.unavailable(model, offer)
        except ValueError:
            # One malformed deployment must not hide all other listeners.
            offer = None
            deployment = None
            problem = "Invalid listening capability or deployment identity"
        rows.append(
            dict(
                owner="oida",
                roles=["listening"],
                id=str(model.get("id") or "")[:255] or "oida-model",
                label=str(model.get("name") or model.get("id") or "model")[:255],
                kind="model",
                deployment=deployment if isinstance(deployment, dict) else None,
                harness=offer.model_dump() if offer else None,
                locality=offer.locality if offer else "unknown",
                available=bool(model.get("available")) and not problem,
                capability=model.get("capability"),
                loaded=bool(model.get("loaded")) if model.get("loaded") is not None else None,
                qualification=model.get("qualification_level"),
                unavailable_reason=problem or model.get("unavailable_reason"),
                detail=model.get("description"),
                size_gb=model.get("size_gb"),
                catalog_status="ok",
            )
        )
    for task in catalog.get("specialist_tasks") or []:
        if not isinstance(task, dict) or not task.get("id"):
            continue
        rows.append(
            dict(
                owner="oida",
                roles=["analysis"],
                id=str(task["id"])[:255],
                label=str(task.get("name") or task["id"])[:255],
                kind="tool",
                available=bool(task.get("available")),
                unavailable_reason=None if task.get("available") else task.get("detail"),
                detail=task.get("detail"),
                catalog_status="ok",
            )
        )
        for deployment in task.get("deployments") or []:
            if not isinstance(deployment, dict) or not deployment.get("id"):
                continue
            problem = deployment_issue(task["id"], deployment)
            rows.append(
                dict(
                    owner="oida",
                    roles=["analysis"],
                    id="specialist:" + str(task["id"]) + ":" + str(deployment["id"]),
                    label=str(task.get("name") or task["id"]) + " · " + str(deployment["id"]),
                    kind="model",
                    task_id=task["id"],
                    deployment_id=deployment["id"],
                    capability=deployment.get("capability"),
                    catalog_check=deployment.get("catalog_check"),
                    available=not problem,
                    unavailable_reason=problem,
                    detail=deployment.get("detail"),
                    catalog_status="ok",
                )
            )
    engine = catalog.get("engine")
    if isinstance(engine, dict):
        rows.append(
            dict(
                owner="oida",
                roles=["listening"],
                id="oida-engine",
                label="Oída listening engine",
                kind="engine",
                available=engine.get("state") != "error",
                loaded=bool(engine.get("loaded_models")),
                detail=f"engine {engine.get('state')} on {engine.get('device')}",
                catalog_status="ok",
            )
        )
    return rows


def _reasoning_rows(providers, models_by_provider):
    rows = []
    for provider in providers or []:
        if not isinstance(provider, dict) or not provider.get("id"):
            continue
        enabled = bool(provider.get("enabled"))
        available = enabled and bool(provider.get("available"))
        rows.append(
            dict(
                owner="oida",
                roles=["reasoning"],
                id=str(provider["id"])[:255],
                label=str(provider.get("name") or provider["id"])[:255],
                kind="provider",
                provider_id=provider["id"],
                harness=OIDA.describe("reasoning", provider, provider=provider).model_dump(),
                available=available,
                locality=provider.get("locality"),
                unavailable_reason=provider.get("detail") if not available else None,
                detail=provider.get("detail"),
                catalog_status="ok",
            )
        )
        for model in models_by_provider.get(provider["id"]) or []:
            if not isinstance(model, dict) or not model.get("id"):
                continue
            capabilities = model.get("capabilities") or []
            if not isinstance(capabilities, list):
                capabilities = []
            metadata = model.get("metadata") or {}
            if not isinstance(metadata, dict):
                metadata = {}
            supports_text = "text" in capabilities
            model_ready = (
                available
                and supports_text
                and metadata.get("available", metadata.get("discovered")) is True
            )
            rows.append(
                dict(
                    owner="oida",
                    roles=["reasoning"],
                    id=(str(provider["id"]) + ":" + str(model["id"]))[:255],
                    model_id=model["id"],
                    provider_id=provider["id"],
                    harness=OIDA.describe("reasoning", model, provider=provider).model_dump(),
                    label=str(model.get("name") or model["id"])[:255],
                    kind="model",
                    available=model_ready,
                    locality=model.get("locality"),
                    capabilities=capabilities,
                    qualification=model.get("qualification_level")
                    or metadata.get("qualification_level"),
                    installed=metadata.get("installed"),
                    discovered=metadata.get("discovered"),
                    unavailable_reason=None
                    if model_ready
                    else (
                        "Text capability or model readiness has not been verified"
                        if available
                        else provider.get("detail")
                    ),
                    detail=(provider.get("detail") or "")[:1000] or None,
                    catalog_status="ok",
                )
            )
    return rows


def _generation_rows(capabilities, health=None):
    rows = []
    mock_backend = isinstance(health, dict) and health.get("active_provider") == "mock"
    for generator in (capabilities or {}).get("generators") or []:
        if not isinstance(generator, dict) or not generator.get("id"):
            continue
        provider = str(generator.get("provider") or "")
        problem = reason(generator)
        rows.append(
            dict(
                owner="germ",
                roles=["sounding"],
                id=str(generator["id"])[:255],
                label=str(generator.get("name") or generator["id"])[:255],
                # The six CPU synthesis engines are tools, not neural models.
                kind="tool" if provider == "synthesis" else "model",
                capability=generator.get("capability"),
                provider_id=provider,
                model_id=generator.get("model"),
                available=not problem,
                unavailable_reason=problem,
                qualification="mock_only" if mock_backend else None,
                detail=(
                    f"{provider} · operations: {', '.join(generator.get('operations') or [])}"
                    + (
                        " · mock generation only; no neural checkpoint was exercised"
                        if mock_backend
                        else ""
                    )
                )[:1000],
                catalog_status="ok",
            )
        )
    return rows


def _research_rows(options):
    """GERM research instruments: analysis and transformation tools, not models."""
    rows = []
    for tool in (options or {}).get("tools") or []:
        if not isinstance(tool, dict) or not tool.get("id"):
            continue
        rows.append(
            dict(
                owner="germ",
                roles=["analysis"],
                id=str(tool["id"])[:255],
                label=str(tool.get("name") or tool["id"])[:255],
                kind="tool",
                available=bool(tool.get("available")),
                unavailable_reason=tool.get("reason") if not tool.get("available") else None,
                detail=str(tool.get("profile") or "")[:1000] or None,
                catalog_status="ok",
            )
        )
    return rows


def _retrieval_rows(status):
    value = status if isinstance(status, dict) else {}
    available = bool(value.get("available"))
    return [
        dict(
            owner="akousmata",
            roles=["retrieval"],
            id="clap-local",
            label="CLAP acoustic retrieval",
            kind="space",
            deployment=value.get("space"),
            space_id=(value.get("space") or {}).get("id")
            if isinstance(value.get("space"), dict)
            else None,
            available=available,
            unavailable_reason=value.get("reason") if not available else None,
            detail=str(value.get("model") or "")[:1000] or None,
            catalog_status="ok",
        )
    ]


def federated_catalog(origins: dict[str, str]) -> dict:
    """One read of every configured owner catalog. No caching, no side effects.

    A failed owner read is recorded per source; the rows that exist still carry
    ``available`` as the owner reported it at this instant, and the failing
    source's state is unavailable so the UI can refuse to act on stale rows.
    """
    sources: dict[str, str] = {}
    rows: list[dict] = []
    started = time.monotonic()
    deadline = started + CATALOG_DEADLINE_SECONDS
    # One request-scoped fan-out; no permission-sensitive cross-workspace cache.
    requests = [
        ("oida", "/reasoning/workspace/routing/options", 20),
        ("oida", "/listening/options", 30),
        ("oida", "/reasoning/workspace/options", 30),
        ("germ", "/workspace/capabilities", 30),
        ("germ", "/health", 10),
        ("germ", "/models", 10),
        ("germ", "/jobs/status", 10),
        ("germ", "/research/options", 30),
        ("akousmata", "/api/acoustic/status?catalog_only=true", 20),
        ("oida", "/sources/capture", 8),
        ("oida", "/sources/capture/registered", 8),
    ]
    prefetched, metrics = {}, {}

    def fetch_one(owner, path, timeout):
        before = time.monotonic()
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Catalog deadline")
            result = _safe_call(origins, owner, path, timeout=min(timeout, remaining, 18))
        except Exception as exc:
            result = exc
        return result, {
            "latency_ms": round((time.monotonic() - before) * 1000),
            "status": "unavailable" if isinstance(result, Exception) else "ok",
        }

    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="khipu-catalog")
    try:
        futures = {
            (owner, path): pool.submit(copy_context().run, fetch_one, owner, path, timeout)
            for owner, path, timeout in requests
            if origins.get(owner)
        }
        wait(futures.values(), timeout=max(0, min(24, deadline - time.monotonic())))
        for key, future in futures.items():
            if future.done():
                prefetched[key], metrics[key[0] + key[1]] = future.result()
            else:
                future.cancel()
                prefetched[key] = TimeoutError("Catalog budget exhausted")
                metrics[key[0] + key[1]] = {"status": "unavailable", "deadline": True}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    def read(origins, owner, path, **kwargs):
        key = (owner, path)
        value = prefetched[key] if key in prefetched else _safe_call(origins, owner, path, **kwargs)
        if isinstance(value, Exception):
            raise value
        return value

    if origins.get("oida"):
        try:
            routing = read(origins, "oida", "/reasoning/workspace/routing/options", timeout=20)
            for provider in routing.get("providers", []):
                rows.append(
                    dict(
                        owner="oida",
                        roles=["decision"],
                        id="routing:" + provider["id"],
                        provider_id=provider["id"],
                        harness=OIDA.describe("decision", provider, provider=provider).model_dump(),
                        label=provider["name"],
                        kind="provider",
                        available=bool(provider.get("enabled") and provider.get("available")),
                        qualification=provider.get("qualification"),
                        locality=provider.get("locality"),
                        detail=provider.get("detail"),
                        catalog_status="ok",
                    )
                )
            sources["oida_routing"] = "ok"
        except Exception as exc:
            sources["oida_routing"] = f"unavailable: {type(exc).__name__}"
        try:
            listening = read(origins, "oida", "/listening/options")
            rows.extend(_listening_rows(listening))
            sources["oida"] = "ok"
            try:
                providers = read(origins, "oida", "/reasoning/workspace/options", timeout=30)
            except Exception as exc:
                sources["oida"] = f"reasoning providers unavailable: {type(exc).__name__}"
                providers, models_by_provider = [], {}
            else:
                models_by_provider = {}
                identifiers = list(
                    dict.fromkeys(
                        p["id"]
                        for p in providers.get("providers", [])
                        if isinstance(p, dict)
                        and p.get("id")
                        and p.get("enabled")
                        and p.get("available")
                    )
                )[:32]

                def model_list(identifier):
                    try:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("Catalog deadline")
                        models = _safe_call(
                            origins,
                            "oida",
                            "/reasoning/workspace/models?" + urlencode({"provider_id": identifier}),
                            timeout=min(15, remaining),
                            response_limit=512 * 1024,
                        )
                        return identifier, models.get("models") or [], "ok"
                    except Exception as exc:
                        # One provider's model list failing must not hide the rest.
                        return identifier, [], "unavailable: " + type(exc).__name__

                pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="khipu-models")
                try:
                    futures = {
                        pool.submit(copy_context().run, model_list, identifier): identifier
                        for identifier in identifiers
                    }
                    wait(futures, timeout=max(0, deadline - time.monotonic()))
                    for future, identifier in futures.items():
                        if future.done():
                            identifier, models, status = future.result()
                        else:
                            future.cancel()
                            models, status = [], "unavailable: catalog deadline"
                        models_by_provider[identifier] = models
                        sources["oida_models:" + identifier] = status
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
                sources["oida"] = "ok"
            rows.extend(
                _reasoning_rows(providers.get("providers") if providers else [], models_by_provider)
            )
            for row in rows:
                provider_id = row.get("provider_id")
                state = sources.get("oida_models:" + str(provider_id), "ok")
                if row.get("roles") == ["reasoning"] and state != "ok":
                    row.update(
                        available=False,
                        catalog_status="unavailable",
                        unavailable_reason="Provider model catalog could not be read",
                    )
        except Exception as exc:
            sources["oida"] = f"unavailable: {type(exc).__name__}"
            rows.append(
                dict(
                    owner="oida",
                    roles=["listening"],
                    id="oida-unavailable",
                    label="Oída catalog unavailable",
                    kind="engine",
                    available=False,
                    unavailable_reason=f"The listening catalog could not be read ({type(exc).__name__})",
                    catalog_status="unavailable",
                )
            )
    if origins.get("germ"):
        try:
            capabilities = read(origins, "germ", "/workspace/capabilities", timeout=30)
            try:
                health = read(origins, "germ", "/health", timeout=10)
            except Exception:
                health = None
            if isinstance(capabilities, dict):
                providers = prefetched.get(("germ", "/models"))
                ready = providers.get("providers") if isinstance(providers, dict) else None
                queue = prefetched.get(("germ", "/jobs/status"))
                generators = []
                for item in capabilities.get("generators") or []:
                    if not isinstance(item, dict):
                        continue
                    problem = reason(item, ready if item.get("provider") else None)
                    if item.get("capability") and ready is None:
                        problem = problem or "Provider readiness unavailable"
                    generators.append(
                        {**item, "available": False, "detail": problem} if problem else item
                    )
                capabilities = {**capabilities, "generators": generators}
                if isinstance(queue, dict):
                    capabilities["queue"] = {
                        key: queue.get(key) for key in ("outstanding", "capacity")
                    }
                prefetched[("germ", "/workspace/capabilities")] = capabilities
            rows.extend(_generation_rows(capabilities, health))
            sources["germ"] = "ok"
        except Exception as exc:
            sources["germ"] = f"unavailable: {type(exc).__name__}"
        try:
            research = read(
                origins, "germ", "/research/options", timeout=30, response_limit=1024 * 1024
            )
            rows.extend(_research_rows(research))
        except Exception as exc:
            # Research instruments are optional; their absence is a real state.
            sources.setdefault("germ", "ok")
            sources["germ_research"] = f"unavailable: {type(exc).__name__}"
    if origins.get("akousmata"):
        try:
            status = read(
                origins, "akousmata", "/api/acoustic/status?catalog_only=true", timeout=20
            )
            rows.extend(_retrieval_rows(status))
            sources["akousmata"] = "ok"
        except Exception as exc:
            sources["akousmata"] = f"unavailable: {type(exc).__name__}"
    catalogs = {
        name: prefetched.get(key)
        for name, key in {
            "listening": ("oida", "/listening/options"),
            "reasoning": ("oida", "/reasoning/workspace/options"),
            "routing": ("oida", "/reasoning/workspace/routing/options"),
            "generation": ("germ", "/workspace/capabilities"),
            "research": ("germ", "/research/options"),
        }.items()
        if isinstance(prefetched.get(key), dict)
    }
    if "listening" in catalogs:
        capture = prefetched.get(("oida", "/sources/capture"))
        registered = prefetched.get(("oida", "/sources/capture/registered"))
        catalogs["listening"] = {
            **catalogs["listening"],
            "radio_sources": (capture.get("sources", []) if isinstance(capture, dict) else [])
            + (registered.get("sources", []) if isinstance(registered, dict) else []),
            "capture_error": None if isinstance(capture, dict) else "Capture catalog unavailable",
        }
    return {
        "catalogs": catalogs,
        "harnesses": harness_statuses(
            oida_configured=bool(origins.get("oida")),
            oida_answered="listening" in catalogs,
        ),
        "contract": MODEL_FEDERATION_CONTRACT,
        "observed_at": _now(),
        "sources": sources,
        "rows": rows,
        "read_metrics": {
            "total_ms": round((time.monotonic() - started) * 1000),
            "sources": metrics,
        },
    }


def _safe_call(origins, owner, path, *, timeout=45, response_limit=2 * 1024 * 1024):
    return owner_request(origins[owner], path, timeout=timeout, response_limit=response_limit)


def build_router(origins, harness_runtime=None):
    origins = {
        k: checked_origin(v) for k, v in origins.items() if k in {"oida", "germ", "akousmata"}
    }
    router = APIRouter(prefix="/api/owner")

    @router.get("/models")
    def models():
        result = federated_catalog(origins)
        if harness_runtime:
            for entry in result["harnesses"]:
                if entry["harness_id"] in harness_runtime.workers:
                    entry["enabled"] = True
        return result

    return router
