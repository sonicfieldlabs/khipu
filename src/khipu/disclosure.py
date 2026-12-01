"""Read-time permission checks for retained host copies of owner decisions.

Never mutate journals or infer permission from an old admission receipt.
"""

import json
from typing import Literal, TypedDict

from fastapi import HTTPException

from .source_inputs import owner_request


def routing_decision_ids(value) -> set[str]:
    """Every `oida/routing-decision/v1` id anywhere inside value."""
    identifiers = set()
    pending = [(iter([value]), 0)]
    visited = 0
    while pending:
        iterator, depth = pending[-1]
        try:
            item = next(iterator)
        except StopIteration:
            pending.pop()
            continue
        visited += 1
        if depth > 64 or visited > 500000:
            raise HTTPException(413, "Disclosure traversal exceeds its aggregate bound")
        if isinstance(item, dict):
            if item.get("contract") == "oida/routing-decision/v1" and item.get("id"):
                identifier = item["id"]
                if not isinstance(identifier, str) or len(identifier) > 200:
                    raise HTTPException(423, "Invalid retained routing identity")
                identifiers.add(identifier)
                if len(identifiers) > 2000:
                    raise HTTPException(413, "Disclosure dependency count exceeds its bound")
            pending.append((iter(item.values()), depth + 1))
        elif isinstance(item, list):
            pending.append((iter(item), depth + 1))
    return identifiers


#: Decisions asked about in one request. Oída rebuilds each decision's context to answer, a few
#: hundredths of a second each on a long session's records and more while it listens; a hundred
#: in one request came close to the time a request is allowed (14 November 2026).
DISCLOSURE_BATCH = 25


def routing_states(identifiers, origins, known=None) -> dict[str, bool]:
    """Oída's current answer for each id: True only when it discloses the decision.

    Raises when Oída cannot be asked. Ids in `known` that are already True are not asked again.
    """
    known = known or {}
    states = {identifier: True for identifier in identifiers if known.get(identifier) is True}
    ordered = sorted(set(identifiers) - set(states))
    for offset in range(0, len(ordered), DISCLOSURE_BATCH):
        batch = ordered[offset : offset + DISCLOSURE_BATCH]
        proof = owner_request(
            origins["oida"],
            "/reasoning/workspace/routing/disclosure",
            data=json.dumps({"ids": batch}).encode(),
            timeout=10,
        )
        states.update(
            {identifier: proof.get("states", {}).get(identifier) is True for identifier in batch}
        )
    return states


def ensure_routing_ids(identifiers, origins, known=None):
    if not identifiers:
        return
    if len(identifiers) > 2000:
        raise HTTPException(413, "Disclosure dependency count exceeds its bound")
    try:
        states = routing_states(identifiers, origins, known)
        if not all(states.values()):
            raise ValueError("Withheld dependency")
    except Exception as exc:
        raise HTTPException(
            423, "Retained routing evidence is withheld or cannot currently be verified"
        ) from exc


def ensure_routing_disclosure(value, origins, known=None):
    ensure_routing_ids(routing_decision_ids(value), origins, known)


def without_withheld_paths(paths, origins):
    """Paths that depend on no withheld routing decision, with what was dropped (D-11).

    A path is dropped whole, because its later text can derive from the withheld decision.
    Returns (paths, withheld decision count, dropped path count, states), or None when Oída
    cannot be asked, in which case the caller keeps its all-or-nothing rule.
    """
    identifiers = routing_decision_ids(paths)
    if not identifiers:
        return paths, 0, 0, {}
    try:
        states = routing_states(identifiers, origins)
    except Exception:
        return None
    withheld = {identifier for identifier, allowed in states.items() if not allowed}
    kept = [path for path in paths if not routing_decision_ids(path) & withheld]
    return kept, len(withheld), len(paths) - len(kept), states


class MonitoringDisclosure(TypedDict, total=False):
    state: Literal["complete", "partial"]
    unavailable_sections: list[str]
    reason: str | None
    withheld: dict[str, int]


# Monitor may expose operational status without exposing an unverifiable decision
# or text derived from it. Other owner endpoints retain their all-or-nothing gate.
def monitoring_disclosure(
    value: dict, origins: dict, *, evidence=None, withheld=None, known=None
) -> dict:
    """A complete Monitor snapshot, one without the paths that depend on withheld
    decisions (`withheld`: decision and path counts), or the conservative partial snapshot
    whenever any withheld or unverifiable decision is still present."""
    try:
        ensure_routing_disclosure([value, evidence], origins, known)
    except HTTPException:
        return _partial_monitor(value)
    disclosure: MonitoringDisclosure = value.get("disclosure") or {
        "state": "complete",
        "unavailable_sections": [],
        "reason": None,
    }
    if withheld and withheld.get("decisions"):
        decisions, paths = withheld["decisions"], withheld.get("paths", 0)
        disclosure = {
            "state": "partial",
            "unavailable_sections": [],
            "withheld": {"decisions": decisions, "paths": paths},
            "reason": (
                f"Oída withholds {decisions} retained routing decision"
                f"{'' if decisions == 1 else 's'}, so the {paths} attention path"
                f"{'' if paths == 1 else 's'} that depend on them "
                f"{'is' if paths == 1 else 'are'} not shown. The rest of the Monitor is complete."
            ),
        }
    return {**value, "disclosure": disclosure}


def _partial_monitor(value: dict) -> dict:
    def fields(row, names):
        return (
            {
                key: row[key]
                for key in names
                if key in row and isinstance(row[key], (str, int, float, bool, type(None)))
            }
            if isinstance(row, dict)
            else {}
        )

    def statuses(rows):
        return [
            fields(row, ("id", "status", "stage", "waiting_for", "updated_at", "owner", "kind"))
            for row in rows or []
        ]

    runs = statuses(value.get("runs"))
    programs = statuses(value.get("programs"))
    transport = value.get("transport")
    if isinstance(transport, dict):
        transport = {
            **fields(
                transport, ("contract", "mode", "admission", "scheduler", "active", "requests")
            ),
            "actions": statuses(transport.get("actions")),
            "unresolved_occurrences": statuses(transport.get("unresolved_occurrences")),
        }
    return {
        "checked_at": value.get("checked_at"),
        "transport": transport,
        "resource_admission": fields(
            value.get("resource_admission"),
            ("capacity", "busy", "scope", "active", "available", "queued"),
        ),
        "control": {
            "runs": [
                {**row, "options": {"source": {}}, "results": {}, "steps": []} for row in runs
            ],
            "presets": [],
        },
        "program_state": {
            "programs": [{**row, "plan": {"name": "Unavailable", "steps": []}} for row in programs],
            "swarms": [],
            "presets": [],
        },
        "programs": programs,
        "runs": runs,
        "operations": statuses(value.get("operations")),
        "paths": [],
        "swarms": [],
        "modulation": {},
        "recorded_influences": [],
        "model_activity": [],
        "latest_admitted_decision": None,
        "usage": {
            "reported_decisions": None,
            "decisions": None,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "cost_status": "Unavailable: routing evidence cannot currently be verified.",
        },
        "disclosure": {
            "state": "partial",
            "unavailable_sections": [
                "routing_evidence",
                "paths",
                "swarms",
                "modulation",
                "recorded_influences",
                "model_activity",
                "usage",
                "retained_text",
            ],
            "reason": "Retained routing evidence is withheld or cannot currently be verified. Operational status remains available.",
        },
    }
