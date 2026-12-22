"""Stable run request contracts and pure configuration validation.

The control module re-exports these exact classes for existing consumers.
No owner I/O, coordinator threads or store writes belong to these models.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .acoustics import Aperture
from .circuit import StationRules
from .harness_listening import Effort
from .listening import Selection
from .model_contracts import DecisionSettings, HarnessTarget


class RunOptions(BaseModel):
    aperture: Aperture | None = None
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    source: Selection
    allow_external_audio: bool = Field(default=False, strict=True)
    memory: Literal["record_audio", "record"] = "record_audio"
    retention_mode: Literal["preserve", "temp_buffer", "do_not_preserve"] | None = None
    buffer_ttl_seconds: float | None = Field(default=None, ge=1.0, le=86400.0)
    initiator_class: Literal[
        "operator_manual",
        "deterministic_policy",
        "model_proposed_admitted",
        "schedule_program_dispatch",
    ] = "operator_manual"
    reasoning: bool = False
    reasoning_sound: bool = True
    provider_id: str = Field(default="local_structured", max_length=100)
    model_id: str | None = Field(default=None, max_length=300)
    reasoning_context: Literal["record", "memory", "web", "memory_web"] = "memory"
    # T1 additive: the decision-routing selection travels with the run so the
    # router and the reasoner stay independently selectable (plan §5.1). The
    # decision service that consumes it arrives in T3; a stored None keeps
    # every legacy run and preset reading unchanged.
    decision: DecisionSettings | None = None
    # Omission preserves historical preset, program and session bytes.
    reasoning_harness: HarnessTarget | None = Field(default=None, exclude_if=lambda v: v is None)
    decision_harness: HarnessTarget | None = Field(default=None, exclude_if=lambda v: v is None)
    reasoning_effort: Effort | None = Field(default=None, exclude_if=lambda v: v is None)
    decision_effort: Effort | None = Field(default=None, exclude_if=lambda v: v is None)
    # A routed loop's circuit (docs/listening-circuit.md): station rules, soundings, recursion.
    circuit: StationRules | None = None
    question: str = Field(
        default="Explain this listening, distinguish observations from interpretation, and suggest a useful next direction.",
        min_length=1,
        max_length=2000,
    )
    attention: dict[str, bool] | None = None
    generation: Literal["off", "prompt", "listening", "memory", "audio"] = "off"
    share_analysis: bool = False
    acoustic_retrieval: Literal["off", "related", "contrast"] = "off"
    review_generation: bool = False
    generation_profiles: dict = Field(default_factory=dict)
    generation_edit: Literal["variation", "inpaint", "continue"] = "variation"
    generation_ranges: list[tuple[float, float]] = Field(default_factory=list, max_length=8)
    generation_synthesis: dict = Field(default_factory=dict)
    generation_music: dict = Field(default_factory=dict)
    generation_model: Literal[
        "sm-sfx",
        "sm-music",
        "medium",
        "synth-additive",
        "synth-string",
        "synth-chirp",
        "synth-band-noise",
        "synth-fm",
        "synth-pulse",
        "ace-turbo",
    ] = "sm-sfx"
    direction: str = Field(default="", max_length=10000)
    duration: float = Field(default=10, ge=0.1, le=380)
    mutation: float = Field(default=0.45, ge=0, le=1)
    generation_audio_keys: list[str] = Field(default_factory=list, max_length=4)
    generation_steps: int = Field(default=8, ge=1, le=250)
    generation_guidance: float = Field(default=1, ge=0, le=25)
    generation_seed: int = Field(default=-1, ge=-1, le=4294967294)
    generation_negative: str = Field(default="", max_length=10000)

    @model_validator(mode="after")
    def compatible(self):
        if (self.reasoning_effort and not self.reasoning_harness) or (
            self.decision_effort and not self.decision_harness
        ):
            raise ValueError("A direct effort requires a corresponding pin")
        if pin := self.reasoning_harness:
            if not self.reasoning or pin.role != "reasoning":
                raise ValueError("A reasoning pin requires an enabled reasoning stage")
            if (self.provider_id, self.model_id) != (pin.provider_id, pin.model_id):
                raise ValueError("Reasoning pin and provider/model disagree")
        if pin := self.decision_harness:
            if not self.decision or not self.decision.enabled or pin.role != "decision":
                raise ValueError("A decision pin requires an enabled decision stage")
            if (self.decision.provider_id, self.decision.model_id) != (
                pin.provider_id,
                pin.model_id,
            ):
                raise ValueError("Decision pin and provider/model disagree")
            if self.decision.fallback != "stop":
                raise ValueError("An exact decision pin cannot fall back to another provider")
        if self.aperture is not None:
            if self.source.aperture is not None and self.aperture != self.source.aperture:
                raise ValueError("Shared aperture conflicts with source aperture")
            self.source.aperture = self.aperture
        elif self.source.aperture is not None:
            self.aperture = self.source.aperture
        if self.attention is not None and set(self.attention) != {
            "follow_patterns",
            "seek_contrast",
            "trace_recurrence",
            "widen_field",
        }:
            raise ValueError("Choose the four direction-of-attention switches")
        # T7: the hardcoded per-model duration table is gone — the field bound
        # (le=380) is the only model-level cap, and the deployment's own
        # admitted range is validated against GERM's capabilities at preflight.
        if (
            self.generation == "prompt"
            and not self.direction.strip()
            and not self.generation_model.startswith("synth-")
        ):
            raise ValueError("Describe the sound before running prompt generation")
        if any(
            len(key) != 64 or any(c not in "0123456789abcdef" for c in key)
            for key in self.generation_audio_keys
        ):
            raise ValueError("Choose valid Library sound keys")
        if self.generation != "off":
            if self.generation_model == "ace-turbo" and self.duration < 10:
                raise ValueError("ACE-Step requires at least 10 seconds")
            if self.generation == "audio" and self.generation_model.startswith("synth-"):
                raise ValueError(
                    "These synthesizers use parameter controls, not audio conditioning"
                )
            if (
                self.generation == "audio"
                and self.generation_model == "ace-turbo"
                and self.generation_edit == "continue"
            ):
                raise ValueError("Turbo continuation is not admitted")
        if self.retention_mode is None:
            self.retention_mode = "preserve" if self.memory == "record_audio" else "do_not_preserve"
        elif self.retention_mode == "preserve":
            self.memory = "record_audio"
        elif self.retention_mode == "temp_buffer":
            self.memory = "record_audio"
        elif self.retention_mode == "do_not_preserve":
            self.memory = "record"

        self.source.retention_mode = self.retention_mode
        self.source.buffer_ttl_seconds = self.buffer_ttl_seconds
        self.source.retain_library_audio = self.retention_mode == "preserve"

        # Varying a sound needs that sound. Only preservation produces a managed
        # clip to vary; a declared buffer does not, and an observation is not audio.
        if (
            self.generation == "audio"
            and not self.generation_audio_keys
            and (self.retention_mode != "preserve" or self.source.kind == "cosmic")
        ):
            raise ValueError(
                "Sound variation needs a retained clip: choose preservation, or name an "
                "existing Library sound to vary"
            )
        return self


class RequestOrigin(BaseModel):
    """Where an order entered Khipu and what carried it. Kept on the run or the program it
    started; attribution only. `ingress` is read by the server from the request, never taken
    from the caller, and the device label is what the operator called the device that sent it."""

    model_config = ConfigDict(extra="forbid")
    ingress: Literal["loopback", "tailnet", "unknown"]
    device_label: str | None = Field(default=None, min_length=1, max_length=80)
    queued_at: str | None = Field(default=None, max_length=40)
    dispatched_at: str | None = Field(default=None, max_length=40)
    queue_item: str | None = Field(default=None, pattern=r"^lq_[a-f0-9]{24}$")
    arrival_id: str | None = Field(default=None, pattern=r"^arr_[a-f0-9]{24}$")
    agent: str | None = Field(default=None, pattern=r"^agent:[a-z][a-z0-9-]{1,30}$")
    # The session whose window this run hears (`khipu/session/v1`); absent on other runs.
    session: str | None = Field(default=None, pattern=r"^ses_[a-f0-9]{24}$")


def checked_request_origin(value) -> dict | None:
    return RequestOrigin.model_validate(value).model_dump(exclude_none=True) if value else None


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    options: RunOptions
    initiator_class: (
        Literal[
            "operator_manual",
            "deterministic_policy",
            "model_proposed_admitted",
            "schedule_program_dispatch",
        ]
        | None
    ) = None


class Preset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    name: str = Field(min_length=1, max_length=80)
    options: RunOptions
