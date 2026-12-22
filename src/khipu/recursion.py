"""Recursive listening in a session: what was heard decides what is heard next.

After a window that ends a sound unit (every window of a station or an input; a file at its
end), the session offers moves, each with fixed arguments, and a decider chooses one through
Oída's decision routing: AKOÚŌ's router (`akouo`, the floor), Oída's `rules`, the admitted local
planner (`local_ecology`), or another enabled provider. Khipu checks the answer names an offered
move with its arguments unchanged, and records every candidate, the choice, the decider and any
fallback (``khipu/decision-record/v1``). When the decider cannot answer, `akouo` decides; when
Oída cannot, the session's fixed rotation does, and the record says so.
A direct harness instead proposes one candidate ID or abstains. It has no fallback.

The moves:

* a station: a new window of it, or another station (up to three, in the pattern's order,
  cooling ones last; at `dwell_max` it must move);
* a file, at its end: the next file, a file not yet heard (up to three), a heard file near it or
  one that contrasts (Akousmata's acoustic retrieval over this workspace's records: a file with
  no record yet has no acoustic profile), or the same window again through another listening
  mode (up to two);
* an input: another window;
* in a session with several kinds of source, another kind (up to three).

A person's account is never part of a decider's context unless the owner's switch for a
person's notes is on.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import time
from datetime import UTC, datetime

DECISION = "khipu/decision-record/v1"
MARK = "khipu/decision-mark/v1"
EXPORT = "khipu/decision-export/v1"
DECIDERS = {"akouo": "akouo", "rules": "rules", "local_planner": "local_ecology"}


def provider_of(decider: str | None) -> str:
    """The Oída decision provider a session's decider names."""
    decider = decider or "akouo"
    if decider.startswith("provider:"):
        return decider.removeprefix("provider:")
    if decider not in DECIDERS:
        raise ValueError("decider: akouo, rules, local_planner or provider:<id>")
    return DECIDERS[decider]


def rules_of(recursion: dict):
    """The station rules a session's recursion names (dwell, cooldown, pattern)."""
    from .circuit import StationRules

    given = {
        k: v
        for k, v in (recursion.get("rules") or {}).items()
        if k
        in {"dwell_min", "dwell_max", "cooldown", "pattern", "max_depth", "allow_speech_content"}
    }
    return StationRules.model_validate(dict(given, enabled=True))


# ── the session's own memory ──────────────────────────────────────────────────────────


def empty_memory() -> dict:
    return {"sources": {}, "totals": {"windows": 0, "moves": {}}, "current_source": None}


def fold(memory: dict, source_key: str, *, move: str, mode: str | None = None) -> dict:
    """One window heard at `source_key`: visits, dwell, the window it was last heard."""
    memory = memory or empty_memory()
    totals = memory.setdefault("totals", {"windows": 0, "moves": {}})
    totals["windows"] = int(totals.get("windows") or 0) + 1
    totals.setdefault("moves", {})[move] = int(totals["moves"].get(move, 0)) + 1
    entry = memory.setdefault("sources", {}).setdefault(
        source_key, {"windows": 0, "dwell": 0, "last_window": 0, "modes": {}}
    )
    entry["windows"] += 1
    entry["dwell"] = entry["dwell"] + 1 if memory.get("current_source") == source_key else 1
    entry["last_window"] = totals["windows"]
    if mode:
        entry.setdefault("modes", {})[mode] = int(entry["modes"].get(mode, 0)) + 1
    memory["current_source"] = source_key
    return memory


def merged(memory: dict, other: dict | None) -> dict:
    """This session's memory with another's sources read in (never written back)."""
    if not other:
        return memory
    value = json.loads(json.dumps(memory))
    for key, entry in (other.get("sources") or {}).items():
        mine = value["sources"].setdefault(
            key, {"windows": 0, "dwell": 0, "last_window": 0, "modes": {}}
        )
        mine["windows"] += int(entry.get("windows") or 0)
    return value


# ── the offered moves ─────────────────────────────────────────────────────────────────


def _lease_active(lease: dict | None, *, ref: str | None = None) -> bool:
    """Whether `lease` is an active held-window lease for `ref`."""
    if not isinstance(lease, dict):
        return False
    if lease.get("status") not in {None, "leased"}:
        return False
    if not lease.get("id") or not lease.get("sha256"):
        return False
    if ref is not None and lease.get("ref") not in {None, ref}:
        return False
    expires = lease.get("expires_at")
    if not isinstance(expires, str):
        return False
    try:
        until = datetime.fromisoformat(expires)
    except ValueError:
        return False
    return until.tzinfo is not None and until > datetime.now(UTC)


def require_held_window(lease, ref, arguments):
    """Time may pass while a decider is answering or the session is resting."""
    if (
        not _lease_active(lease, ref=ref)
        or lease["id"] != arguments.get("lease_id")
        or lease["sha256"] != arguments.get("lease_sha256")
    ):
        raise ValueError("The held radio window expired or changed")


def _relisten_modes(
    modes: list[str], used: set[str], preferred: list[str] | None = None
) -> list[str]:
    """Up to two listening modes not yet used, preferring Jev/AKOÚŌ ears first."""
    ordered: list[str] = []
    for mode in preferred or []:
        if mode and mode in modes and mode not in ordered:
            ordered.append(mode)
    for mode in modes:
        if mode not in ordered:
            ordered.append(mode)
    return [m for m in ordered if m not in used][:2]


def candidates(
    value: dict,
    slot: dict,
    files: list[dict],
    *,
    rules,
    memory: dict,
    modes: list[str],
    related: list[str] | None = None,
    preferred_modes: list[str] | None = None,
    lease: dict | None = None,
    heard_sources: set[str] | None = None,
    zones: dict[str, str | None] | None = None,
) -> tuple[list[dict], list[dict]]:
    """The moves offered after this window, and what was not offered and why."""
    from .circuit import order_stations, station_state

    offered, not_offered = [], []
    slots = value["plan"]["slots"]
    cursor = value["cursor"]
    dropped = value.get("dropped") or {}
    if slot["kind"] == "radio":
        key = slot["key"]
        state = station_state(memory, "radio:" + key, rules)
        stations = [
            s["key"] for s in slots if s["kind"] == "radio" and "radio:" + s["key"] not in dropped
        ]
        if not state["must_move"]:
            offered.append(dict(id="fragment", action="switch_source",
                                description=f"Hear a new window of {slot['label']}"[:240],
                                arguments=dict(source_key=key, source_kind="radio")))  # fmt: skip
        else:
            not_offered.append(
                dict(move="fragment", reason=f"The stay reached dwell {rules.dwell_max}")
            )
        keyed = {"sources": {k.removeprefix("radio:"): v for k, v in (memory.get("sources") or {}).items()
                             if k.startswith("radio:")},
                 "totals": memory.get("totals") or {}}  # fmt: skip
        labels = {s["key"]: s["label"] for s in slots if s["kind"] == "radio"}
        for index, other in enumerate(order_stations(keyed, stations, key, rules, zones=zones)[:3]):
            offered.append(dict(id=f"station_{index}", action="switch_source",
                                description=f"Listen to {labels.get(other, other)}"[:240],
                                arguments=dict(source_key=other, source_kind="radio")))  # fmt: skip
        lease_requested = bool(
            ((value.get("order") or {}).get("recursion") or {}).get("lease_seconds")
        )
        if _lease_active(lease, ref=key) and modes:
            used_on_lease = set(lease.get("modes_heard") or [])
            picks = _relisten_modes(modes, used_on_lease, preferred_modes)
            if picks:
                for n, mode in enumerate(picks):
                    offered.append(
                        dict(
                            id=f"relisten_{n}",
                            action="relisten",
                            description=f"The held live window again, heard as {mode}"[:240],
                            arguments=dict(
                                source_key=key,
                                listening_mode=mode,
                                lease_id=lease["id"],
                                lease_sha256=lease["sha256"],
                            ),
                        )
                    )
            else:
                not_offered.append(
                    dict(
                        move="relisten",
                        reason="Every offered listening mode for this held window was already heard",
                    )
                )
        elif lease_requested:
            not_offered.append(
                dict(
                    move="relisten",
                    reason=(
                        (lease or {}).get("reason")
                        or "No held window lease is active for this live window"
                    ),
                )
            )
        else:
            not_offered.append(
                dict(
                    move="relisten",
                    reason="A live window is not kept in a session, so it is not heard again",
                )
            )
    elif slot["kind"] == "files":
        heard = (
            heard_sources
            if heard_sources is not None
            else {m["source"] for m in value.get("moves") or [] if m.get("status") == "complete"}
        )
        last = (value.get("last") or {}).get("ref")
        if cursor["file"] < len(files):
            nxt = files[cursor["file"]]
            offered.append(dict(id="next", action="switch_source",
                                description=f"The next file: {nxt['name']}"[:240],
                                arguments=dict(source_key=nxt["ref"], source_kind="file", pick="next")))  # fmt: skip
        unheard = [i for i, f in enumerate(files) if f["ref"] not in heard and i != cursor["file"]]
        rng = random.Random(f"{value['id']}:{len(value.get('moves') or [])}")
        rng.shuffle(unheard)
        for n, index in enumerate(unheard[:3]):
            offered.append(dict(id=f"unheard_{n}", action="switch_source",
                                description=f"A file not yet heard: {files[index]['name']}"[:240],
                                arguments=dict(source_key=files[index]["ref"], source_kind="file", pick="unheard")))  # fmt: skip
        nearby = [r for r in (related or []) if r != last]
        if nearby:
            for kind, ref in (("near", nearby[0]), ("contrast", nearby[-1])):
                if kind == "contrast" and len(nearby) < 2:
                    break
                name = next((f["name"] for f in files if f["ref"] == ref), ref)
                offered.append(dict(id=kind, action="switch_source",
                                    description=f"A heard file {'near this one' if kind == 'near' else 'that contrasts'}: {name}"[:240],
                                    arguments=dict(source_key=ref, source_kind="file", pick=kind)))  # fmt: skip
        else:
            not_offered.append(
                dict(
                    move="near, contrast",
                    reason="Acoustic retrieval found no heard file related to this one",
                )
            )
        if last and modes:
            used = set(((memory.get("sources") or {}).get(last) or {}).get("modes") or {})
            for n, mode in enumerate(_relisten_modes(modes, used, preferred_modes)):
                offered.append(dict(id=f"relisten_{n}", action="relisten",
                                    description=f"The same window again, heard as {mode}"[:240],
                                    arguments=dict(source_key=last, listening_mode=mode)))  # fmt: skip
    else:
        offered.append(dict(id="input_again", action="switch_source",
                            description=f"Another window of {slot['label']}"[:240],
                            arguments=dict(source_key=slot["key"], source_kind="input")))  # fmt: skip
    current = cursor["slot"] % len(slots)
    for index, other in enumerate(slots):
        if index == current or _slot_key(other) in dropped or other["kind"] == slot["kind"]:
            continue
        if len([c for c in offered if c["id"].startswith("source_")]) >= 3:
            break
        offered.append(dict(id=f"source_{index}", action="switch_source",
                            description=f"Turn to {other.get('label') or 'the pool files'}"[:240],
                            arguments=dict(source_key=_slot_key(other), source_kind="slot")))  # fmt: skip
    return offered[:23], not_offered


def _slot_key(slot) -> str:
    return "files" if slot["kind"] == "files" else f"{slot['kind']}:{slot['key']}"


def unchanged(candidate: dict, proposal: dict) -> bool:
    """Whether a decider kept every argument of the candidate it chose."""
    given = proposal.get("arguments") or {}
    return all(given.get(k) == v for k, v in (candidate.get("arguments") or {}).items())


def apply(value: dict, chosen: dict, files: list[dict]) -> None:
    """Move the session's cursor to the chosen move; the next window hears it."""
    cursor, slots = value["cursor"], value["plan"]["slots"]
    arguments = chosen["arguments"]
    kind = arguments.get("source_kind")
    if chosen["action"] == "relisten":
        forced = dict(ref=arguments["source_key"], listening_mode=arguments["listening_mode"])
        if arguments.get("lease_id") and arguments.get("lease_sha256"):
            forced["lease_id"] = arguments["lease_id"]
            forced["lease_sha256"] = arguments["lease_sha256"]
        cursor["forced"] = forced
        return
    if kind == "radio":
        index = next(
            i
            for i, s in enumerate(slots)
            if s["kind"] == "radio" and s["key"] == arguments["source_key"]
        )
        if index != cursor["slot"] % len(slots):
            cursor.update(slot=index, stay_started=None)
        return
    if kind == "file":
        index = next(i for i, f in enumerate(files) if f["ref"] == arguments["source_key"])
        cursor.update(file=index, window=0)
        cursor["slot"] = next(i for i, s in enumerate(slots) if s["kind"] == "files")
        return
    if kind == "input":
        cursor["slot"] = next(
            i
            for i, s in enumerate(slots)
            if s["kind"] == "input" and s["key"] == arguments["source_key"]
        )
        return
    if kind == "slot":
        cursor.update(slot=next(i for i, s in enumerate(slots) if _slot_key(s) == arguments["source_key"]),
                      stay_started=None)  # fmt: skip


# ── asking a decider ─────────────────────────────────────────────────────────────────


def routing_request(
    value: dict,
    *,
    provider: str,
    record_id: str,
    offered: list[dict],
    circuit: dict | None,
    comparison_ids: list[str],
    step: int,
) -> dict:
    """The request Oída's decision routing takes (`RoutingRequest`), for one decision."""
    from .model_contracts import DECISION_CONTEXT_CONTRACT, DecisionSettings

    actions = sorted({c["action"] for c in offered})
    rec = (value.get("order") or {}).get("recursion") or {}
    primary = provider == provider_of(rec.get("decider"))
    direct = bool(rec.get("decision_harness"))
    fallback = provider != "akouo" and not direct
    settings = DecisionSettings(
        enabled=True,
        provider_id=provider,
        allowed_actions=actions,
        model_id=rec.get("model_id") if primary else None,
        allow_external_text=primary and rec.get("allow_external_text") is True,
        fallback="provider" if fallback else "stop",
        fallback_provider_id="akouo" if fallback else None,
        limits=(rec.get("decision_limits") or {}) if direct else {},
    )
    request_id = f"{value['id'][4:]}-d{step:05d}"
    return dict(
        request_id=request_id,
        chain_id="session-" + value["id"][4:],
        record_id=record_id,
        settings=settings.model_dump(mode="json"),
        comparison_ids=comparison_ids[:8],
        allowed_actions=actions,
        context=dict(
            contract=DECISION_CONTEXT_CONTRACT,
            run_id="session-" + value["id"][4:],
            agent_id=(value.get("origin") or {}).get("agent") or "session-" + value["id"][4:],
            workspace_id=value.get("workspace"),
            # Oída admits new work only under the generation the workspace runs now.
            owner_generation=_generation(),
            candidates=offered,
            last_actions=[m.get("move") for m in (value.get("decisions_tail") or [])][-3:],
            # A direct turn selects only the next move. Hours and sounds do not
            # determine a window count. Keep the older owner wire value unchanged.
            remaining={"steps": 1} if direct else {"windows": 10**6},
            fresh_until=datetime.fromtimestamp(
                time.time() + settings.limits.deadline_seconds, UTC
            ).isoformat(),
            **({"circuit": circuit} if circuit else {}),
        ),
    )


def ask(call, request: dict, *, deadline_seconds: float = 120, poll=0.5, sleep=time.sleep) -> dict:
    """Submit a routing job to Oída and read its result within its deadline; cancel otherwise.

    The job is read soon and then less often, up to every `poll` seconds: a deterministic decider
    answers in a fraction of a second and is not kept waiting for a whole pause."""
    job = call("oida", "/reasoning/workspace/routing/jobs", request, timeout=30)
    deadline = time.monotonic() + deadline_seconds
    pause = min(0.1, poll)
    try:
        while job.get("status") in {"queued", "running"}:
            if time.monotonic() >= deadline:
                raise TimeoutError("The decider did not answer within its deadline")
            sleep(pause)
            pause = min(poll, pause * 1.6)
            job = call(
                "oida", "/reasoning/workspace/routing/jobs/" + request["request_id"], timeout=15
            )
        if job.get("status") != "complete":
            raise ValueError(job.get("error") or "The decision did not complete")
        return job["result"]
    except BaseException:
        if job.get("status") in {"queued", "running"}:
            try:
                call(
                    "oida",
                    "/reasoning/workspace/routing/jobs/" + request["request_id"] + "/cancel",
                    {},
                    timeout=10,
                )
            except Exception as exc:
                logging.getLogger(__name__).debug(
                    "recursion: cancel request failed (%s)", type(exc).__name__
                )
        raise


def _generation() -> str | None:
    from .compatibility import environment_value

    return environment_value("KHIPU_WORKSPACE_GENERATION") or None


def context_digest(request: dict) -> str:
    raw = json.dumps(request.get("context") or {}, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()
