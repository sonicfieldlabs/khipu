"""Control signals for bounded listening loops.

A modulation *source* produces a unipolar value in 0…1. A *route* maps one source onto one
*destination* — a field of the next step's `RunOptions`, or a gate that decides whether the loop
admits that step at all. Sampling happens at action boundaries only: a listening pipeline that has
started finishes with the options it started with. Nothing here calls an owner, captures audio or
edits an Auditum; it changes the options of the next admitted action and records what it changed.

Every evaluator is a pure function of its specification and the clock, so a run is reproducible
from its plan and seeds. The only outside reading is the Cosmoaudition observation, which the
engine receives through an injected reader and which carries its own staleness.
"""

from __future__ import annotations

import hashlib
import math
import random
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import modulation_expr as expressions

MAX_SOURCES = 8
MAX_ROUTES = 24
MAX_SEQUENCER_STEPS = 64
MAX_HISTORY = 60
#: Longest random/walk trajectory a single source will materialise.
MAX_EPOCHS = 20_000
#: Fallback cache for direct `random_value` calls (tests, fixture vectors). An
#: `Engine` passes its own, so concurrent agents never share a trajectory.
_TRAJECTORY_CACHE: dict[tuple, list[float]] = {}
_TRAJECTORY_LOCK = threading.Lock()

SPECIALIST_TASKS = ("tag_events", "track_beats", "transcribe")
ATTENTION_KEYS = ("follow_patterns", "seek_contrast", "trace_recurrence", "widen_field")

#: Numeric source parameters another source may drive, with their ranges.
#: Depth one only: a source that is itself modulated cannot modulate another.
PARAMETER_TABLE: dict[str, dict[str, tuple[float, float]]] = {
    "lfo": {
        "period_seconds": (0.25, 86400.0),
        "period_steps": (1.0, 64.0),
        "phase": (0.0, 1.0),
        "pulse_width": (0.05, 0.95),
    },
    "random": {
        "rate_every_steps": (1.0, 64.0),
        "rate_every_seconds": (0.25, 86400.0),
        "smoothing": (0.0, 0.99),
        "walk_step": (0.01, 0.5),
    },
    "sequencer": {"swing": (0.0, 0.5)},
    "cosmic": {"max_age_seconds": (1.0, 86400.0)},
    "agent": {"every_n_steps": (1.0, 8.0), "fallback": (0.0, 1.0)},
}
PARAMETER_INTEGERS = {"rate_every_steps", "every_n_steps"}
DYNAMIC_DESTINATION = re.compile(r"^modulation\.[A-Za-z0-9_-]{1,40}\.[a-z_]{1,40}$")


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _finite(value, fallback=0.0):
    return float(value) if isinstance(value, int | float) and math.isfinite(value) else fallback


def _seed_of(*parts) -> int:
    """A stable integer seed from arbitrary parts, so plans replay identically across processes."""
    digest = hashlib.sha256("\x00".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _deep_copy(value):
    if isinstance(value, dict):
        return {key: _deep_copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_deep_copy(item) for item in value]
    return value


# ---------------------------------------------------------------------------
# Source specifications


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    name: str = Field(default="", max_length=60)


class CosmicSource(_Spec):
    """A Cosmoaudition observation read as a control value. It is data, never sound."""

    type: Literal["cosmic"] = "cosmic"
    signal_id: str = Field(min_length=1, max_length=120)
    mode: Literal["live", "fixture"] = "live"
    field: Literal["normalized", "value"] = "normalized"
    range_min: float = 0.0
    range_max: float = 1.0
    hold_stale: bool = True
    max_age_seconds: float = Field(default=300.0, ge=1.0, le=86400.0)
    uncertainty_output: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def usable_range(self):
        if self.field == "value" and self.range_max <= self.range_min:
            raise ValueError("Give the observed range as min below max")
        return self


class LFOSource(_Spec):
    type: Literal["lfo"] = "lfo"
    waveform: Literal["sine", "triangle", "saw", "ramp_down", "square", "sample_hold"] = "sine"
    period_seconds: float | None = Field(default=60.0, ge=0.25, le=86400.0)
    period_steps: float | None = Field(default=None, ge=1.0, le=64.0)
    phase: float = Field(default=0.0, ge=0.0, le=1.0)
    pulse_width: float = Field(default=0.5, ge=0.05, le=0.95)
    seed: int = Field(default=0, ge=0, le=4294967294)

    @model_validator(mode="after")
    def one_clock(self):
        if (self.period_seconds is None) == (self.period_steps is None):
            raise ValueError("Choose a period in seconds or in steps, not both")
        return self


class RandomSource(_Spec):
    type: Literal["random"] = "random"
    distribution: Literal["uniform", "gaussian", "walk"] = "uniform"
    seed: int = Field(default=0, ge=0, le=4294967294)
    rate_every_steps: int | None = Field(default=1, ge=1, le=64)
    rate_every_seconds: float | None = Field(default=None, ge=0.25, le=86400.0)
    smoothing: float = Field(default=0.0, ge=0.0, le=0.99)
    walk_step: float = Field(default=0.1, ge=0.01, le=0.5)

    @model_validator(mode="after")
    def one_clock(self):
        if (self.rate_every_steps is None) == (self.rate_every_seconds is None):
            raise ValueError("Choose a rate in steps or in seconds, not both")
        return self


class SequencerSource(_Spec):
    """A drawn sequence of levels. With `once_hold` and linear interpolation it is an envelope."""

    type: Literal["sequencer"] = "sequencer"
    values: list[float] = Field(min_length=1, max_length=MAX_SEQUENCER_STEPS)
    step_length_steps: float | None = Field(default=1.0, ge=0.25, le=64.0)
    step_length_seconds: float | None = Field(default=None, ge=0.25, le=86400.0)
    loop: Literal["forward", "pingpong", "once_hold"] = "forward"
    interpolate: Literal["none", "linear", "smooth"] = "none"
    swing: float = Field(default=0.0, ge=0.0, le=0.5)

    @model_validator(mode="after")
    def one_clock_and_range(self):
        if (self.step_length_steps is None) == (self.step_length_seconds is None):
            raise ValueError("Choose a step length in steps or in seconds, not both")
        if any(not 0.0 <= value <= 1.0 for value in self.values):
            raise ValueError("Sequencer levels are between 0 and 1")
        return self


class AgentSource(_Spec):
    """A small deterministic modulator: an expression over the feedback dictionary.

    A model-backed kind was considered and retired. Its whole input was this numeric
    feedback dictionary and a static operator brief, so a language model would have
    mapped a handful of numbers to one number — losing reproducibility and spending
    plan budget for a decision an expression makes deterministically.
    """

    type: Literal["agent"] = "agent"
    kind: Literal["function"] = "function"
    expression: str = Field(default="", max_length=expressions.MAX_CHARACTERS)
    every_n_steps: int = Field(default=1, ge=1, le=8)
    #: Held when an expression cannot be evaluated for these inputs.
    fallback: float = Field(default=0.5, ge=0.0, le=1.0)

    @model_validator(mode="before")
    @classmethod
    def retired_kinds(cls, data):
        # A stored plan from before the retirement gets a sentence it can act on
        # rather than a bare enum error.
        if isinstance(data, dict) and data.get("kind") == "llm":
            raise ValueError("The llm modulator was retired; write a function expression instead")
        return data

    @model_validator(mode="after")
    def usable(self):
        expressions.parse(self.expression)
        return self


SourceSpec = Annotated[
    CosmicSource | LFOSource | RandomSource | SequencerSource | AgentSource,
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# Destinations


@dataclass(frozen=True)
class Destination:
    id: str
    shape: Literal["number", "choice", "switch", "gate", "text"]
    group: str
    label: str
    minimum: float = 0.0
    maximum: float = 1.0
    step: float | None = None
    integer: bool = False
    requires: str | None = None
    path: tuple[str, ...] = ()

    def as_dict(self):
        value = {
            "id": self.id,
            "shape": self.shape,
            "group": self.group,
            "label": self.label,
            "requires": self.requires,
        }
        if self.shape == "number":
            value |= {"min": self.minimum, "max": self.maximum, "integer": self.integer}
            if self.step is not None:
                value["step"] = self.step
        return value


def _destinations() -> dict[str, Destination]:
    made = [
        Destination("program.trigger", "gate", "Program", "Admit the next step"),
        Destination("program.stop", "gate", "Program", "Stop the program"),
        Destination("program.skip_step", "gate", "Program", "Skip this step"),
        Destination(
            "program.interval_seconds", "number", "Program", "Wait before the step", 0, 3600, 1
        ),
        Destination(
            "discovery.count",
            "number",
            "Discovery",
            "Candidates per cycle",
            1,
            20,
            1,
            path=("count",),
        ),
        Destination(
            "discovery.auto_listen", "switch", "Discovery", "Auto-listen", path=("auto_listen",)
        ),
        Destination("discovery.direction", "text", "Discovery", "Direction", path=("direction",)),
        Destination("source.ref", "choice", "Source", "Signal", path=("source", "ref")),
        Destination(
            "listening.route_preset",
            "choice",
            "Listening",
            "Listening route",
            path=("source", "route_preset"),
        ),
        Destination(
            "listening.listening_mode",
            "choice",
            "Listening",
            "AKOÚŌ modality",
            path=("source", "listening_mode"),
        ),
        Destination(
            "listening.model_id",
            "choice",
            "Listening",
            "Audio model",
            path=("source", "model_id"),
        ),
        Destination(
            "listening.seconds",
            "number",
            "Listening",
            "Window (seconds)",
            1,
            60,
            0.5,
            path=("source", "seconds"),
        ),
        Destination(
            "acoustics.mode",
            "choice",
            "Acoustics",
            "Requested aperture mode",
            path=("aperture", "mode"),
        ),
        Destination(
            "discovery.seconds",
            "number",
            "Discovery",
            "Listening window (seconds)",
            1,
            60,
            0.5,
            path=("seconds",),
        ),
        Destination(
            "listening.start_seconds",
            "number",
            "Listening",
            "Clip start (seconds)",
            0,
            86400,
            0.1,
            path=("source", "start_seconds"),
        ),
        Destination("reasoning.enabled", "switch", "Reasoning", "Reasoning", path=("reasoning",)),
        Destination(
            "generation.enabled", "switch", "Generation", "Generation", requires="generation"
        ),
        Destination(
            "generation.duration",
            "number",
            "Generation",
            "Duration (seconds)",
            0.1,
            380,
            0.1,
            requires="generation",
            path=("duration",),
        ),
        Destination(
            "generation.mutation",
            "number",
            "Generation",
            "Mutation",
            0,
            1,
            0.01,
            requires="generation",
            path=("mutation",),
        ),
        Destination(
            "generation.guidance",
            "number",
            "Generation",
            "Guidance",
            0,
            25,
            0.1,
            requires="generation",
            path=("generation_guidance",),
        ),
        Destination(
            "generation.steps",
            "number",
            "Generation",
            "Steps",
            1,
            250,
            1,
            integer=True,
            requires="generation",
            path=("generation_steps",),
        ),
        Destination(
            "generation.seed",
            "number",
            "Generation",
            "Seed",
            -1,
            4294967294,
            1,
            integer=True,
            requires="generation",
            path=("generation_seed",),
        ),
        Destination(
            "generation.direction",
            "text",
            "Generation",
            "Direction",
            requires="generation",
            path=("direction",),
        ),
    ]
    made += [
        Destination(
            f"listening.specialist.{task}",
            "switch",
            "Listening",
            task.replace("_", " ").capitalize(),
        )
        for task in SPECIALIST_TASKS
    ]
    made += [
        Destination(f"attention.{key}", "switch", "Attention", key.replace("_", " ").capitalize())
        for key in ATTENTION_KEYS
    ]
    return {item.id: item for item in made}


DESTINATIONS = _destinations()


def catalog(options=None):
    """Destination descriptors for the UI. `options` supplies plan-dependent choice lists."""
    lists = options or {}
    entries = []
    for destination in DESTINATIONS.values():
        entry = destination.as_dict()
        if destination.shape in ("choice", "text"):
            entry["options"] = list(lists.get(destination.id, []))
        entries.append(entry)
    return {
        "contract": "listeningstackweb/modulation-catalog/v1",
        "destinations": entries,
        "parameters": {
            source_type: {param: [low, high] for param, (low, high) in table.items()}
            for source_type, table in PARAMETER_TABLE.items()
        },
    }


# ---------------------------------------------------------------------------
# Routes and the modulation attached to a plan


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    source_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    destination: str = Field(min_length=1, max_length=80)
    amount: float = Field(default=1.0, ge=-2.0, le=2.0)
    offset: float = Field(default=0.0, ge=-1.0, le=1.0)
    curve: str = "lin"
    slew_seconds: float = Field(default=0.0, ge=0.0, le=600.0)
    mode: Literal["set", "add", "multiply"] = "set"
    gate: float = Field(default=0.5, ge=0.0, le=1.0)
    edge: Literal["level", "rising", "falling", "both"] = "level"
    hold_samples: int = Field(default=1, ge=1, le=32)
    combine: Literal["sum", "last"] = "sum"
    options: list[str] | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def compatible(self):
        if self.destination in DESTINATIONS:
            shape = DESTINATIONS[self.destination].shape
        elif DYNAMIC_DESTINATION.match(self.destination):
            shape = "number"
        else:
            raise ValueError(f"Unknown modulation destination “{self.destination}”")
        if self.curve.startswith("steps:"):
            try:
                levels = int(self.curve.split(":", 1)[1])
            except ValueError as exc:
                raise ValueError("Step curves are written steps:N") from exc
            if not 2 <= levels <= 16:
                raise ValueError("Step curves use 2 to 16 levels")
        elif self.curve not in ("lin", "exp", "log"):
            raise ValueError("Curve is lin, exp, log or steps:N")
        if shape in ("choice", "text"):
            if not self.options:
                raise ValueError(f"“{self.destination}” needs an ordered list of options")
            if len(set(self.options)) != len(self.options):
                raise ValueError("Route options must be distinct")
        elif self.options:
            raise ValueError(f"“{self.destination}” takes no option list")
        if shape != "number" and self.mode != "set":
            raise ValueError("Add and multiply apply to numeric destinations only")
        return self


class Clock(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    heartbeat_seconds: float = Field(default=1.0, ge=0.25, le=10.0)
    start_phase_reset: bool = True


class Modulation(BaseModel):
    """Attaches to a `Plan`. Empty and disabled by default; adopted, never imposed."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    enabled: bool = False
    clock: Clock = Field(default_factory=Clock)
    sources: list[SourceSpec] = Field(default_factory=list, max_length=MAX_SOURCES)
    routes: list[Route] = Field(default_factory=list, max_length=MAX_ROUTES)
    notes: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def coherent(self):
        ids = [source.id for source in self.sources]
        if len(set(ids)) != len(ids):
            raise ValueError("Source ids must be distinct")
        route_ids = [route.id for route in self.routes]
        if len(set(route_ids)) != len(route_ids):
            raise ValueError("Route ids must be distinct")
        for route in self.routes:
            if route.source_id not in ids:
                raise ValueError(f"Route “{route.id}” has no source “{route.source_id}”")
        # Parameter destinations: a source may drive another source's numeric
        # parameter, depth one only — a modulated source cannot modulate another,
        # which also makes cycles impossible by construction.
        modulated_targets: set[str] = set()
        for route in self.routes:
            if not route.destination.startswith("modulation."):
                continue
            parts = route.destination.split(".")
            target_id, param = parts[1], parts[2]
            target = next((s for s in self.sources if s.id == target_id), None)
            if target is None:
                raise ValueError(f"Route “{route.id}” names no source “{target_id}”")
            if param not in PARAMETER_TABLE.get(target.type, {}):
                raise ValueError(f"“{target_id}” has no modulatable parameter “{param}”")
            declared = getattr(target, param, None)
            if not isinstance(declared, (int, float)) or isinstance(declared, bool):
                raise ValueError(f"“{target_id}” does not currently use “{param}”")
            modulated_targets.add(target_id)
        for source in self.sources:
            if source.id in modulated_targets and any(
                r.source_id == source.id and r.destination.startswith("modulation.")
                for r in self.routes
            ):
                raise ValueError(
                    f"“{source.id}” is modulated itself and cannot modulate another source"
                )
        # An agent may only read sources declared before it. That keeps evaluation order
        # meaningful and makes feedback cycles impossible without walking a graph.
        for index, source in enumerate(self.sources):
            if not isinstance(source, AgentSource) or source.kind != "function":
                continue
            earlier = set(ids[:index])
            for name in expressions.names(source.expression):
                if name.startswith("src:") and name[4:] not in earlier:
                    raise ValueError(
                        f"“{source.id}” reads “{name[4:]}”, which is not declared before it"
                    )
        return self


# ---------------------------------------------------------------------------
# Evaluators — pure functions of a specification and the clock


def parameter_destination(spec, param: str) -> Destination:
    """The numeric descriptor for one source parameter, for mapping and quantising."""
    low, high = PARAMETER_TABLE[spec.type][param]
    return Destination(
        f"modulation.{spec.id}.{param}",
        "number",
        "Modulation",
        f"{spec.id} · {param.replace('_', ' ')}",
        low,
        high,
        integer=param in PARAMETER_INTEGERS,
    )


def lfo_value(spec: LFOSource, seconds: float, steps: float) -> tuple[float, str]:
    period = spec.period_seconds if spec.period_seconds is not None else spec.period_steps
    clock = seconds if spec.period_seconds is not None else steps
    position = clock / period + spec.phase
    phase = position % 1.0
    if spec.waveform == "sine":
        value = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    elif spec.waveform == "triangle":
        value = 2 * phase if phase < 0.5 else 2 - 2 * phase
    elif spec.waveform == "saw":
        value = phase
    elif spec.waveform == "ramp_down":
        value = 1.0 - phase
    elif spec.waveform == "square":
        value = 1.0 if phase < spec.pulse_width else 0.0
    else:  # sample_hold draws one seeded value per period
        value = random.Random(_seed_of(spec.seed, spec.id, math.floor(position))).random()
    unit = "s" if spec.period_seconds is not None else " steps"
    return clamp(value), f"{spec.waveform} · period {period:g}{unit} · phase {phase:.3f}"


def _trajectory(spec: RandomSource, epoch: int, cache=None) -> list[float]:
    """Lazily materialise a seeded trajectory; walks and smoothing need their own history."""
    key = (spec.id, spec.seed, spec.distribution, spec.smoothing, spec.walk_step)
    if cache is None:
        with _TRAJECTORY_LOCK:
            return list(_trajectory(spec, epoch, _TRAJECTORY_CACHE))
    values = cache.get(key)
    if values is None:
        if len(cache) >= 64:
            cache.pop(next(iter(cache)))
        values = cache[key] = []
    while len(values) <= epoch:
        index = len(values)
        rng = random.Random(_seed_of(spec.seed, spec.id, index))
        previous = values[-1] if values else 0.5
        if spec.distribution == "walk":
            raw = clamp(previous + (rng.random() * 2 - 1) * spec.walk_step)
        elif spec.distribution == "gaussian":
            raw = clamp(rng.gauss(0.5, 0.2))
        else:
            raw = rng.random()
        values.append(clamp(previous * spec.smoothing + raw * (1 - spec.smoothing)))
    return values


def random_value(spec: RandomSource, seconds: float, steps: float, cache=None) -> tuple[float, str]:
    if spec.rate_every_steps is not None:
        epoch = int(max(0.0, steps) // spec.rate_every_steps)
        rate = f"every {spec.rate_every_steps} step(s)"
    else:
        epoch = int(max(0.0, seconds) // spec.rate_every_seconds)
        rate = f"every {spec.rate_every_seconds:g}s"
    epoch = min(epoch, MAX_EPOCHS)
    if spec.distribution != "walk" and spec.smoothing == 0.0:
        rng = random.Random(_seed_of(spec.seed, spec.id, epoch))
        value = rng.random() if spec.distribution == "uniform" else clamp(rng.gauss(0.5, 0.2))
    else:
        value = _trajectory(spec, epoch, cache)[epoch]
    return clamp(value), f"{spec.distribution} · {rate} · seed {spec.seed} · draw {epoch}"


def _pingpong(index: int, count: int) -> int:
    if count == 1:
        return 0
    period = 2 * count - 2
    position = index % period
    return position if position < count else period - position


def sequencer_position(spec: SequencerSource, seconds: float, steps: float):
    """Returns (index, next_index, fraction) at this position, honouring loop mode and swing."""
    in_steps = spec.step_length_steps is not None
    length = spec.step_length_steps if in_steps else spec.step_length_seconds
    position = max(0.0, steps if in_steps else seconds) / length
    if spec.swing > 0 and in_steps:
        pair, local = divmod(position, 2.0)
        first = 1.0 + spec.swing
        if local < first:
            position = pair * 2 + local / first
        else:
            position = pair * 2 + 1 + (local - first) / (1.0 - spec.swing)
    ordinal = math.floor(position)
    fraction = position - ordinal
    count = len(spec.values)
    if spec.loop == "once_hold":
        index = min(ordinal, count - 1)
        following = min(index + 1, count - 1)
        if ordinal >= count - 1:
            fraction = 0.0
    elif spec.loop == "pingpong":
        index = _pingpong(ordinal, count)
        following = _pingpong(ordinal + 1, count)
    else:
        index = ordinal % count
        following = (ordinal + 1) % count
    return index, following, fraction


def sequencer_value(spec: SequencerSource, seconds: float, steps: float) -> tuple[float, str]:
    index, following, fraction = sequencer_position(spec, seconds, steps)
    value = spec.values[index]
    if spec.interpolate != "none" and following != index:
        weight = (
            fraction * fraction * (3 - 2 * fraction) if spec.interpolate == "smooth" else fraction
        )
        value = value + (spec.values[following] - value) * weight
    unit = "steps" if spec.step_length_steps is not None else "s"
    return (
        clamp(value),
        f"{spec.loop} · step {index + 1}/{len(spec.values)} · {spec.interpolate} · length in {unit}",
    )


def observed_at(stamp) -> float | None:
    """Seconds since the epoch for an observation stamp.

    Cosmoaudition stamps `ObservedSignal.timestamp` as an ISO-8601 string; tests and
    other producers may use a number. An unreadable stamp yields no age rather than
    a false one, because a wrong age would silently mark a fresh reading stale.
    """
    if isinstance(stamp, bool):
        return None
    if isinstance(stamp, int | float):
        return float(stamp) if math.isfinite(stamp) else None
    if not isinstance(stamp, str) or not stamp.strip():
        return None
    try:
        moment = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


class CosmicResult(tuple):
    """Result of evaluating a cosmic observation.

    Inherits from tuple (value, stale, basis) for backwards compatibility with
    callers unpacking 3 elements, while providing explicit attributes:
    status: "applied" | "held" | "skipped" | "uncertainty" | "refused"
    raw_input: float | None
    reason: str
    """

    value: float | None
    stale: bool
    basis: str
    status: str
    raw_input: float | None
    reason: str

    def __new__(
        cls,
        value: float | None,
        stale: bool,
        basis: str,
        status: Literal["applied", "held", "skipped", "uncertainty", "refused"] = "applied",
        raw_input: float | None = None,
        reason: str = "mapped",
    ):
        obj = super().__new__(cls, (value, stale, basis))
        obj.value = value
        obj.stale = stale
        obj.basis = basis
        obj.status = status
        obj.raw_input = raw_input
        obj.reason = reason
        return obj


def cosmic_value(spec: CosmicSource, observation, now=None, previous=None):
    """Returns CosmicResult (value, stale, basis) with status and raw_input attributes."""
    if not isinstance(observation, dict):
        if spec.hold_stale and previous is not None:
            held = clamp(previous)
            basis = f"{spec.signal_id} · held from previous reading · no reading retained · stale"
            return CosmicResult(
                held, True, basis, status="held", raw_input=None, reason="missing-signal"
            )
        if spec.uncertainty_output is not None:
            unc = clamp(spec.uncertainty_output)
            basis = f"{spec.signal_id} · uncertainty output {unc:.3f} · no reading retained · stale"
            return CosmicResult(
                unc, True, basis, status="uncertainty", raw_input=None, reason="missing-signal"
            )
        basis = f"{spec.signal_id} · no reading retained · skipped"
        return CosmicResult(
            None, True, basis, status="skipped", raw_input=None, reason="missing-signal"
        )

    raw = observation.get("normalized" if spec.field == "normalized" else "value")
    usable = isinstance(raw, int | float) and not isinstance(raw, bool) and math.isfinite(raw)
    if not usable:
        if spec.hold_stale and previous is not None:
            held = clamp(previous)
            basis = f"{spec.signal_id} · held from previous reading · no measurement in this snapshot · stale"
            return CosmicResult(
                held, True, basis, status="held", raw_input=None, reason="missing-value"
            )
        if spec.uncertainty_output is not None:
            unc = clamp(spec.uncertainty_output)
            basis = f"{spec.signal_id} · uncertainty output {unc:.3f} · no measurement in this snapshot · stale"
            return CosmicResult(
                unc, True, basis, status="uncertainty", raw_input=None, reason="missing-value"
            )
        basis = f"{spec.signal_id} · no measurement in this snapshot · skipped"
        return CosmicResult(
            None, True, basis, status="skipped", raw_input=None, reason="missing-value"
        )

    raw_input = float(raw)
    invalid = False
    stale = observation.get("confidence") == "stale"
    notes = []
    reason = "stale-input" if stale else "mapped"
    if stale:
        notes.append("confidence stale")
    withheld = observation.get("_held_seconds")
    if isinstance(withheld, int | float) and math.isfinite(withheld):
        stale = True
        reason = "stale-input"
        notes.append(f"held from {float(withheld):.0f}s ago · owner unreachable")
    age = None
    moment = observed_at(observation.get("timestamp"))
    if now is not None and moment is not None:
        age = float(now) - moment
        limit = spec.max_age_seconds
        declared = observation.get("staleAfterSeconds")
        if isinstance(declared, int | float) and not isinstance(declared, bool) and declared > 0:
            limit = min(limit, float(declared))
        if age > limit:
            stale = True
            reason = "stale-input"
            notes.append(f"older than {limit:g}s")
        elif age < -30.0:
            stale = True
            reason = "invalid-input"
            invalid = True
            notes.append("future timestamp")

    if spec.field == "normalized":
        cand_val = clamp(raw_input)
    else:
        cand_val = clamp((raw_input - spec.range_min) / (spec.range_max - spec.range_min))

    if not stale:
        value = cand_val
        status = "applied"
        reason = "mapped"
    else:
        if spec.hold_stale:
            if previous is not None:
                value = clamp(previous)
                status = "held"
                reason = "invalid-input" if invalid else "stale-input"
                notes.append(f"holding previous output ({value:.3f})")
            elif spec.uncertainty_output is not None:
                value = clamp(spec.uncertainty_output)
                status = "uncertainty"
                reason = "invalid-input" if invalid else "stale-input"
                notes.append(f"uncertainty output ({value:.3f})")
            else:
                value = None
                status = "skipped"
                reason = "invalid-input" if invalid else "stale-input"
                notes.append("no previous output to hold · skipped")
        else:
            if spec.uncertainty_output is not None:
                value = clamp(spec.uncertainty_output)
                status = "uncertainty"
                reason = "invalid-input" if invalid else "stale-input"
                notes.append(f"uncertainty output ({value:.3f})")
            else:
                value = None
                status = "refused"
                reason = "invalid-input" if invalid else "stale-input"
                notes.append("stale reading refused under fresh policy")

    unit = observation.get("unit") or ""
    detail = (
        f"{raw_input:g}{(' ' + unit) if unit else ''}"
        if spec.field == "value"
        else f"{cand_val:.3f}"
    )
    basis = f"{spec.signal_id} · {spec.mode} observation · {detail}"
    if age is not None:
        basis += f" · {age:.0f}s old"
    for note in notes:
        basis += " · " + note
    if stale and "stale" not in basis:
        basis += " · stale"
    if status not in ("applied", "held"):
        basis += f" · {status}"
    return CosmicResult(value, stale, basis, status=status, raw_input=raw_input, reason=reason)


# ---------------------------------------------------------------------------
# Mapping


def curve_value(curve: str, value: float) -> float:
    if curve == "exp":
        return value * value
    if curve == "log":
        return math.sqrt(max(0.0, value))
    if curve.startswith("steps:"):
        levels = int(curve.split(":", 1)[1])
        return clamp(math.floor(clamp(value) * levels) / (levels - 1))
    return value


def slew_value(previous, target: float, dt: float, seconds: float) -> float:
    """One-pole smoothing toward the target; `seconds` closes about 63% of the gap."""
    if previous is None or seconds <= 0 or dt <= 0:
        return target
    return previous + (target - previous) * (1.0 - math.exp(-dt / seconds))


def map_value(route: Route, value: float, destination: Destination, base=None):
    """Map one source value onto one destination. Numbers return a *delta* from `base`."""
    signal = curve_value(route.curve, clamp(value)) * route.amount + route.offset
    if destination.shape == "number":
        span = destination.maximum - destination.minimum
        if route.mode == "add":
            return signal * span
        if route.mode == "multiply":
            return _finite(base) * signal - _finite(base)
        return destination.minimum + clamp(signal) * span - _finite(base)
    if destination.shape in ("choice", "text"):
        options = route.options or []
        if not options:
            return None
        return options[min(len(options) - 1, max(0, math.floor(clamp(signal) * len(options))))]
    return clamp(signal) >= route.gate


def quantize(destination: Destination, value: float):
    value = clamp(value, destination.minimum, destination.maximum)
    if destination.integer:
        return int(round(value))
    if destination.step:
        stepped = round(value / destination.step) * destination.step
        return round(clamp(stepped, destination.minimum, destination.maximum), 6)
    return round(value, 6)


def _read(data: dict, destination: Destination):
    if not destination.path:
        return None
    node = data
    for key in destination.path[:-1]:
        node = node.get(key) or {}
    return node.get(destination.path[-1])


def _write(data: dict, destination: Destination, value):
    node = data
    for key in destination.path[:-1]:
        if node.get(key) is None:
            node[key] = {}
        node = node.setdefault(key, {})
    node[destination.path[-1]] = value
    if destination.id == "acoustics.mode":
        from .acoustics import Aperture

        data["aperture"] = Aperture.model_validate(data["aperture"]).model_dump()
        if "source" in data:
            data["source"]["aperture"] = data["aperture"]


def _attention_of(data: dict, plan_attention=None) -> dict:
    current = data.get("attention") or plan_attention or {}
    return {key: bool(current.get(key, False)) for key in ATTENTION_KEYS}


@dataclass
class Change:
    """One concrete edit to a step's options, with the value it replaced."""

    destination: str
    before: object
    after: object
    kind: str = "field"  # field | task | attention | generation_mode
    detail: str = ""
    label: str | None = None
    routes: list[str] = field(default_factory=list)

    def as_dict(self):
        return {
            "destination": self.destination,
            "from": self.before,
            "to": self.after,
            "routes": list(self.routes),
        }


def feedback(program=None, budget=None, last_run=None, extra=None) -> dict:
    """The read-only inputs a function modulator may use. Missing evidence reads as zero."""
    program, budget, last, extra = program or {}, budget or {}, last_run or {}, extra or {}
    limits = budget.get("limits") or {}
    plan = program.get("plan") or {}
    return {
        "t": _finite(budget.get("elapsed_seconds")),
        "cycle": _finite(program.get("cycle")),
        "step": _finite(program.get("step")),
        "cycles": _finite(plan.get("cycles"), 1.0),
        "steps": _finite(len(plan.get("steps") or []) or 1),
        "stagnant_cycles": _finite(extra.get("stagnant_cycles")),
        "budget.used": _finite(budget.get("operations_used")),
        "budget.max": _finite(limits.get("max_operations"), 1.0),
        "budget.elapsed": _finite(budget.get("elapsed_seconds")),
        "budget.window": _finite(limits.get("time_seconds"), 1.0),
        "relations.total": _finite(program.get("relation_count")),
        "relations.new_last_step": _finite(extra.get("relations_new_last_step")),
        # How long the last run took, supplied by the coordinator. It is deliberately
        # not `options.duration`, which is the *generation* length.
        "last.duration_seconds": _finite(extra.get("last_duration_seconds")),
        "last.listening_count": _finite(extra.get("last_listening_count")),
        "last.absences": _finite(extra.get("last_absences")),
        "last.record_age_seconds": _finite(extra.get("last_record_age_seconds")),
        "last.status_ok": 1.0 if last.get("status") == "complete" else 0.0,
    }


class Engine:
    """Samples one program's sources and applies their routes to each step's options.

    The engine holds only per-route smoothing and edge state; every value it produces can be
    recomputed from the specification, the clock and the seeds.
    """

    def __init__(
        self,
        modulation: Modulation,
        program_id="",
        cosmic_reader=None,
        steps_per_cycle=1,
        clock=time.time,
    ):
        self.modulation = modulation or Modulation()
        self.program_id = program_id
        self.cosmic_reader = cosmic_reader
        self.steps_per_cycle = max(1, int(steps_per_cycle or 1))
        # Wall clock, injected for tests. Cosmoaudition stamps its observations in
        # wall time, so staleness cannot be judged from the budget's elapsed seconds.
        self.clock = clock
        #: Seeded random trajectories for this engine only.
        self._trajectories: dict[tuple, list[float]] = {}
        self.history: list[dict] = []
        self.last: list[dict] = []
        self.last_applied: list[dict] = []
        self.last_skipped: list[dict] = []
        self.last_parameter_changes: list[dict] = []
        self._overrides: dict[str, dict[str, float]] = {}
        self._previous: dict[str, float] = {}
        self._slew: dict[str, tuple[float, float]] = {}
        self._levels: dict[str, bool] = {}
        #: Edge gates that have fired and are waiting for their level to hold.
        self._armed: dict[str, bool | None] = {}
        self._held: dict[str, int] = {}
        self._agent_values: dict[str, float] = {}

    @property
    def active(self) -> bool:
        return bool(self.modulation.enabled and self.modulation.routes)

    def step_ordinal(self, cycle: int, step: int) -> float:
        """The steps clock: an ordinal count of admitted steps across cycles."""
        return float(cycle) * self.steps_per_cycle + float(step)

    # -- sampling ---------------------------------------------------------
    def sample(self, seconds: float, cycle=0, step=0, inputs=None, observations=None):
        """Evaluate every source once, in declared order, and retain the values.

        Routes onto `modulation.<source>.<param>` adjust another source's
        parameter; a target declared *after* its modulator sees the change in
        the same sample, one declared before it sees it on the next sample.
        Overrides persist between samples and are recorded as receipts.
        """
        steps = self.step_ordinal(cycle, step)
        parameter_routes: dict[str, list[Route]] = {}
        for route in self.modulation.routes:
            if route.destination.startswith("modulation."):
                parameter_routes.setdefault(route.source_id, []).append(route)
        current: dict[str, float] = {}
        samples: list[dict] = []
        changes: list[dict] = []
        for spec in self.modulation.sources:
            stale = False
            decision = None
            status = "applied"
            raw_input = None
            overrides = self._overrides.get(spec.id) or {}
            effective = spec.model_copy(update=overrides) if overrides else spec
            if isinstance(effective, LFOSource):
                value, basis = lfo_value(effective, seconds, steps)
                raw_input = value
            elif isinstance(effective, RandomSource):
                value, basis = random_value(effective, seconds, steps, self._trajectories)
                raw_input = value
            elif isinstance(effective, SequencerSource):
                value, basis = sequencer_value(effective, seconds, steps)
                raw_input = value
            elif isinstance(effective, CosmicSource):
                observation = (observations or {}).get(effective.signal_id)
                if observation is None and self.cosmic_reader is not None:
                    observation = self.cosmic_reader(effective.signal_id, effective.mode)
                c_res = cosmic_value(
                    effective,
                    observation,
                    now=self.clock(),
                    previous=self._previous.get(effective.id),
                )
                value = c_res.value
                stale = c_res.stale
                basis = c_res.basis
                status = c_res.status
                raw_input = c_res.raw_input
            else:
                value, stale, basis, decision = self._agent(effective, inputs or {}, current, steps)
                status = "held" if stale else "applied"
                raw_input = value
            if value is not None:
                value = clamp(_finite(value, 0.5))
                self._previous[spec.id] = value
                current[spec.id] = value
            sample = {
                "source_id": spec.id,
                "type": spec.type,
                "t": round(seconds, 3),
                "cycle": int(cycle),
                "step": int(step),
                "value": round(value, 6) if value is not None else None,
                "basis": basis,
                "stale": bool(stale),
                "status": status,
                "raw": raw_input,
            }
            if decision is not None:
                sample["decision"] = decision
            samples.append(sample)
            totals: dict[tuple[str, str], tuple[float, list[str]]] = {}
            for route in parameter_routes.get(spec.id, []):
                if value is None:
                    continue
                parts = route.destination.split(".")
                target_id, param = parts[1], parts[2]
                target = next((s for s in self.modulation.sources if s.id == target_id), None)
                if target is None:
                    continue
                descriptor = parameter_destination(target, param)
                # The base is always the *declared* parameter, never the running
                # override: an `add` or `multiply` route must offset the
                # specification once, not accumulate on its own last result.
                declared = float(getattr(target, param))
                delta = map_value(route, value, descriptor, base=declared)
                previous_delta, seen = totals.get((target_id, param), (0.0, []))
                total = previous_delta + delta if route.combine == "sum" else delta
                totals[(target_id, param)] = (total, [*seen, route.id])
            for (target_id, param), (delta, seen) in totals.items():
                target = next(s for s in self.modulation.sources if s.id == target_id)
                descriptor = parameter_destination(target, param)
                declared = float(getattr(target, param))
                resolved = quantize(descriptor, declared + delta)
                # The receipt reports the move from whatever was in force before
                # this sample; an unchanged override is not recorded again.
                before = self._overrides.get(target_id, {}).get(param, declared)
                self._overrides.setdefault(target_id, {})[param] = resolved
                if resolved != before:
                    changes.append(
                        {
                            "destination": f"modulation.{target_id}.{param}",
                            "from": before,
                            "to": resolved,
                            "routes": seen,
                        }
                    )
        self.last_parameter_changes = changes
        self.last = samples
        self.history = (self.history + samples)[-MAX_HISTORY:]
        return samples

    def _agent(self, spec: AgentSource, inputs, current, steps):
        """Returns (value, stale, basis, None) for one agent sample."""
        due = spec.every_n_steps == 1 or int(steps) % spec.every_n_steps == 0
        if not due and spec.id in self._agent_values:
            return (
                self._agent_values[spec.id],
                False,
                f"held between evaluations · every {spec.every_n_steps} steps",
                None,
            )
        try:
            value = expressions.evaluate(spec.expression, inputs, current)
        except expressions.ExpressionError as exc:
            return spec.fallback, True, f"expression refused: {exc}", None
        self._agent_values[spec.id] = value
        return value, False, f"function · {spec.expression.strip()[:120]}", None

    # -- routing ----------------------------------------------------------
    def _routed(self, samples, program=False, discovery=False):
        values = {sample["source_id"]: sample.get("value") for sample in samples}
        for route in self.modulation.routes:
            if route.source_id not in values:
                continue
            val = values[route.source_id]
            if val is None:
                continue
            destination = route.destination
            is_program = destination.startswith("program.")
            is_discovery = destination.startswith("discovery.")
            is_parameter = destination.startswith("modulation.")
            if program and not is_program:
                continue
            if discovery and not is_discovery and destination != "acoustics.mode":
                continue
            if not program and not discovery and (is_program or is_discovery or is_parameter):
                continue
            yield route, values[route.source_id]

    def _slewed(self, route: Route, value: float, seconds: float) -> float:
        if route.slew_seconds <= 0:
            return value
        before = self._slew.get(route.id)
        smoothed = slew_value(
            None if before is None else before[1],
            value,
            0.0 if before is None else max(0.0, seconds - before[0]),
            route.slew_seconds,
        )
        self._slew[route.id] = (seconds, smoothed)
        return smoothed

    def gates(self, samples, seconds=0.0) -> dict:
        """Evaluate the `program.*` destinations. A destination with no route stays unset."""
        result = {
            "trigger": None,
            "stop": False,
            "stop_route": None,
            "skip_step": False,
            "interval_seconds": None,
        }
        triggers: list[bool] = []
        interval = None
        for route, raw in self._routed(samples, program=True):
            destination = DESTINATIONS[route.destination]
            value = self._slewed(route, raw, seconds)
            if destination.shape == "number":
                base = interval or 0.0
                interval = quantize(destination, base + map_value(route, value, destination, base))
                continue
            level = bool(map_value(route, value, destination))
            before = self._levels.get(route.id)
            self._levels[route.id] = level
            if route.edge == "level":
                # A level gate is open while its condition holds; `hold_samples`
                # counts consecutive open samples.
                held = self._held.get(route.id, 0) + 1 if level else 0
                satisfied = level and held >= route.hold_samples
            else:
                # An edge arms the gate; the level it moved into must then persist
                # for `hold_samples` samples. With the default of one sample this is
                # the edge itself. A satisfied edge is consumed, so the gate cannot
                # re-open until the next transition.
                fired = (
                    level and before is False
                    if route.edge == "rising"
                    else (not level) and before is True
                    if route.edge == "falling"
                    else before is not None and level != before
                )
                armed = self._armed.get(route.id)
                if fired:
                    armed, held = level, 1
                elif armed is not None and armed == level:
                    held = self._held.get(route.id, 0) + 1
                else:
                    armed, held = None, 0
                satisfied = armed is not None and held >= route.hold_samples
                self._armed[route.id] = None if satisfied else armed
            self._held[route.id] = 0 if satisfied and route.edge != "level" else held
            key = route.destination.split(".", 1)[1]
            if key == "trigger":
                triggers.append(satisfied)
            elif key == "stop" and satisfied:
                result[key] = True
                result["stop_route"] = result["stop_route"] or route.id
            elif key != "stop" and satisfied:
                result[key] = True
        if triggers:
            result["trigger"] = any(triggers)
        if interval is not None:
            result["interval_seconds"] = interval
        return result

    # -- applying ---------------------------------------------------------
    def apply(self, options, samples, plan=None, labels=None, seconds=0.0):
        """Resolve one step's options. Returns (RunOptions, applied receipts, skipped reasons)."""
        from .control import RunOptions

        model = options if isinstance(options, RunOptions) else RunOptions.model_validate(options)
        data = model.model_dump()
        if plan is None:
            plan = {}
        elif not isinstance(plan, dict):
            plan = plan.model_dump()
        skipped: list[dict] = []
        numbers: dict[str, tuple[float, list[str]]] = {}
        choices: dict[str, tuple[object, list[str]]] = {}
        switches: dict[str, tuple[bool, list[str]]] = {}
        sample_map = {sample["source_id"]: sample for sample in samples}
        for route in self.modulation.routes:
            destination = DESTINATIONS.get(route.destination)
            if destination is None:
                continue
            is_program = destination.id.startswith("program.")
            is_discovery = destination.id.startswith("discovery.")
            is_parameter = destination.id.startswith("modulation.")
            if is_program or is_discovery or is_parameter:
                continue
            src_sample = sample_map.get(route.source_id)
            if src_sample is not None and src_sample.get("value") is None:
                status = src_sample.get("status", "skipped")
                skipped.append(
                    {
                        "route_id": route.id,
                        "destination": destination.id,
                        "reason": f"no dispatch from source '{route.source_id}' ({status})",
                    }
                )
        for route, raw in self._routed(samples):
            destination = DESTINATIONS[route.destination]
            refusal = self._refusal(destination, plan)
            if refusal:
                skipped.append(
                    {"route_id": route.id, "destination": destination.id, "reason": refusal}
                )
                continue
            value = self._slewed(route, raw, seconds)
            if destination.shape == "number":
                base = _finite(_read(data, destination))
                delta = map_value(route, value, destination, base=base)
                previous, routes = numbers.get(destination.id, (0.0, []))
                total = previous + delta if route.combine == "sum" else delta
                numbers[destination.id] = (total, [*routes, route.id])
            elif destination.shape in ("choice", "text"):
                chosen = map_value(route, value, destination)
                _, routes = choices.get(destination.id, (None, []))
                choices[destination.id] = (chosen, [*routes, route.id])
            else:
                level = bool(map_value(route, value, destination))
                _, routes = switches.get(destination.id, (False, []))
                switches[destination.id] = (level, [*routes, route.id])
        changes = self._changes(data, numbers, choices, switches, plan, labels)
        # T7: the deployment's admitted duration range is a capability limit
        # that outranks modulation (plan §T8 precedence). The range comes from
        # GERM's catalog via the plan, never from a copied constant.
        generator_range = plan.get("generator_range")
        if isinstance(generator_range, dict) and changes:
            low = float(generator_range.get("min_duration", 0.1))
            high = float(generator_range.get("max_duration", 380.0))
            candidate = RunOptions.model_validate(self._written(data, changes))
            if not low <= float(candidate.duration) <= high:
                duration_change = next(
                    (c for c in changes if c.destination == "generation.duration"), None
                )
                if duration_change is not None:
                    changes.remove(duration_change)
                    skipped.append(
                        {
                            "route_id": None,
                            "destination": duration_change.destination,
                            "reason": f"modulated duration {candidate.duration} is outside "
                            f"the deployment's admitted range ({low}–{high} s)",
                        }
                    )
        resolved, applied, refused = self._resolve(RunOptions, data, changes)
        self.last_applied = list(applied)
        self.last_skipped = skipped + refused
        return resolved, applied, skipped + refused

    def apply_discovery(self, options: dict, samples, seconds=0.0):
        """Resolve one cycle's DiscoveryOptions from `discovery.*` routes.

        Falls back per field when the resolved options fail validation, exactly
        as `apply` does for run options; the loop is never aborted by a bad
        modulation. `seconds` is the admission clock, so slew smoothing advances.
        """
        from .discovery import DiscoveryOptions

        data = _deep_copy(options if isinstance(options, dict) else options.model_dump())
        skipped: list[dict] = []
        numbers: dict[str, tuple[float, list[str]]] = {}
        texts: dict[str, tuple[object, list[str]]] = {}
        switches: dict[str, tuple[bool, list[str]]] = {}
        sample_map = {sample["source_id"]: sample for sample in samples}
        for route in self.modulation.routes:
            destination = DESTINATIONS.get(route.destination)
            if destination is None:
                continue
            is_discovery = (
                destination.id.startswith("discovery.") or destination.id == "acoustics.mode"
            )
            if not is_discovery:
                continue
            src_sample = sample_map.get(route.source_id)
            if src_sample is not None and src_sample.get("value") is None:
                status = src_sample.get("status", "skipped")
                skipped.append(
                    {
                        "route_id": route.id,
                        "destination": destination.id,
                        "reason": f"no dispatch from source '{route.source_id}' ({status})",
                    }
                )
        for route, raw in self._routed(samples, discovery=True):
            destination = DESTINATIONS[route.destination]
            value = self._slewed(route, raw, seconds)
            if destination.shape == "number":
                base = _finite(_read(data, destination), destination.minimum)
                delta = map_value(route, value, destination, base=base)
                previous, routes = numbers.get(destination.id, (0.0, []))
                total = previous + delta if route.combine == "sum" else delta
                numbers[destination.id] = (total, [*routes, route.id])
            elif destination.shape in ("choice", "text"):
                chosen = map_value(route, value, destination)
                _, routes = texts.get(destination.id, (None, []))
                texts[destination.id] = (chosen, [*routes, route.id])
            else:
                level = bool(map_value(route, value, destination))
                _, routes = switches.get(destination.id, (False, []))
                switches[destination.id] = (level, [*routes, route.id])
        changes: list[Change] = []
        for identifier, (delta, routes) in numbers.items():
            destination = DESTINATIONS[identifier]
            base = _finite(_read(data, destination), destination.minimum)
            changes.append(
                Change(identifier, base, quantize(destination, base + delta), routes=routes)
            )
        for identifier, (value, routes) in texts.items():
            if value is None:
                continue
            destination = DESTINATIONS[identifier]
            changes.append(Change(identifier, _read(data, destination), value, routes=routes))
        for identifier, (level, routes) in switches.items():
            destination = DESTINATIONS[identifier]
            base = bool(_read(data, destination))
            if base != level:
                changes.append(Change(identifier, base, level, routes=routes))
        kept = list(changes)
        while True:
            try:
                DiscoveryOptions.model_validate(self._written_plain(_deep_copy(data), kept))
            except ValueError:
                if not kept:
                    break
                dropped = kept.pop()
                skipped.append(
                    {
                        "route_id": dropped.routes[0] if dropped.routes else None,
                        "destination": dropped.destination,
                        "reason": "refused by the exploration validator",
                    }
                )
                continue
            break
        applied = [change.as_dict() for change in kept]
        self._written_plain(data, kept)
        self.last_applied = list(applied)
        self.last_skipped = list(skipped)
        return data, applied, skipped

    def _written_plain(self, data: dict, changes: list[Change]) -> dict:
        for change in changes:
            destination = DESTINATIONS[change.destination]
            _write(data, destination, change.after)
        return data

    @staticmethod
    def _refusal(destination: Destination, plan: dict) -> str | None:
        """Why a destination may not be written for this plan. Permission is never assumed."""
        if destination.requires == "generation" and not plan.get("allow_generation", False):
            return "generation is not permitted by this plan"
        if destination.id == "source.ref" and (plan.get("limits") or {}).get("scope") == "source":
            return "original-source territory forbids changing the signal"
        return None

    def _changes(self, data, numbers, choices, switches, plan, labels) -> list[Change]:
        changes: list[Change] = []
        for identifier, (delta, routes) in numbers.items():
            destination = DESTINATIONS[identifier]
            base = _finite(_read(data, destination))
            changes.append(
                Change(identifier, base, quantize(destination, base + delta), routes=routes)
            )
        for identifier, (value, routes) in choices.items():
            if value is None:
                continue
            destination = DESTINATIONS[identifier]
            changes.append(
                Change(
                    identifier,
                    _read(data, destination),
                    None if value == "" else value,
                    label=(labels or {}).get(value) if identifier == "source.ref" else None,
                    routes=routes,
                )
            )
        attention = _attention_of(data, plan.get("attention"))
        specialists = list((data.get("source") or {}).get("specialist_tasks") or [])
        for identifier, (level, routes) in switches.items():
            if identifier.startswith("attention."):
                key = identifier.split(".", 1)[1]
                if attention[key] != level:
                    changes.append(
                        Change(
                            identifier,
                            attention[key],
                            level,
                            kind="attention",
                            detail=key,
                            routes=routes,
                        )
                    )
                continue
            if identifier.startswith("listening.specialist."):
                task = identifier.rsplit(".", 1)[1]
                if (task in specialists) != level:
                    changes.append(
                        Change(
                            identifier,
                            task in specialists,
                            level,
                            kind="task",
                            detail=task,
                            routes=routes,
                        )
                    )
                continue
            if identifier == "generation.enabled":
                base = data.get("generation", "off")
                target = (base if base != "off" else "listening") if level else "off"
                if target != base:
                    changes.append(
                        Change(identifier, base, target, kind="generation_mode", routes=routes)
                    )
                continue
            destination = DESTINATIONS[identifier]
            base = _read(data, destination)
            if bool(base) != level:
                changes.append(Change(identifier, base, level, routes=routes))
        return changes

    def _resolve(self, RunOptions, data, changes: list[Change]):
        """Write every change; drop the ones the run validators refuse, most recent first."""
        kept = list(changes)
        refused: list[dict] = []
        while True:
            try:
                resolved = RunOptions.model_validate(self._written(data, kept))
            except ValueError as exc:
                if not kept:
                    raise
                dropped = kept.pop()
                message = str(exc).splitlines()[-1].strip() or str(exc)
                refused.append(
                    {
                        "route_id": None,
                        "destination": dropped.destination,
                        "reason": f"refused by the run validator: {message}",
                    }
                )
                continue
            return resolved, [change.as_dict() for change in kept], refused

    def _written(self, data, changes: list[Change]) -> dict:
        candidate = _deep_copy(data)
        specialists = list((candidate.get("source") or {}).get("specialist_tasks") or [])
        attention = None
        for change in changes:
            if change.kind == "task":
                if change.after and change.detail not in specialists:
                    specialists.append(change.detail)
                elif not change.after and change.detail in specialists:
                    specialists.remove(change.detail)
            elif change.kind == "attention":
                attention = _attention_of(candidate) if attention is None else attention
                attention[change.detail] = bool(change.after)
            elif change.kind == "generation_mode":
                candidate["generation"] = change.after
            else:
                _write(candidate, DESTINATIONS[change.destination], change.after)
                if change.label:
                    candidate.setdefault("source", {})["label"] = change.label
        candidate.setdefault("source", {})["specialist_tasks"] = [
            task for task in SPECIALIST_TASKS if task in specialists
        ]
        if attention is not None:
            candidate["attention"] = attention
        return candidate

    def snapshot(self):
        return {
            "program_id": self.program_id,
            "enabled": bool(self.modulation.enabled),
            "samples": list(self.last),
            "history": list(self.history),
            "applied": [*self.last_parameter_changes, *self.last_applied],
            "skipped": list(self.last_skipped),
        }
