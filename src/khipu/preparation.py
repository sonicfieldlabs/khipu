"""A listening prepared from an existing preset: its exact payload, digest and envelope.

The agent server proposes with these functions and the listening queue holds what they return
until Khipu is free. They are pure: nothing here reads an owner, a store or the clock, and
nothing starts work.
"""

from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy

#: The local envelope's fixed parts: local reasoning only, no web, no external or cloud audio,
#: no generation, no discovery, no microphone; programs bounded in wall time.
LOCAL_PROVIDERS = {"local_structured", "rules"}
LOCAL_CONTEXTS = {"record", "memory"}
# Kept for older MCP clients. New providers are outside the local envelope by default.
CLOUD_AUDIO = {"google", "alibaba"}
LOCAL_AUDIO = frozenset({"oida_moss", "local_audio", "local"})
SOURCE_KINDS = {"radio", "library", "file", "simulated"}
#: What names a source in a Selection; replacing the source drops them all.
SOURCE_FIELDS = {
    "kind",
    "ref",
    "label",
    "mode",
    "folder_sweep",
    "window_bounds",
    "live_end_seconds",
    "start_seconds",
    "expected_source_sha256",
    "declared_lineage",
    "context_refs",
    "allow_external_audio",
    "external",
}
#: A whole sound is heard as a chain of windows, one step each; a plan holds 24 steps.
MAX_WINDOWS = 24


class PreparationError(ValueError):
    """Why a listening could not be prepared, said in one line."""


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def payload_digest(**binding):
    """The digest of a prepared payload with what it is bound to (contract, generation, …)."""
    return hashlib.sha256(canonical(binding).encode()).hexdigest()


def bounded_int(value, what, low, high, default=None):
    if value is None:
        return default
    if type(value) is not int or not low <= value <= high:
        raise PreparationError(f"{what}: a whole number between {low} and {high}")
    return value


def find_preset(preset_id, run_presets, program_presets):
    """The run preset and the program preset with this id (one of them is None)."""
    run_preset = next((p for p in run_presets if p.get("id") == preset_id), None)
    program_preset = next((p for p in program_presets if p.get("id") == preset_id), None)
    if run_preset is None and program_preset is None:
        raise PreparationError(
            "No existing preset has that id (see presets); presets are made by the owner"
        )
    return run_preset, program_preset


def build(
    preset_id,
    run_preset,
    program_preset,
    *,
    source=None,
    seconds=None,
    start_seconds=None,
    question=None,
    minutes=None,
    cycles=None,
):
    """The payload of a listening with this preset: `(payload, steps, minutes)`.

    The preset's listening settings stay; a given source replaces what named the old one.
    A run preset with `minutes` becomes the same listening repeated in a bounded loop.
    """
    if question is not None and (
        not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000
    ):
        raise PreparationError("question: text of 1 to 2000 characters")

    def adjust(options):
        options = deepcopy(options)
        if source is not None:
            kept = {
                k: v for k, v in (options.get("source") or {}).items() if k not in SOURCE_FIELDS
            }
            options["source"] = {**kept, **source}
        src = options.setdefault("source", {})
        if seconds is not None:
            src["seconds"] = bounded_int(seconds, "seconds", 1, 60)
        if start_seconds is not None:
            src["start_seconds"] = bounded_int(start_seconds, "start_seconds", 0, 86400)
        if question is not None:
            options["question"] = question.strip()
        return options

    if run_preset is not None and minutes is None:
        if cycles is not None:
            raise PreparationError(
                "cycles need minutes: a longer listening repeats this preset in a loop"
            )
        payload = dict(
            kind="run", preset=preset_id, options=adjust(run_preset.get("options") or {})
        )
        steps = [payload["options"]]
        span = round((payload["options"].get("source") or {}).get("seconds", 10) / 60, 2)
    elif run_preset is not None:
        # A longer listening is the same preset's listening repeated in a loop, bounded in time.
        span = bounded_int(minutes, "minutes", 1, 240)
        count = bounded_int(cycles, "cycles", 1, 24, min(24, span))
        plan = dict(
            kind="loop",
            name=(str(run_preset.get("name") or preset_id)[:60] + f" · {span} min"),
            steps=[adjust(run_preset.get("options") or {})],
            cycles=count,
            limits=dict(time_seconds=span * 60, max_operations=count, deadline="cancel"),
        )
        payload = dict(kind="program", preset=preset_id, plan=plan)
        steps = plan["steps"]
        span = float(span)
    else:
        plan = deepcopy(program_preset.get("plan") or {})
        plan["steps"] = [adjust(s) for s in plan.get("steps") or []]
        limits = plan.setdefault("limits", {})
        if minutes is not None:
            limits["time_seconds"] = bounded_int(minutes, "minutes", 1, 240) * 60
        limits["deadline"] = "cancel"
        if cycles is not None:
            if plan.get("kind") != "loop":
                raise PreparationError("cycles apply to a loop; this preset is a chain")
            plan["cycles"] = bounded_int(cycles, "cycles", 1, 24)
        payload = dict(kind="program", preset=preset_id, plan=plan)
        steps = plan["steps"]
        span = round(limits.get("time_seconds", 600) / 60, 2)
    return payload, steps, span


def window_count(duration, seconds):
    """How many windows of `seconds` it takes to hear a sound of `duration` from its start."""
    return max(1, math.ceil(max(float(duration), 0.0) / float(seconds) - 1e-9))


def window_chain(preset_id, options, *, duration, seconds, name):
    """One sound heard whole: a chain with one step per consecutive window.

    Every step is the same listening at a later start. Refused when it would take more than
    24 windows, so the number of passes is known, and said, before anything is queued.
    """
    seconds = bounded_int(seconds, "seconds", 1, 60)
    count = window_count(duration, seconds)
    if count > MAX_WINDOWS:
        raise PreparationError(
            f"Hearing this sound whole takes {count} windows of {seconds} seconds; "
            f"a chain holds {MAX_WINDOWS}. Choose longer windows or a part of it"
        )
    steps = []
    for index in range(count):
        step = deepcopy(options)
        step.setdefault("source", {}).update(seconds=seconds, start_seconds=index * seconds)
        steps.append(step)
    plan = dict(
        kind="chain",
        name=(str(name)[:56] + f" · {count} windows")[:80],
        steps=steps,
        limits=dict(
            # One listening and what follows it per window; the whole sound is the point, so
            # the chain does not stop early for want of novelty.
            time_seconds=min(14400, max(600, count * 600)),
            max_operations=min(200, count * 8),
            stop_when_stagnant=False,
        ),
    )
    return dict(kind="program", preset=preset_id, plan=plan), count


def envelope_problems(payload, oida_profile, expected_profile, max_minutes, *, bounds=True):
    """Why a prepared listening falls outside the local envelope (an empty list: inside).

    ``expected_profile`` names the Oída profile the owner approved; without one, any profile
    with a model fits and ``stub`` (where no model hears) does not. ``bounds=False`` leaves out
    what bounds an agent alone (the profile, the program's time and deadline, the source kinds
    admitted for agents) and keeps what leaves this computer or makes sound: the operator's own
    orders are warned by the same reading.
    """
    problems = []
    if bounds:
        if oida_profile is None:
            problems.append("Oída's profile is unknown (Oída did not answer)")
        elif expected_profile and oida_profile != expected_profile:
            problems.append(f"Oída runs the '{oida_profile}' profile, not '{expected_profile}'")
        elif oida_profile == "stub":
            problems.append("Oída runs the 'stub' profile, where no model hears")
    if payload["kind"] == "program":
        plan = payload["plan"]
        steps = plan.get("steps") or []
        limits = plan.get("limits") or {}
        if plan.get("discovery"):
            problems.append("a Discovery exploration is not a listening of admitted sources")
        if plan.get("allow_generation"):
            problems.append("the program permits generation")
        if bounds and (limits.get("time_seconds") or 600) > max_minutes * 60:
            problems.append(
                f"the program may run {limits.get('time_seconds', 600) // 60} minutes, more than {max_minutes}"
            )
        if bounds and limits.get("deadline") != "cancel":
            problems.append("the program's time limit is not a deadline (deadline: cancel)")
    else:
        steps = [payload["options"]]
    for i, o in enumerate(steps):
        at = f"step {i + 1}: " if payload["kind"] == "program" else ""
        source = o.get("source") or {}
        for pin in (source.get("harness"), o.get("reasoning_harness"), o.get("decision_harness")):
            if pin is not None and (not isinstance(pin, dict) or pin.get("harness_id") != "oida"):
                problems.append(f"{at}a direct harness is outside the local listening envelope")
        if o.get("provider_id", "local_structured") not in LOCAL_PROVIDERS:
            problems.append(f"{at}reasoning provider '{o.get('provider_id')}' is not local")
        if o.get("reasoning_context", "memory") not in LOCAL_CONTEXTS:
            problems.append(f"{at}reasoning context '{o.get('reasoning_context')}' reads the web")
        if source.get("external"):
            problems.append(f"{at}external processing is outside the local listening envelope")
        if o.get("allow_external_audio") or source.get("allow_external_audio"):
            problems.append(f"{at}external audio is allowed")
        model = source.get("audio_model") or {}
        if model and isinstance(model, dict) and model.get("provider_id") not in LOCAL_AUDIO:
            problems.append(
                f"{at}audio model provider '{model.get('provider_id')}' is a cloud provider"
            )
        if o.get("generation", "off") != "off":
            problems.append(f"{at}generation is on")
        decision = o.get("decision")
        # For an agent any decision block is outside; for the operator, one that is switched on.
        if decision and (bounds or not isinstance(decision, dict) or decision.get("enabled")):
            problems.append(f"{at}decision routing may call other providers")
        if bounds and source.get("kind") not in SOURCE_KINDS:
            problems.append(f"{at}source kind '{source.get('kind')}' is not admitted for agents")
    return problems
