"""Modulation endpoints: destination catalog, preview, live state and presets.

Every route is read-only with respect to owners. The catalog reuses the same owner
catalog reads the preflight performs; `/preview` is a pure calculation with no owner
call except an optional cached Cosmoaudition read; `/state` reports engine snapshots;
presets live in Khipu's own database on this Mac.
"""

import asyncio
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import modulation as mod
from .library_pages import library_inventory
from .operations import now
from .source_inputs import ANALYSABLE
from .specialists import registry


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    modulation: mod.Modulation
    plan_limits: dict = Field(default_factory=dict)
    horizon_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    resolution: int = Field(default=120, ge=2, le=512)
    base_options: dict | None = None


class ModulationPreset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    name: str = Field(min_length=1, max_length=80)
    modulation: mod.Modulation


def build_router(origins, get_control, get_programs):
    router = APIRouter(prefix="/api/owner/modulation")

    async def body(request: Request, limit=64 * 1024):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Modulation controls require the same origin")
        raw = bytearray()
        async with asyncio.timeout(20):
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > limit:
                    raise HTTPException(413, "Modulation payload is too large")
        return bytes(raw)

    @router.get("/catalog")
    def catalog():
        unavailable: list[str] = []
        seen = threading.Lock()

        def read(owner, path):
            # An owner that cannot answer is named, so an empty option list is not
            # mistaken for "this owner offers nothing".
            def missing():
                with seen:
                    unavailable.append(owner)
                return {}

            if owner not in origins:
                return missing()
            try:
                if owner == "germ" and path == "/workspace/library":
                    return library_inventory(
                        lambda url: get_control().call(owner, url, response_limit=8 * 1024 * 1024),
                        owner=origins.get("germ"),
                    )
                return get_control().call(owner, path)
            except Exception:
                return missing()

        # Four independent owner reads; doing them one after another made the
        # section wait for the slowest three.
        with ThreadPoolExecutor(max_workers=4) as pool:
            controls, capabilities, cosmo, library = pool.map(
                lambda item: read(*item),
                [
                    ("oida", "/listening/options"),
                    ("germ", "/workspace/capabilities"),
                    ("cosmoaudition", "/api/signals"),
                    ("germ", "/workspace/library"),
                ],
            )
        lists = {
            "acoustics.mode": ["centaur", "human_reference", "beyond"],
            "listening.route_preset": [
                r["id"]
                for r in controls.get("route_presets", [])
                if isinstance(r, dict) and r.get("enabled_by_default")
            ],
            "listening.listening_mode": list((controls.get("controls") or {}).get("modes") or []),
            "listening.model_id": [
                m["id"]
                for m in controls.get("models", [])
                if isinstance(m, dict) and m.get("available")
            ],
        }
        choices = {
            "radios": [{"id": station["id"], "name": station["name"]} for station in ANALYSABLE],
            # Providers, as listening sources and source.ref route options (COSMO_SOURCES).
            "cosmic_signals": [
                {
                    "id": signal.get("sourceId"),
                    "label": signal.get("label") or signal.get("id"),
                    "unit": signal.get("unit") or "",
                }
                for signal in (cosmo.get("signals") or [])
                if isinstance(signal, dict) and signal.get("sourceId")
            ],
            # Each signal by its own id, for a modulation source. Several signals share a
            # provider, and choosing one by the provider id always read the provider's first.
            "cosmic_readings": [
                {
                    "id": signal.get("id"),
                    "label": signal.get("label") or signal.get("id"),
                    "unit": signal.get("unit") or "",
                    "source": signal.get("sourceId"),
                }
                for signal in (cosmo.get("signals") or [])
                if isinstance(signal, dict) and signal.get("id") and signal.get("sourceId")
            ],
            "library": [
                {"key": item.get("key"), "title": item.get("title") or item.get("key")}
                for item in library.get("items", [])
                if isinstance(item, dict) and item.get("key")
            ],
            "specialists": [
                {
                    "id": task.get("id"),
                    "name": task.get("name"),
                    "available": bool(task.get("available")),
                }
                for task in registry(controls)[0].values()
                if isinstance(task, dict) and task.get("id")
            ],
            "generators": [
                {
                    "id": generator.get("id"),
                    "available": bool(generator.get("available")),
                    "min_duration": generator.get("min_duration"),
                    "max_duration": generator.get("max_duration"),
                }
                for generator in (capabilities.get("generators") or [])
                if isinstance(generator, dict) and generator.get("id")
            ],
        }
        value = mod.catalog(lists)
        value["choices"] = choices
        value["unavailable"] = sorted(set(unavailable))
        return value

    @router.post("/preview")
    async def preview(request: Request):
        try:
            value = Preview.model_validate_json(await body(request))
        except ValidationError as exc:
            raise HTTPException(422, str(exc.errors()[0]["msg"])) from exc
        return await asyncio.to_thread(run_preview, value)

    def run_preview(value: Preview):
        engine = mod.Engine(
            value.modulation,
            cosmic_reader=get_programs().cosmic,
            steps_per_cycle=1,
        )
        # T8: capability limits first — the preview carries the selected
        # generator's admitted range so a modulated duration is validated the
        # same way a live run validates it.
        plan_limits = dict(value.plan_limits)
        generation_model = (value.base_options or {}).get("generation_model")
        if value.base_options and (value.base_options or {}).get("generation", "off") != "off":
            try:
                capabilities = get_programs().control.call("germ", "/workspace/capabilities")
                entry = next(
                    (g for g in capabilities.get("generators", []) if g["id"] == generation_model),
                    None,
                )
                if entry is not None:
                    plan_limits["generator_range"] = dict(
                        min_duration=entry.get("min_duration", 0.1),
                        max_duration=entry.get("max_duration", 380.0),
                    )
            except Exception:
                pass  # the range is a refinement; the run's preflight still gates
        resolution = value.resolution
        # A step-clocked source needs to know how long a step lasts. The listening
        # window is the dominant term and the only one Khipu can read here, so
        # it estimates from that and says which basis it used; without base options
        # the curve advances one step per sample and says so.
        window = ((value.base_options or {}).get("source") or {}).get("seconds")
        seconds_per_step = float(window) if isinstance(window, int | float) and window else None
        basis = (
            f"one step every {seconds_per_step:g}s, estimated from the listening window"
            if seconds_per_step
            else "one step per sample"
        )
        curves = {}
        first_samples = None
        first_changes = None
        for index in range(resolution):
            position = value.horizon_seconds * index / (resolution - 1)
            step = position / seconds_per_step if seconds_per_step else index
            samples = engine.sample(
                position,
                cycle=0,
                step=step,
                inputs=mod.feedback(budget={"elapsed_seconds": position}),
            )
            if index == 0:
                first_samples = samples
                first_changes = list(engine.last_parameter_changes)
            for sample in samples:
                points = curves.setdefault(sample["source_id"], [])
                points.append(
                    {"t": round(position, 3), "steps": round(step, 3), "value": sample["value"]}
                )
        result = {
            "contract": "listeningstackweb/modulation-preview/v1",
            "horizon_seconds": value.horizon_seconds,
            "resolution": resolution,
            "steps_basis": basis,
            "sources": [
                {"source_id": identifier, "points": points} for identifier, points in curves.items()
            ],
        }
        if value.base_options is not None and first_samples is not None:
            try:
                options, applied, skipped = engine.apply(
                    value.base_options, first_samples, plan=plan_limits
                )
                result["options"] = options.model_dump()
                result["applied"] = [*(first_changes or []), *applied]
                result["skipped"] = skipped
            except ValidationError as exc:
                raise HTTPException(422, str(exc)) from exc
        return result

    @router.get("/state")
    def state():
        return {
            "contract": "listeningstackweb/modulation-state/v1",
            "checked_at": now(),
            "programs": get_programs().modulation_state(),
        }

    @router.post("/agent/validate")
    async def agent_validate(request: Request):
        try:
            value = json.loads(await body(request, limit=4096))
            if set(value) - {"expression"} or not isinstance(value.get("expression"), str):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "Send the expression text to validate")
        from . import modulation_expr as expressions

        try:
            tree = expressions.parse(value["expression"])
        except expressions.ExpressionError as exc:
            return {"ok": False, "error": str(exc), "column": exc.column}
        return {
            "ok": True,
            "names": sorted(expressions.names(tree)),
            "characters": len(value["expression"]),
        }

    #: Presets are operator material on this Mac, but the table still has a bound.
    MAX_PRESETS = 64

    @router.get("/presets")
    def presets():
        with get_programs().db() as db:
            rows = db.execute(
                "SELECT payload FROM modulation_presets ORDER BY rowid DESC LIMIT ?",
                (MAX_PRESETS,),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    @router.post("/presets/{identifier}/delete")
    async def delete_preset(identifier: str, request: Request):
        await body(request, limit=1024)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", identifier):
            raise HTTPException(400, "Choose a saved modulation preset")

        def remove():
            with get_programs().db() as db:
                removed = db.execute(
                    "DELETE FROM modulation_presets WHERE id=?", (identifier,)
                ).rowcount
            if not removed:
                raise HTTPException(404, "That modulation preset is not saved here")
            return {"id": identifier, "deleted": True}

        return await asyncio.to_thread(remove)

    @router.post("/presets")
    async def save_preset(request: Request):
        try:
            value = ModulationPreset.model_validate_json(await body(request))
        except ValidationError as exc:
            raise HTTPException(422, str(exc.errors()[0]["msg"])) from exc

        def store():
            with get_programs().db() as db:
                db.execute(
                    "INSERT OR REPLACE INTO modulation_presets VALUES (?,?)",
                    (value.id, value.model_dump_json()),
                )
                # Keep the newest; an unbounded table would grow with every save.
                db.execute(
                    "DELETE FROM modulation_presets WHERE rowid NOT IN "
                    "(SELECT rowid FROM modulation_presets ORDER BY rowid DESC LIMIT ?)",
                    (MAX_PRESETS,),
                )

        await asyncio.to_thread(store)
        return value.model_dump()

    return router
