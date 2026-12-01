"""What Khipu's pages show of a circuit: its stations, whether it can run, and its moves.

A circuit is a routed situated loop over live stations (`circuit.py`, `situated.py`). Until
N6 it was started only by a request that carried `RunOptions.circuit`, and none of Khipu's
pages named it. This module reads, for those pages:

- `stations`: the stations a circuit may visit, from the source registry and Oída's capture
  sources: each one's terms (tier and uses), whether Oída can capture it, and whether a window
  of it may be held to be heard again (a lease needs both the terms and Oída's capture source);
- `readiness`: whether the circuit a run carries can run as a circuit, and if not, why; or what
  it will not do (no lease, no sounding) when it can;
- `chain_circuit` and `move_view`: what a chain kept of its circuit and of each move.

Nothing here starts, changes or decides anything.
"""

from __future__ import annotations

CONTRACT_STATIONS = "khipu/circuit-stations/v1"
CONTRACT_READINESS = "khipu/circuit-readiness/v1"
CONTRACT_CHAIN = "khipu/circuit-chain/v1"

#: Moves that hear a new live window (as circuit.NEW_WINDOW_MOVES).
NEW_WINDOW = {"new_fragment", "switch_source"}


def _text(value, size=600):
    return str(value)[:size] if isinstance(value, str) and value else None


def stations(capture_sources: list[dict] | None, registry=None) -> dict:
    """The stations a circuit may visit, as the circuit group lists them.

    `capture_sources` is Oída's `/sources/capture` listing (absent when Oída is not connected:
    capture is then unknown, not refused).
    """
    from . import source_registry

    registry = registry or source_registry.load()
    by_id = {s.get("id"): s for s in (capture_sources or []) if isinstance(s, dict)}
    rows = []
    for source in source_registry.khipu_catalogue(registry):
        analysis, analysis_reason = source_registry.allowed(source, "analysis")
        recording, recording_reason = source_registry.allowed(source, "temporary_recording")
        capture = by_id.get(source.id)
        if capture is None:
            capture = next((by_id[a] for a in source.aliases if a in by_id), None)
        if capture_sources is None:
            capturable, capture_reason = (
                None,
                "Oída is not connected, so its capture sources are unknown.",
            )
        elif capture is None:
            capturable, capture_reason = (
                False,
                "Oída has no capture source for this station in this workspace.",
            )
        elif capture.get("consent") != "granted":
            capturable, capture_reason = (
                False,
                "Oída's capture source for this station has no granted consent.",
            )
        else:
            capturable, capture_reason = True, None
        declared = bool(capture and isinstance(capture.get("lease"), dict))
        if not recording:
            lease, lease_reason = False, recording_reason
        elif capture_sources is None:
            lease, lease_reason = None, capture_reason
        elif not declared:
            lease, lease_reason = (
                False,
                "The terms allow it, and Oída's capture source declares no lease "
                "(generate the capture manifest with --leases).",
            )
        else:
            lease, lease_reason = True, None
        rights = source.rights
        rows.append(
            {
                "id": source.id,
                "name": source.name,
                "place": ", ".join(x for x in (source.place.city, source.place.country) if x),
                "time_zone": source.time_zone,
                "kind": source.kind,
                "state": source.state,
                "tier": rights.tier if rights else None,
                "checked_at": rights.checked_at if rights else None,
                "uses": rights.uses.model_dump() if rights else None,
                "analysis": analysis,
                "analysis_reason": None if analysis else analysis_reason,
                "capture": capturable,
                "capture_reason": capture_reason,
                "lease": lease,
                "lease_reason": lease_reason,
                "lease_seconds": (capture.get("lease") or {}).get("max_seconds")
                if declared
                else None,
                "publication": source_registry.allowed(source, "text_publication")[0],
            }
        )
    rows.sort(key=lambda r: (not r["analysis"], r["state"] != "admitted", r["name"].lower()))
    return {
        "contract": CONTRACT_STATIONS,
        "stations": rows,
        "oida_connected": capture_sources is not None,
    }


def readiness(options, policy: dict | None, listing: dict | None) -> dict:
    """Whether the circuit `options` carries can run as a circuit, and what it will not do.

    `policy` is the workspace's situated settings (Oída's), `listing` the result of
    `stations()`. A *cannot* reason means the run would not move as a circuit; a *will not*
    reason names a part of the circuit that will not happen (a re-listening, a sounding, a
    held window), while the rest runs.
    """
    circuit = getattr(options, "circuit", None)
    if circuit is None or not circuit.enabled:
        return {
            "contract": CONTRACT_READINESS,
            "status": "off",
            "cannot": [],
            "will_not": [],
            "stations": [],
        }
    cannot: list[str] = []
    will_not: list[str] = []
    decision = getattr(options, "decision", None)
    rules = ((policy or {}).get("rules") or {}) if isinstance(policy, dict) else {}
    rows = {r["id"]: r for r in (listing or {}).get("stations", [])}
    if not (decision and decision.enabled):
        cannot.append(
            "Decision routing is off: a circuit runs only in a routed loop. Turn on Decision routing."
        )
    elif decision.provider_id in (None, ""):
        cannot.append("Choose a router for the circuit's decisions.")
    if not circuit.stations:
        cannot.append("Choose at least one station.")
    allowed = set(getattr(decision, "allowed_actions", None) or [])
    if decision and decision.enabled and "switch_source" not in allowed:
        cannot.append(
            "The router may not switch sources, so the circuit cannot move between stations."
        )
    if rules:
        if not rules.get("autonomous"):
            cannot.append("Autonomy is off in the situated rules: the router may only stop.")
        if rules.get("continuation") == "never":
            cannot.append(
                "Continuation is off in the situated rules: the circuit cannot move to a new window."
            )
        if not rules.get("loop"):
            will_not.append("Loop is off in the situated rules: the circuit takes one step.")
    elif policy is None:
        will_not.append("The situated rules could not be read (Oída is not connected).")
    station_rows = []
    capturable = 0
    for key in circuit.stations:
        row = rows.get(key)
        if row is None:
            cannot.append(f"{key} is not a station Khipu offers.")
            station_rows.append({"id": key, "known": False})
            continue
        if not row["analysis"]:
            cannot.append(f"{row['name']}: {row['analysis_reason']}")
        if row["capture"] is False:
            will_not.append(
                f"{row['name']}: {row['capture_reason']} Its windows fail and it is cooled."
            )
        elif row["capture"]:
            capturable += 1
        station_rows.append(
            {
                "id": key,
                "known": True,
                "name": row["name"],
                "capture": row["capture"],
                "lease": row["lease"],
            }
        )
    if (
        circuit.stations
        and rows
        and capturable == 0
        and any(r.get("capture") is False for r in station_rows)
    ):
        cannot.append("No station of the circuit can be captured in this workspace.")
    unheld = [r["name"] for r in station_rows if r.get("known") and r.get("lease") is False]
    if unheld:
        will_not.append(
            "No window is held for "
            + ", ".join(unheld[:6])
            + (" and others" if len(unheld) > 6 else "")
            + ": a live window of those stations cannot be heard again."
        )
    source = getattr(options, "source", None)
    if source is not None and source.kind != "radio":
        will_not.append(
            "The run begins with a source that is not a live station: its first window is not held."
        )
    elif source is not None and circuit.stations and source.ref not in circuit.stations:
        will_not.append("The run's first station is not one of the circuit's stations.")
    limits = getattr(decision, "limits", None)
    if decision and decision.enabled:
        if (
            "relisten" not in allowed
            or (limits and limits.max_relistens == 0)
            or rules.get("relisten") == "never"
        ):
            will_not.append("Re-listening is not allowed, so a window is heard once.")
        if circuit.sounding and (
            "generate" not in allowed
            or (limits and limits.max_generations == 0)
            or (rules and (not rules.get("generate") or not rules.get("max_generations")))
        ):
            will_not.append(
                "Sounding is on, and generation is not allowed by the router or the situated rules."
            )
    if circuit.session_windows and rules and int(rules.get("max_steps") or 0) < 2:
        will_not.append("Each loop of the session takes one step.")
    return {
        "contract": CONTRACT_READINESS,
        "status": "refused" if cannot else ("limited" if will_not else "ready"),
        "cannot": cannot,
        "will_not": will_not,
        "stations": station_rows,
        "decider": {
            "provider_id": getattr(decision, "provider_id", None),
            "fallback_provider_id": getattr(decision, "fallback_provider_id", None)
            if getattr(decision, "fallback", None) == "provider"
            else None,
        },
        "session": {"windows": circuit.session_windows, "hours": circuit.session_hours},
    }


def move_view(move: dict, index: int) -> dict | None:
    """One move of a circuit, as History lists it; None for a move the circuit did not shape."""
    if not isinstance(move, dict):
        return None
    circuit = move.get("circuit") if isinstance(move.get("circuit"), dict) else None
    source = move.get("source") if isinstance(move.get("source"), dict) else {}
    action = move.get("action")
    if circuit is None and action not in {"review_generated"}:
        return None
    held = move.get("window_lease") if isinstance(move.get("window_lease"), dict) else None
    released = move.get("lease_released") if isinstance(move.get("lease_released"), dict) else None
    sounding = None
    if action == "generate":
        job = (move.get("jobs") or [{}])[0] if isinstance(move.get("jobs"), list) else {}
        sounding = {
            "model": _text(job.get("model"), 80),
            "sounds": [
                _text(s.get("title"), 160) for s in move.get("sounds") or [] if isinstance(s, dict)
            ],
        }
    return {
        "index": index,
        "at": move.get("at"),
        "action": action,
        "status": move.get("status"),
        "move": (circuit or {}).get("move")
        or ("hear_sounding" if action == "review_generated" else None),
        "layer": (circuit or {}).get("layer"),
        "depth": (circuit or {}).get("depth"),
        "ear": (circuit or {}).get("primary") or source.get("listening_mode"),
        "confidence": (circuit or {}).get("confidence"),
        "decider": (circuit or {}).get("decider"),
        "reasoning": _text((circuit or {}).get("reasoning")),
        "alternative_reading": _text((circuit or {}).get("alternative_reading")),
        "station": source.get("ref") if source.get("kind") == "radio" else None,
        "station_label": _text(source.get("label"), 200) if source.get("kind") == "radio" else None,
        "route": source.get("route_preset"),
        "listening_mode": source.get("listening_mode"),
        "model": source.get("model_id"),
        "held": bool(held),
        "released": _text((released or {}).get("reason"), 200),
        "record_id": move.get("record_id"),
        "from_record_id": move.get("from_record_id"),
        "sounding": sounding,
    }


def chain_circuit(chain: dict) -> dict | None:
    """What a chain kept of its circuit, or None for a chain no circuit shaped."""
    circuit = chain.get("circuit") if isinstance(chain.get("circuit"), dict) else None
    if circuit is None:
        return None
    moves = [
        m for m in (move_view(move, i) for i, move in enumerate(chain.get("moves") or [])) if m
    ]
    memory = circuit.get("memory") if isinstance(circuit.get("memory"), dict) else {}
    rules = circuit.get("rules") if isinstance(circuit.get("rules"), dict) else {}
    receipts = [r for r in circuit.get("lease_receipts") or [] if isinstance(r, dict)]
    failures = [f for f in circuit.get("station_failures") or [] if isinstance(f, dict)]
    counts: dict[str, int] = {}
    for move in moves:
        if move["move"]:
            counts[move["move"]] = counts.get(move["move"], 0) + 1
    return {
        "contract": CONTRACT_CHAIN,
        "chain_id": chain.get("id"),
        "status": chain.get("status"),
        "rules": {
            k: rules.get(k)
            for k in (
                "stations",
                "dwell_min",
                "dwell_max",
                "cooldown",
                "pattern",
                "max_depth",
                "sounding",
                "max_failures",
                "session_windows",
                "session_hours",
                "frame",
            )
            if k in rules
        },
        "score": rules.get("score") if isinstance(rules.get("score"), dict) else None,
        "memory": {
            "session_id": memory.get("session_id"),
            "revision": memory.get("revision"),
            "unsynced": memory.get("unsynced"),
            "listenings": memory.get("windows"),
            "windows": memory.get("live_windows"),
            "current_source": memory.get("current_source"),
        },
        "moves": moves,
        "counts": counts,
        "held_windows": [
            {
                "sha256": r.get("sha256"),
                "status": r.get("status"),
                "reason": _text(r.get("reason"), 200),
                "listenings": len(r.get("record_ids") or []),
                "audio_deleted": r.get("audio_deleted"),
                "ended_at": r.get("deleted_at"),
            }
            for r in receipts
        ],
        "station_failures": [
            {
                "station": f.get("source_key"),
                "at": f.get("at"),
                "error": _text(f.get("error"), 300),
                "cooled_until_window": f.get("cooled_until_window"),
                "in_a_row": f.get("failures_in_a_row"),
            }
            for f in failures
        ],
        "not_offered": [
            {"actions": n.get("actions"), "reason": _text(n.get("reason"), 300)}
            for n in circuit.get("not_offered") or []
            if isinstance(n, dict)
        ],
        "ended": {
            "step_bound": bool(circuit.get("step_bound_reached")),
            "session_bound": bool(circuit.get("session_bound_reached")),
            "reason": _text(chain.get("stopping_reason"), 300),
        },
        "session": chain.get("session") if isinstance(chain.get("session"), dict) else None,
    }
