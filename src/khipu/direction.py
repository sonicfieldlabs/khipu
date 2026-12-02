"""Orders in plain words (``khipu/direction/v1``).

A sentence, in Spanish or English, goes to the local planner through Oída
(`POST /reasoning/workspace/direction`): only the local planner reads it, and it is given the
sentence, the names of this workspace's pools, folders, stations, inputs and presets, the shape
of a session order and the hand-written examples, never a record, a note or an account. What it
returns is validated as any session order is. An order that is not valid is answered with what
is wrong, never repaired by guessing. Nothing starts from it: the person reads the order, what
was not placed and what was assumed, and confirms it, which sends it to the line recorded as
proposed by a model and admitted by its owner.
"""

from __future__ import annotations

import hashlib
import json
import logging
from importlib.resources import files
from pathlib import Path

logger = logging.getLogger(__name__)

CONTRACT = "khipu/direction/v1"

#: The shape the planner fills: a session order without the parts it never sets (contract,
#: workspace, relay), flat (no references), with the vocabulary of each choice.
ORDER_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "sources": {
            "type": "object",
            "properties": {
                "radio": {"type": "object", "properties": {"stations": {"type": "array", "items": {"type": "string"}}}},
                "pools": {"type": "array", "items": {"type": "object", "properties": {
                    "pool": {"type": "string"}, "folders": {"type": "array", "items": {"type": "string"}}}}},
                "inputs": {"type": "array", "items": {"type": "object", "properties": {"input": {"type": "string"}}}},
            },
        },
        "selection": {"type": "object", "properties": {
            "mode": {"enum": ["all", "count", "endless"]}, "count": {"type": "integer"},
            "order": {"enum": ["listed", "seeded", "decider"]}, "when_done": {"enum": ["end", "again"]}}},
        "hearing": {"type": "object", "properties": {
            "file": {"type": "object", "properties": {"mode": {"enum": ["whole", "first", "windows"]}, "count": {"type": "integer"}}},
            "station": {"type": "object", "properties": {"stay_seconds": {"type": "integer"}}},
            "input": {"type": "object", "properties": {"seconds": {"type": "number"}}}}},
        "timing": {"type": "object", "properties": {
            "form": {"enum": ["open", "bounded", "pulsed"]}, "hours": {"type": "number"},
            "sounds": {"type": "integer"},
            "pulse": {"type": "object", "properties": {"listen_seconds": {"type": "number"}, "every_seconds": {"type": "integer"}}}}},
        "rotation": {"type": "object", "properties": {"order": {"enum": ["listed", "seeded"]}}},
        "recursion": {"type": "object", "properties": {"enabled": {"type": "boolean"}}},
        "listening": {"type": "object", "properties": {"preset": {"type": "string"}}},
        "background": {"type": "boolean"},
    },
}  # fmt: skip


def examples() -> dict:
    return json.loads(
        files("khipu").joinpath("direction_examples.json").read_text(encoding="utf-8")
    )


def catalog(service) -> dict:
    """The names a sentence may use here: pools and folders, stations, inputs, run presets."""
    from . import pools

    found = dict(pools=[], stations=[], inputs=[], presets=[])
    try:
        for pool in pools.list_pools()["pools"]:
            found["pools"].append(dict(
                id=pool["id"], name=pool.get("name"),
                folders=[dict(id=f["id"], name=Path(f["path"]).name) for f in pool.get("folders") or [] if f.get("enabled")],
            ))  # fmt: skip
    except Exception as exc:
        logger.debug("direction catalog: failed to list pools (%s)", type(exc).__name__)
    try:
        rows = service.control.circuit_stations().get("stations") or []
        found["stations"] = [
            dict(id=r["id"], name=r["name"])
            for r in rows
            if r.get("analysis") and r.get("capture") is not False
        ][:64]
    except Exception as exc:
        logger.debug("direction catalog: failed to list stations (%s)", type(exc).__name__)
    try:
        devices = service.control.call("oida", "/inputs/devices").get("devices") or []
        found["inputs"] = [dict(id="default", label="The computer's default input")] + [
            dict(id=d["id"], label=d.get("label") or d.get("name") or d["id"]) for d in devices[:8]
        ]
    except Exception as exc:
        logger.debug("direction catalog: failed to list input devices (%s)", type(exc).__name__)
    with service.control.db() as db:
        presets = [json.loads(r[0]) for r in db.execute("SELECT payload FROM presets").fetchall()]
    found["presets"] = [
        dict(id=p["id"], name=p.get("name")) for p in presets if isinstance(p.get("id"), str)
    ][:40]
    return found


def unknown_names(order: dict, names: dict) -> list[str]:
    """Ids the order uses that the catalogue does not hold."""
    problems = []
    sources = order.get("sources") or {}
    stations = {s["id"] for s in names.get("stations") or []}
    for key in (sources.get("radio") or {}).get("stations") or []:
        if key not in stations:
            problems.append(f"No station here is called {key}")
    known_pools = {
        p["id"]: {f["id"] for f in p.get("folders") or []} for p in names.get("pools") or []
    }
    for item in sources.get("pools") or []:
        pool = item.get("pool")
        if pool != "remote" and pool not in known_pools:
            problems.append(f"No pool here is called {pool}")
        for folder in item.get("folders") or []:
            if pool in known_pools and folder not in known_pools[pool]:
                problems.append(f"The pool {pool} has no folder {folder}")
    inputs = {i["id"] for i in names.get("inputs") or []}
    for item in sources.get("inputs") or []:
        if item.get("input") not in inputs:
            problems.append(f"No input here is called {item.get('input')}")
    preset = (order.get("listening") or {}).get("preset")
    if preset and preset not in {p["id"] for p in names.get("presets") or []}:
        problems.append(f"No preset here is called {preset}")
    return problems


def complete(raw: dict, sentence: str, names: dict, assumed: list[str]) -> dict:
    """What the planner never sets, filled as the form fills it, each said in `assumed`."""
    order = json.loads(json.dumps(raw))
    if not order.get("title"):
        order["title"] = sentence.strip()[:120]
    if not (order.get("listening") or {}).get("preset") and names.get("presets"):
        order["listening"] = dict(preset=names["presets"][0]["id"])
        assumed.append(
            f"Heard with the preset {names['presets'][0].get('name') or names['presets'][0]['id']}"
        )
    return order


def direct(service, sentence: str, *, call=None) -> dict:
    """Ask the local planner for the order a sentence describes, and validate what it wrote."""
    from pydantic import ValidationError

    from .sessions import SessionOrder, digest

    sentence = (sentence or "").strip()
    if not sentence or len(sentence) > 500:
        raise ValueError("A sentence of 1 to 500 characters")
    names = catalog(service)
    example = examples()
    body = dict(
        sentence=sentence,
        catalog=names,
        order_schema=ORDER_SCHEMA,
        examples=[dict(sentence=e["sentence"], order=e["expect"]) for e in example["examples"]],
    )
    answer = (call or service.control.call)(
        "oida", "/reasoning/workspace/direction", body, timeout=120
    )
    unplaced = [str(x) for x in answer.get("unplaced") or []]
    assumed = [str(x) for x in answer.get("assumed") or []]
    order = complete(answer.get("order") or {}, sentence, names, assumed)
    problems = unknown_names(order, names)
    valid = None
    try:
        valid = SessionOrder.model_validate(order)
    except ValidationError as exc:
        for error in exc.errors()[:6]:
            problems.append(".".join(str(p) for p in error["loc"]) + ": " + error["msg"])
    ok = valid is not None and not problems
    return dict(
        contract=CONTRACT,
        sentence=sentence,
        order=valid.model_dump(mode="json") if ok else order,
        digest=digest(valid) if ok else None,
        valid=ok,
        problems=problems,
        unplaced=unplaced,
        assumed=assumed,
        planner=dict(
            provider=answer.get("provider_id"),
            model=answer.get("model_id"),
            input_sha256=answer.get("input_sha256"),
        ),
        proposed=dict(
            by="local_planner", sentence_sha256=hashlib.sha256(sentence.encode()).hexdigest()
        ),
    )


def matches(expected, got, *, loose=False) -> bool:
    """Whether `got` holds what `expected` says: a partial order, `<…>` a catalogue id that the
    caller resolved, `<some>` any non-empty choice. `loose` takes every `<…>` as any value, for a
    check against a live catalogue."""
    if expected == "<some>" or (loose and isinstance(expected, str) and expected.startswith("<")):
        return bool(got)
    if isinstance(expected, dict):
        return isinstance(got, dict) and all(
            matches(v, got.get(k), loose=loose) for k, v in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(got, list)
            and len(expected) == len(got)
            and all(matches(a, b, loose=loose) for a, b in zip(expected, got, strict=True))
        )
    return expected == got
