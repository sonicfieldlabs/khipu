"""Listening circuits in Khipu: where a loop over live stations listens next, and its record.

A situated loop that routes its moves (``decision.enabled``) may also run a circuit, set in its
policy as ``circuit``. A circuit adds what a loop over radio needs and the record of what it did:

* station rules (``StationRules``): how long to stay at a station (dwell), how soon it may be
  heard again (cooldown) and in what pattern the next one is chosen. They bound the decider and
  never replace it;
* the moves a radio loop may make beside re-listening: a new fragment of the same station, or
  another admitted station, and a sounding with a generator chosen by purpose (music or sfx);
* the circuit context the decider reads (``CircuitContext`` in Oída's routing contract);
* the record of every move (``earworm/listening-circuit/v1``), declared with the listening it
  produced so Oída writes it on that record;
* the run's memory (``earworm/run-memory/v1``), folded window by window and kept in Akousmata,
  compare-and-set, so the next decision and later runs can recall it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CIRCUIT_CONTRACT = "earworm/listening-circuit/v1"
GENERATION_PURPOSES = ("music", "sfx")
#: How a producer's action maps onto a circuit move.
_MOVES = {
    "relisten": "relisten_same",
    "analyze": "analyze",
    "switch_source": "switch_source",
    "branch": "switch_source",
    "generate": "sound",
    "reason": "reason",
    "retrieve": "retrieve",
    "stop": "stop",
}
#: Decisions that move a circuit. A situated loop stops when no new relation appears within its
#: patience; a circuit's moves are its progress, and its own bounds (steps, time, operations,
#: depth, dwell) end it.
PROGRESS_ACTIONS = frozenset({"relisten", "switch_source", "branch", "generate"})
_LAYERS = {
    "relisten_same": "focused",
    "analyze": "focused",
    "sound": "sounding",
    "retrieve": "recall",
    "reason": "recall",
    "stop": "closing",
    "new_fragment": "general",
    "switch_source": "general",
}


class ScoreRef(BaseModel):
    """The score that set a circuit (a LISTENING.md compiled by `circuit_score`), by its digests."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    purpose: Literal["local", "publication"] = "local"
    score_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    orientation_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class StationRules(BaseModel):
    """Bounds on a loop over live stations; recorded with every move they shaped."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    dwell_min: int = Field(default=2, ge=1, le=12)
    dwell_max: int = Field(default=4, ge=1, le=24)
    cooldown: int = Field(default=6, ge=0, le=64)
    pattern: Literal["least_recent", "round_robin", "novelty", "daylight"] = "least_recent"
    max_depth: int = Field(default=2, ge=0, le=4)
    # An AKOÚŌ command that frames the task adds that command's full weight to the router; left
    # unset, the account alone routes, so what was heard (music, a soundscape) chooses the ear.
    frame: str | None = Field(default=None, pattern=r"^/[a-z][a-z-]{0,30}$")
    stations: list[str] = Field(default_factory=list, max_length=64)
    allow_speech_content: bool = False
    sounding: bool = True
    # A station whose capture fails is cooled and the circuit moves on; this many failures in a
    # row end the loop.
    max_failures: int = Field(default=3, ge=1, le=12)
    # A session: loops chained under one run memory until this many windows were heard, or this
    # many hours passed. 0 leaves the circuit one loop, as before.
    session_windows: int = Field(default=0, ge=0, le=5000)
    session_hours: float = Field(default=0, ge=0, le=72)
    # The score this circuit was set by, when it was set by one; recorded on every chain.
    score: ScoreRef | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.dwell_max < self.dwell_min:
            raise ValueError("dwell_max must be at least dwell_min")
        if len(set(self.stations)) != len(self.stations):
            raise ValueError("Duplicate station")
        return self

    def describe(self) -> str:
        return f"dwell {self.dwell_min}-{self.dwell_max}, cooldown {self.cooldown}, {self.pattern.replace('_', ' ')}"


def rules_from(policy: dict) -> StationRules:
    return StationRules.model_validate((policy or {}).get("circuit") or {})


def now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def station_state(memory: dict | None, source_key: str, rules: StationRules) -> dict:
    """Where the current stay stands: its dwell, and whether the rules say stay or move."""
    source = ((memory or {}).get("sources") or {}).get(source_key) or {}
    current = (memory or {}).get("current_source") == source_key
    dwell = int(source.get("dwell") or 0) if current else 0
    return {
        "dwell": dwell,
        "must_move": dwell >= rules.dwell_max,
        "prefer_stay": dwell < rules.dwell_min,
        "rule": f"dwell {dwell} of {rules.dwell_min}-{rules.dwell_max}",
    }


_CONFIDENCE = {"undetermined": 0, "low": 1, "medium": 2, "high": 3}


def novelty(entry: dict | None) -> tuple:
    """How much a station may still say that the run has not heard; smaller sorts first.

    A station never heard comes first. Then the one whose accounts repeat least (the share of
    its windows whose account repeated the one before, or was declined), then the one the
    router was least sure how to hear, then the one heard in fewest windows.
    """
    if not entry:
        return (0, 0.0, 0, 0)
    windows = max(1, int(entry.get("windows") or 0))
    said_little = (int(entry.get("repeated") or 0) + int(entry.get("declined") or 0)) / windows
    confidence = _CONFIDENCE.get(
        ((entry.get("last_route") or {}).get("confidence")) or "undetermined", 0
    )
    return (1, round(said_little, 3), confidence, windows)


def in_daylight(time_zone: str | None, at: datetime | None = None) -> bool | None:
    """Whether it is day where the station is (07:00 to 19:00 local); None when its zone is unknown."""
    if not time_zone:
        return None
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        local = (at or datetime.now(UTC)).astimezone(ZoneInfo(time_zone))
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return 7 <= local.hour < 19


def station_zones(stations: list[str]) -> dict[str, str | None]:
    """Each station's time zone, from the source registry."""
    from .source_registry import find

    zones = {}
    for key in stations:
        source = find(key)
        zones[key] = source.time_zone if source is not None else None
    return zones


def order_stations(
    memory: dict | None,
    stations: list[str],
    current: str | None,
    rules: StationRules,
    *,
    at: datetime | None = None,
    zones: dict[str, str | None] | None = None,
) -> list[str]:
    """The other stations in the order the pattern prefers; cooling ones last."""
    memory = memory or {}
    heard = memory.get("sources") or {}
    windows = int((memory.get("totals") or {}).get("windows") or 0)
    others = [s for s in stations if s != current]

    def since(key: str) -> int | None:
        entry = heard.get(key)
        return None if entry is None else windows - int(entry.get("last_window") or 0)

    def cooling(key: str) -> bool:
        gap = since(key)
        return gap is not None and gap < rules.cooldown

    if rules.pattern == "round_robin" and current in stations:
        start = stations.index(current) + 1
        ordered = stations[start:] + stations[:start]
        ordered = [s for s in ordered if s != current]
    elif rules.pattern == "novelty":
        ordered = sorted(others, key=lambda k: (*novelty(heard.get(k)), -(since(k) or 10**6)))
    elif rules.pattern == "daylight":
        # Where it is day first, then where the zone is not known, then where it is night; within
        # each, never heard first and then the longest unheard.
        zones = zones if zones is not None else station_zones(others)
        light = {True: 0, None: 1, False: 2}
        ordered = sorted(
            others,
            key=lambda k: (
                light[in_daylight(zones.get(k), at)],
                0 if since(k) is None else 1,
                -(since(k) or 0),
            ),
        )
    else:
        ordered = sorted(others, key=lambda k: (0 if since(k) is None else 1, -(since(k) or 0)))
    return [s for s in ordered if not cooling(s)] + [s for s in ordered if cooling(s)]


#: AKOÚŌ modes a listening circuit offers first, so the five a decider sees are the ones a radio
#: account usually calls for (the owner's list leads with agent-native and signal modes).
CIRCUIT_MODES = (
    "musical-aesthetic-listening",
    "ecological-posthuman-listening",
    "material-event-listening",
    "signal-inspection-listening",
    "acoulogical-object-listening",
)


def circuit_options(controls: dict | None) -> dict:
    """The owner's listening options with the circuit's modes first; nothing is added."""
    from copy import deepcopy

    value = deepcopy(controls or {})
    modes = list((value.get("controls") or {}).get("modes") or [])
    if modes:
        preferred = [m for m in CIRCUIT_MODES if m in modes]
        value["controls"]["modes"] = preferred + [m for m in modes if m not in preferred]
    return value


def used_counts(
    memory: dict | None, offered: list[dict], sounded: dict[str, int] | None = None
) -> dict[str, int]:
    """How many times this run has made each offered move, by candidate id.

    A re-listening counts the listenings the run's memory holds under its mode or route; a move
    to a station, the windows heard there; a sounding, the soundings of its purpose in this loop.
    """
    sources = (memory or {}).get("sources") or {}
    modes: dict[str, int] = {}
    for entry in sources.values():
        for name, count in (entry.get("modes") or {}).items():
            modes[name] = modes.get(name, 0) + int(count or 0)
    counts = {}
    for candidate in offered:
        arguments = candidate.get("arguments") or {}
        action = candidate.get("action")
        if action in {"relisten", "analyze"}:
            name = arguments.get("listening_mode") or arguments.get("route_preset")
            counts[candidate["id"]] = modes.get(name, 0) if name else 0
        elif action in {"continue", "switch_source"} and arguments.get("source_kind") == "radio":
            counts[candidate["id"]] = int(
                (sources.get(arguments.get("source_key")) or {}).get("windows") or 0
            )
        elif action == "generate":
            counts[candidate["id"]] = int(
                (sounded or {}).get(arguments.get("generation_purpose"), 0)
            )
    return {key: value for key, value in counts.items() if value}


def account_state(result: dict | None) -> tuple[str | None, bool]:
    """The account a listening gave, as a digest, and whether its owner declined it.

    Oída declines a caption its check finds unreadable and says so among the undetermined claims
    ("sanity"); the account it then reports is read from the signal alone. The digest lets the
    circuit see that a station said the same thing twice without keeping the words.
    """
    import hashlib

    raw = (result or {}).get("result") or {}
    if isinstance(raw.get("result"), dict):
        raw = raw["result"]
    event = raw.get("listening_event") or raw.get("event") or {}
    undetermined = (
        (event.get("claim_summary") or raw.get("claim_summary") or {}).get("undetermined")
    ) or []
    declined = any(
        "sanity" in str(claim.get("statement") or "").lower()
        for claim in undetermined
        if isinstance(claim, dict)
    )
    text = (
        str(
            (event.get("aggregate") or {}).get("short_summary")
            or raw.get("summary")
            or event.get("summary")
            or ""
        )
        .strip()
        .lower()
    )
    text = " ".join(text.split())
    return (hashlib.sha256(text.encode()).hexdigest() if text else None), declined


def radio_candidates(
    memory: dict | None,
    current: str,
    rules: StationRules,
    labels: dict[str, str] | None = None,
    *,
    limit: int = 3,
    cooled: frozenset[str] | set[str] = frozenset(),
) -> list[dict]:
    """A new window of the current station and up to `limit` others; a station in `cooled` (its
    capture failed a moment ago) is not offered."""
    labels = labels or {}
    # Khipu's decision vocabulary moves between sources with switch_source; a move to the same
    # station is a new fragment of it, and is recorded as one.
    found = (
        []
        if current in cooled
        else [
            {
                "id": "fragment",
                "action": "switch_source",
                "description": f"Hear a new window of {labels.get(current, current)}"[:240],
                "arguments": {"source_key": current, "source_kind": "radio"},
            }
        ]
    )
    others = [
        key for key in order_stations(memory, rules.stations, current, rules) if key not in cooled
    ]
    for index, key in enumerate(others[:limit]):
        found.append(
            {
                "id": f"station_{index}",
                "action": "switch_source",
                "description": f"Listen to {labels.get(key, key)}"[:240],
                "arguments": {"source_key": key, "source_kind": "radio"},
            }
        )
    return found


def generation_candidates(catalog: dict | None) -> list[dict]:
    """One sounding per purpose, with the smallest available generator that serves it."""
    found = []
    generators = [g for g in (catalog or {}).get("generators") or [] if g.get("available")]
    for purpose in GENERATION_PURPOSES:
        options = [g for g in generators if g.get("purpose") == purpose]
        options.sort(key=lambda g: {"small": 0, "cpu": 1, "medium": 2}.get(g.get("size"), 3))
        if options and options[0].get("size") != "cpu":
            g = options[0]
            found.append(
                {
                    "id": f"generate_{purpose}",
                    "action": "generate",
                    "description": f"Sound a response with {g.get('name') or g['id']}"[:240],
                    "arguments": {
                        "generation_model": g["id"],
                        "generation_purpose": purpose,
                        "generation_seconds": g.get("recommended_duration"),
                    },
                }
            )
    return found


#: Moves that hear a new live window; every other move hears what was already heard or made.
NEW_WINDOW_MOVES = frozenset({"new_fragment", "switch_source"})


def live_windows(memory: dict | None) -> int:
    """The windows a run heard for the first time.

    The run memory counts every listening as a window: a re-listening and a sounding heard back
    too, which is what dwell and cooldown are counted in. A session is bounded by the windows it
    heard anew, so its length does not depend on how often it stayed.
    """
    totals = (memory or {}).get("totals") or {}
    again = sum(
        int(count)
        for move, count in (totals.get("moves") or {}).items()
        if move not in NEW_WINDOW_MOVES
    )
    return max(0, int(totals.get("windows") or 0) - again)


def move_of(candidate: dict, current_key: str | None) -> str:
    action = candidate.get("action")
    if action in {"continue", "switch_source"}:
        key = (candidate.get("arguments") or {}).get("source_key")
        return "new_fragment" if key is not None and key == current_key else "switch_source"
    return _MOVES.get(action, "analyze")


def circuit_context(
    memory: dict | None,
    source_key: str,
    rules: StationRules,
    *,
    layer: str,
    depth: int,
    heard_modes: list[str],
    heard_listening_modes: list[str],
    declined: bool = False,
    repeated: bool = False,
    used: dict[str, int] | None = None,
) -> dict:
    state = station_state(memory, source_key, rules)
    return {
        # Stated only to an owner that takes it: how often this run made each offered move.
        **({"used": dict(list(used.items())[:64])} if used else {}),
        "source_key": source_key,
        "frame": rules.frame,
        "layer": layer
        if layer in {"general", "focused", "corrective", "sounding", "recall"}
        else "general",
        "depth": depth,
        "max_depth": rules.max_depth if rules.sounding else 0,
        "heard_modes": list(dict.fromkeys(heard_modes))[:17],
        "heard_listening_modes": list(dict.fromkeys(heard_listening_modes))[:8],
        "declined": declined,
        "repeated": repeated,
        "must_move": state["must_move"],
        "prefer_stay": state["prefer_stay"],
        "allow_speech_content": rules.allow_speech_content,
        "station_rule": f"{state['rule']}; {rules.describe()}",
    }


def circuit_step(
    decision: dict,
    offered: list[dict],
    *,
    current_key: str | None,
    from_akousma_id: str | None,
    depth: int,
    rules: StationRules,
    remaining: dict | None = None,
    step_id: str,
) -> dict:
    """The record of one executed move, for the listening it produces."""
    proposal = decision.get("proposal") or {}
    arguments = proposal.get("arguments") or {}
    chosen_id = proposal.get("candidate_id")
    chosen = next((c for c in offered if c.get("id") == chosen_id), None)
    move = move_of(chosen, current_key) if chosen else _MOVES.get(decision.get("action"), "stop")
    route = arguments.get("route") if isinstance(arguments.get("route"), dict) else None
    layer = (
        arguments.get("layer")
        if arguments.get("layer")
        in {"general", "focused", "corrective", "sounding", "recall", "closing"}
        else _LAYERS[move]
    )
    if move == "sound":
        layer = "sounding"
    elif layer == "sounding":
        layer = _LAYERS[move]
    if move == "stop":
        layer = "closing"
    provider = str(decision.get("provider_id") or "rules")
    kind = "router" if provider == "akouo" else "rules" if provider == "rules" else "reasoner"
    step = {
        "step_id": step_id,
        "at": now(),
        "move": move,
        "from_akousma_id": from_akousma_id,
        "from_listening_id": None,
        "to_listening_id": None,
        "to_akousma_id": None,
        "offered": [
            {
                "id": c["id"],
                "move": move_of(c, current_key),
                "action": c["action"],
                "label": (c.get("description") or c["id"])[:240],
            }
            for c in offered
        ][:24],
        "chosen": chosen_id if chosen else None,
        "decider": {
            "kind": kind,
            "provider": provider,
            "model": decision.get("model_id"),
            "fallback_from": decision.get("fallback_from"),
            "decision_ref": decision.get("id"),
            "rules_ref": "khipu/station-rules: " + rules.describe(),
        },
        "route": (
            {
                "primary": route.get("primary"),
                "secondary": route.get("secondary"),
                "corrective": route.get("corrective"),
                "confidence": route.get("confidence") or "undetermined",
                "heard_as": list(route.get("heard_as") or [])[:8],
                "router": route.get("router"),
            }
            if route and route.get("primary")
            else None
        ),
        "reasoning": (arguments.get("reasoning") or arguments.get("reason") or None),
        "alternative_reading": arguments.get("alternative_reading") or None,
        "layer": layer,
        "depth": depth,
        "bounds": {
            "remaining": {k: max(0, int(v)) for k, v in (remaining or {}).items()},
            "station_rule": rules.describe(),
            "max_depth": rules.max_depth,
        },
        "outcome": {"status": "executed", "reason": None},
    }
    if step["reasoning"]:
        step["reasoning"] = str(step["reasoning"])[:2000]
    if step["alternative_reading"]:
        step["alternative_reading"] = str(step["alternative_reading"])[:2000]
    return step


def declared_circuit(
    session_id: str,
    loop_id: str | None,
    source_key: str,
    steps: list[dict],
    window_index: int | None = None,
) -> dict:
    return {
        "contract": CIRCUIT_CONTRACT,
        "run": {
            "session_id": session_id,
            "loop_id": loop_id,
            "source_key": source_key,
            "window_index": window_index,
            "memory_ref": f"run:{session_id}",
        },
        "steps": steps,
    }


class RunMemory:
    """The run's memory, folded window by window and kept in Akousmata compare-and-set.

    If Akousmata is unavailable the memory keeps folding locally and says it is unsynced; a later
    successful write carries everything folded since.
    """

    def __init__(self, call, session_id: str, started_at: str | None = None):
        from akousma.listening_circuit import empty_run_memory

        self.call = call
        self.session_id = session_id
        self.synced_revision: int | None = None
        self.unsynced = False
        stored = None
        try:
            stored = (self.call("akousmata", "/api/runs/" + session_id) or {}).get("memory")
        except Exception:
            stored = None
        if stored:
            self.memory = stored
            self.synced_revision = stored["revision"]
        else:
            self.memory = empty_run_memory(session_id, started_at or now())

    def fold(
        self,
        *,
        source_key: str,
        akousma_id: str | None,
        circuit: dict | None,
        heard_as=(),
        modes=(),
        declined=False,
        repeated=False,
    ) -> dict:
        from akousma.listening_circuit import fold_run_memory

        self.memory = fold_run_memory(
            self.memory,
            at=now(),
            source_key=source_key,
            akousma_id=akousma_id,
            circuit=circuit,
            heard_as=list(heard_as),
            modes=list(modes),
            declined=declined,
            repeated=repeated,
        )
        self.keep()
        return self.memory

    def _put(self) -> bool:
        try:
            self.call(
                "akousmata",
                "/api/runs/" + self.session_id + "/memory",
                {"memory": self.memory, "expected_revision": self.synced_revision},
                method="PUT",
            )
        except Exception:
            return False
        self.synced_revision = self.memory["revision"]
        self.unsynced = False
        return True

    def _stored_revision(self) -> tuple[bool, int | None]:
        """Whether the store could be read, and the revision it holds (None: no memory stored)."""
        try:
            stored = (self.call("akousmata", "/api/runs/" + self.session_id) or {}).get("memory")
        except Exception as exc:
            if getattr(exc, "status_code", None) == 404:
                return True, None
            return False, None
        return True, (int(stored["revision"]) if stored else None)

    def keep(self) -> bool:
        if self._put():
            return True
        # The write was refused, or its answer was lost. A write that was stored without its
        # answer arriving leaves the store ahead of the revision this memory believes, and the
        # store's compare-and-set then refuses every later write. So read what is stored: if it
        # is this very memory the write landed; if it is another revision behind this one, that
        # revision is the one to build on, and the write is tried once more.
        known, stored = self._stored_revision()
        if known:
            if stored == self.memory["revision"]:
                self.synced_revision, self.unsynced = stored, False
                return True
            if stored != self.synced_revision and (
                stored is None or stored < self.memory["revision"]
            ):
                self.synced_revision = stored
                if self._put():
                    return True
        self.unsynced = True
        return False

    def view(self) -> dict:
        return {
            "session_id": self.session_id,
            "revision": self.memory["revision"],
            "unsynced": self.unsynced,
            "windows": self.memory["totals"]["windows"],
            "live_windows": live_windows(self.memory),
            "current_source": self.memory.get("current_source"),
        }
