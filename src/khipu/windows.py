"""Window requests tighten existing limits and never grant capture authority."""

import hashlib
import math
import random
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WindowMode(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["fixed", "range", "listener_decides"] = "fixed"
    minimum: float = Field(default=10, ge=1, le=60)
    maximum: float = Field(default=20, ge=1, le=60)
    seed: int = Field(default=0, ge=0, le=4294967294)

    @model_validator(mode="after")
    def ordered(self):
        if self.minimum > self.maximum:
            raise ValueError("Window minimum exceeds maximum")
        return self


def effective_seconds(requested, *limits):
    values = [float(requested), 60.0, *(float(v) for v in limits if v is not None)]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Window limits must be finite")
    result = min(values)
    if result <= 0:
        raise ValueError("No source or program time remains")
    return result


def choose_window(policy, requested, identity):
    if policy is None or policy.mode == "fixed":
        return requested
    if policy.mode == "listener_decides":
        return min(policy.maximum, max(policy.minimum, requested))
    seed = hashlib.sha256(f"{policy.seed}:{identity}".encode()).digest()
    return random.Random(seed).uniform(policy.minimum, policy.maximum)


def range_modulation(policy, existing, *, discovery=False):
    from .modulation import Modulation, RandomSource, Route

    if policy is None or policy.mode == "fixed":
        return existing
    destination = "discovery.seconds" if discovery else "listening.seconds"
    existing = existing or Modulation()
    own = [r for r in existing.routes if r.id == "window-range"]
    if any(r.destination == destination and r.id != "window-range" for r in existing.routes):
        raise ValueError("Window mode and an explicit duration route are mutually exclusive")
    if policy.mode != "range":
        if own:
            raise ValueError("Remove the range route before selecting listener decides")
        return existing
    source = RandomSource(id="window-range", seed=policy.seed)
    route = Route(
        id="window-range",
        source_id="window-range",
        destination=destination,
        amount=(policy.maximum - policy.minimum) / 59,
        offset=(policy.minimum - 1) / 59,
    )
    if own:
        if own != [route] or [s for s in existing.sources if s.id == "window-range"] != [source]:
            raise ValueError("Range route must match the saved window mode")
        return existing
    if any(s.id == "window-range" for s in existing.sources):
        raise ValueError("Reserved window range source identity")
    return Modulation(
        enabled=True,
        clock=existing.clock,
        sources=[*existing.sources, source],
        routes=[*existing.routes, route],
        notes=existing.notes,
    )
