"""Stable chain, loop and swarm request contracts with pure validation.

The programs module re-exports these classes for compatibility.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import modulation as mod
from .discovery import DiscoveryOptions
from .folders import FolderSweep
from .operations import Limits
from .run_contracts import RunOptions
from .windows import WindowMode


class Plan(BaseModel):
    folder_sweep: FolderSweep | None = None
    window: WindowMode | None = None
    model_config = ConfigDict(extra="forbid")
    role: Literal["custom", "field", "archive", "material"] = "custom"
    name: str = Field(default="Current chain", min_length=1, max_length=80)
    steps: list[RunOptions] = Field(default_factory=list, max_length=24)
    discovery: DiscoveryOptions | None = None
    attention: dict[str, bool] | None = None
    kind: Literal["chain", "loop"] = "chain"
    cycles: int = Field(default=1, ge=1, le=24)
    limits: Limits = Field(default_factory=Limits)
    allow_generation: bool = False
    modulation: mod.Modulation | None = None
    parent_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")

    @model_validator(mode="after")
    def compatible(self):
        from .windows import range_modulation

        if self.folder_sweep is None and self.steps and self.steps[0].source.folder_sweep:
            self.folder_sweep = FolderSweep.model_validate(self.steps[0].source.folder_sweep)
        if self.folder_sweep:
            if self.discovery or any(s.source.kind != "file" for s in self.steps):
                raise ValueError("Folder sweep requires file listening steps")
            if self.limits.scope == "source" and len(self.folder_sweep.membership) > 1:
                raise ValueError("Choose a wider territory for a multi-file sweep")
            if self.modulation and any(
                r.destination in {"source.ref", "listening.start_seconds"}
                for r in self.modulation.routes
            ):
                raise ValueError("Folder sweep owns file and start-window selection")
        if self.folder_sweep:
            self.steps = [
                step.model_copy(
                    update={"source": step.source.model_copy(update={"folder_sweep": None})}
                )
                for step in self.steps
            ]
        self.modulation = range_modulation(
            self.window, self.modulation, discovery=self.discovery is not None
        )
        if bool(self.steps) == bool(self.discovery):
            raise ValueError("Choose listening steps or a Discovery exploration")
        if self.attention is not None and set(self.attention) != {
            "follow_patterns",
            "seek_contrast",
            "trace_recurrence",
            "widen_field",
        }:
            raise ValueError("Choose the four established attention directions")
        if self.kind == "chain" and self.cycles != 1:
            raise ValueError("A chain executes once; choose Loop for repetition")
        if not self.allow_generation and any(s.generation != "off" for s in self.steps):
            raise ValueError("Enable generation permission or turn generation off in the steps")
        if (
            self.limits.scope == "source"
            and len({(s.source.kind, s.source.ref) for s in self.steps}) > 1
        ):
            raise ValueError("Original-source territory requires the same source in every step")
        if self.modulation is not None and self.modulation.routes:
            destinations = {r.destination for r in self.modulation.routes}
            discovery_routes = {d for d in destinations if d.startswith("discovery.")}
            # Program gates and parameter routes are plan-level: they decide whether
            # work is admitted at all and never touch a step's options, so an
            # exploration can be gated exactly like a sequence of listenings.
            plan_level = {d for d in destinations if d.startswith(("program.", "modulation."))}
            step_routes = destinations - discovery_routes - plan_level
            if self.discovery and step_routes - {"acoustics.mode"}:
                raise ValueError(
                    "Only discovery and program destinations apply to a Discovery exploration"
                )
            if not self.discovery and discovery_routes:
                raise ValueError("Discovery destinations apply to a Discovery exploration only")
            if self.limits.scope == "source" and "source.ref" in destinations:
                raise ValueError("Original-source territory requires the same source in every step")
            requires = {
                mod.DESTINATIONS[r.destination].requires
                for r in self.modulation.routes
                if r.destination in mod.DESTINATIONS
            }
            if "generation" in requires and not self.allow_generation:
                raise ValueError("Enable generation permission or remove its modulation routes")
        return self


class Submit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    plan: Plan


class SwarmSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")
    name: str = Field(default="Listening Swarm", min_length=1, max_length=80)
    agents: list[Plan] = Field(min_length=1, max_length=3)


class Saved(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    plan: Plan
