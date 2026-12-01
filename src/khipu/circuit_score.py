"""A score for a circuit: a LISTENING.md whose policy block names the stations, the rules and the bounds.

The loom's sessions are set by a score whose policy digest is recorded at adoption; a session
then runs only while the score keeps that digest. This is the same for Khipu's circuits. The
file is prose (the orientation, read by people) with one fenced block:

    ```khipu-circuit-v1
    { "contract": "khipu/circuit-score/v1", "purpose": "local", "stations": [...], ... }
    ```

`compile_score` validates the block and answers three digests: the whole file, the orientation
and the policy (the validated block, canonical). `run_options` turns the score into the options
of a run; the circuit's rules carry the score's digests, so every chain says which score set it.
`check_sources` refuses a score over a station the registry does not allow for its purpose: for
publication, only admitted sources whose terms allow their accounts to be published.

Adopting a score is the operator's act and is recorded outside this module; nothing here adopts.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .circuit import StationRules

CONTRACT = "khipu/circuit-score/v1"
FENCE = re.compile(r"^```khipu-circuit-v1[ \t]*\n(.*?)\n```[ \t]*$", re.S | re.M)


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Listening(Closed):
    """How each window is first heard."""

    model_id: str = Field(default="instruct", min_length=1, max_length=255)
    route_preset: str = Field(default="basic", min_length=1, max_length=100)
    listening_mode: str | None = Field(default=None, min_length=1, max_length=100)
    seconds: float = Field(default=10.0, ge=1.0, le=30.0)
    max_new_tokens: int | None = Field(default=None, ge=16, le=4096)
    thinking_budget: int | None = Field(default=None, ge=0, le=4096)


class Rules(Closed):
    """The circuit's station rules; the same fields as a run's `circuit`, without the stations."""

    dwell_min: int = Field(default=2, ge=1, le=12)
    dwell_max: int = Field(default=4, ge=1, le=24)
    cooldown: int = Field(default=6, ge=0, le=64)
    pattern: Literal["least_recent", "round_robin", "novelty", "daylight"] = "least_recent"
    max_depth: int = Field(default=2, ge=0, le=4)
    frame: str | None = Field(default=None, pattern=r"^/[a-z][a-z-]{0,30}$")
    allow_speech_content: bool = False
    sounding: bool = True
    max_failures: int = Field(default=3, ge=1, le=12)


class Bounds(Closed):
    """What ends a loop and a session. A loop's time and operations are the workspace's own
    bounds and the run's; a score does not widen them."""

    max_steps: int = Field(default=12, ge=1, le=64)
    max_relistens: int = Field(default=4, ge=0, le=16)
    max_generations: int = Field(default=3, ge=0, le=16)
    session_windows: int = Field(default=0, ge=0, le=5000)
    session_hours: float = Field(default=0, ge=0, le=72)


class Decider(Closed):
    provider_id: str = Field(default="akouo", pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
    fallback_provider_id: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$"
    )
    allowed_actions: list[str] = Field(
        default_factory=lambda: ["stop", "relisten", "switch_source", "generate"],
        min_length=1,
        max_length=12,
    )


class MemoryRest(Closed):
    """When a session driven from outside Khipu rests for the computer's memory (the loom's
    supervisor reads it; Khipu does not act on it). Swap in use above `max_swap_mb`, or the
    kernel's memory pressure level above `max_pressure_level` (1 normal, 2 warning, 4 critical),
    and no listening is started until both are back under; a rest longer than `give_up_minutes`
    ends the session. The same fields as the loom's own scores."""

    max_swap_mb: int = Field(ge=0, le=262_144)
    max_pressure_level: Literal[1, 2] = 2
    give_up_minutes: int = Field(default=60, ge=1, le=720)


class CircuitScore(Closed):
    contract: Literal["khipu/circuit-score/v1"]
    title: str = Field(min_length=1, max_length=120)
    # local: analysis on this computer, nothing published. publication: the session's accounts
    # are meant to be published as text, so every station must be admitted for that.
    purpose: Literal["local", "publication"] = "local"
    stations: list[str] = Field(min_length=1, max_length=64)
    listening: Listening = Field(default_factory=Listening)
    rules: Rules = Field(default_factory=Rules)
    bounds: Bounds = Field(default_factory=Bounds)
    decider: Decider = Field(default_factory=Decider)
    memory_rest: MemoryRest | None = None

    @model_validator(mode="after")
    def coherent(self):
        if len(set(self.stations)) != len(self.stations):
            raise ValueError("a station is named twice")
        if self.rules.dwell_max < self.rules.dwell_min:
            raise ValueError("dwell_max must be at least dwell_min")
        if self.decider.fallback_provider_id == self.decider.provider_id:
            raise ValueError("the fallback decider is the decider")
        return self


class ScoreError(ValueError):
    pass


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def compile_score(path: Path | str) -> tuple[CircuitScore, str, dict]:
    """The score, its orientation, and its digests; `ScoreError` says what is wrong with the file."""
    return compile_text(Path(path).read_text(encoding="utf-8"))


def compile_text(raw: str) -> tuple[CircuitScore, str, dict]:
    """As `compile_score`, from the file's text (a score loaded in Khipu's interface)."""
    blocks = FENCE.findall(raw)
    if len(blocks) != 1:
        raise ScoreError("a circuit score has exactly one khipu-circuit-v1 block")
    try:
        score = CircuitScore.model_validate(json.loads(blocks[0]))
    except (ValueError, TypeError) as exc:
        raise ScoreError(f"the policy block is not a valid circuit score: {exc}") from exc
    orientation = FENCE.sub("", raw).strip()
    if not orientation:
        raise ScoreError(
            "a score says in words what the circuit attends to; this one has no orientation"
        )
    # Every field with its value, so a default written out and a default left out are one policy.
    # A score that names no memory rest keeps the digest it had before the field existed.
    value = score.model_dump(mode="json")
    if value.get("memory_rest") is None:
        value.pop("memory_rest", None)
    effective = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return (
        score,
        orientation,
        {
            "score_sha256": _sha(raw),
            "orientation_sha256": _sha(orientation),
            "policy_sha256": _sha(effective),
        },
    )


def check_sources(score: CircuitScore, registry=None) -> list:
    """The registry's sources for the score's stations, or `ScoreError` with the reason."""
    from . import source_registry

    try:
        if score.purpose == "publication":
            return source_registry.publishable(score.stations, registry)
        sources = [
            source_registry.require(station, "analysis", registry) for station in score.stations
        ]
        offered = {source.id for source in source_registry.khipu_catalogue(registry)}
        for source in sources:
            if source.id not in offered:
                # Its terms may allow analysis, but a run could not capture it: Khipu offers the
                # stations it has always listed and the admitted ones.
                raise ScoreError(
                    f"{source.name} is a candidate Khipu does not offer yet; admitting a source is the operator's."
                )
        return sources
    except source_registry.Refused as exc:
        raise ScoreError(str(exc)) from exc


def run_options(score: CircuitScore, digests: dict, *, registry=None) -> dict:
    """The options of a run this score sets (`RunOptions`): its first station, heard as the score
    says, a routed loop, and the circuit's rules carrying the score's digests."""
    sources = check_sources(score, registry)
    first = sources[0]
    listening = score.listening
    return {
        "source": {
            "kind": "radio",
            "ref": first.id,
            "label": first.name[:256],
            "model_id": listening.model_id,
            "route_preset": listening.route_preset,
            **({"listening_mode": listening.listening_mode} if listening.listening_mode else {}),
            "seconds": listening.seconds,
            "retain_library_audio": False,
            **(
                {"max_new_tokens": listening.max_new_tokens}
                if listening.max_new_tokens is not None
                else {}
            ),
            **(
                {"thinking_budget": listening.thinking_budget}
                if listening.thinking_budget is not None
                else {}
            ),
        },
        "memory": "record",
        "retention_mode": "do_not_preserve",
        "initiator_class": "deterministic_policy",
        "reasoning": False,
        "decision": {
            "enabled": True,
            "provider_id": score.decider.provider_id,
            "allowed_actions": list(score.decider.allowed_actions),
            **(
                {"fallback": "provider", "fallback_provider_id": score.decider.fallback_provider_id}
                if score.decider.fallback_provider_id
                else {}
            ),
            "limits": {
                "max_steps": score.bounds.max_steps,
                "max_relistens": score.bounds.max_relistens,
                "max_generations": score.bounds.max_generations,
            },
        },
        "circuit": {
            "enabled": True,
            "stations": [source.id for source in sources],
            **score.rules.model_dump(mode="json", exclude_none=True),
            "session_windows": score.bounds.session_windows,
            "session_hours": score.bounds.session_hours,
            "score": {"title": score.title, "purpose": score.purpose, **digests},
        },
    }


def as_station_rules(options: dict) -> StationRules:
    """The run's circuit as Khipu validates it (a check that `run_options` stays a valid run)."""
    return StationRules.model_validate(options["circuit"])
