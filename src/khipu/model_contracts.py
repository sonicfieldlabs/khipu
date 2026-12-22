"""M0 reference/schema contracts, not the runtime Control Options envelope.

RunRoleSelections and resolve_selection support published schemas and fixture
validation. Runtime role snapshots remain in control.Options; compatibility
schemas must not be removed merely because dispatch does not instantiate them.
"""

import hashlib
import json
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class AudioModel(Contract):
    provider_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    model_id: str = Field(min_length=1, max_length=256)
    deployment_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")


class ModelSelection(Contract):
    model_id: str | None = None
    audio_model: AudioModel | None = None

    @model_validator(mode="after")
    def exclusive(self):
        if self.model_id is not None and self.audio_model is not None:
            raise ValueError("Use either legacy model_id or audio_model")
        return self


class Excerpt(Contract):
    source_ref: str = Field(min_length=1, max_length=256)
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    start_sample: int = Field(ge=0)
    end_sample: int = Field(gt=0)
    sample_rate: int = Field(gt=0, le=384000)

    @model_validator(mode="after")
    def bounded(self):
        if not 0 < self.end_sample - self.start_sample <= 60 * self.sample_rate:
            raise ValueError("Excerpt must span more than zero and at most 60 seconds")
        return self


class ListeningStep(Contract):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    audio_model: AudioModel
    route: str = Field(min_length=1, max_length=80)
    modality: str = Field(min_length=1, max_length=100)
    question: str = Field(default="", max_length=4096)
    context: Literal["independent", "informed"] = "independent"
    context_steps: list[str] = Field(default_factory=list, max_length=7)


class ListeningSequence(Contract):
    contract: Literal["centaur/listening-sequence/v1"]
    excerpt: Excerpt
    steps: list[ListeningStep] = Field(min_length=1, max_length=8)
    failure_policy: Literal["stop", "skip"] = "stop"
    max_calls: int = Field(ge=1, le=64)
    max_cost_usd: float = Field(ge=0)

    @model_validator(mode="after")
    def ordered(self):
        seen = set()
        for step in self.steps:
            if step.id in seen:
                raise ValueError("Duplicate step ID")
            refs = step.context_steps
            if len(refs) != len(set(refs)) or not set(refs) <= seen:
                raise ValueError("Context must reference distinct earlier steps")
            if (step.context == "independent" and refs) or (
                step.context == "informed" and not refs
            ):
                raise ValueError("Context policy and references disagree")
            seen.add(step.id)
        return self


def admit(sequence: ListeningSequence, deployments: dict, routes: dict, modalities: set):
    """Host-provided catalog is authoritative; no network discovery implied."""
    for step in sequence.steps:
        selected = step.audio_model
        deployment = deployments.get(selected.deployment_id)
        if not deployment or any(
            deployment.get(key) != getattr(selected, key) for key in ("provider_id", "model_id")
        ):
            raise ValueError("Unknown or mismatched deployment")
        if step.route not in routes or step.modality not in modalities:
            raise ValueError("Unsupported route or modality")
        if not set(routes[step.route]) <= set(deployment.get("roles", [])):
            raise ValueError("Deployment does not support required roles")
    return sequence


class PassReceipt(Contract):
    contract: Literal["centaur/listening-pass/v1"]
    step_id: str = Field(min_length=1, max_length=80)
    requested: AudioModel
    actual: AudioModel | None
    revision: str | None
    excerpt: Excerpt
    submitted_sha256: str | None = Field(pattern=r"^[a-f0-9]{64}$")
    transformations: list[str]
    input_binding: Literal["verified", "unknown"]
    route: str
    modality: str
    prompt_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    context_record_refs: list[str]
    status: Literal["complete", "failed", "cancelled", "unknown_remote_outcome", "skipped"]
    request_id: str | None
    started_at: str
    ended_at: str | None
    latency_ms: int | None = Field(ge=0)
    input_tokens: int | None = Field(ge=0)
    output_tokens: int | None = Field(ge=0)
    estimated_cost_usd: float | None = Field(ge=0)
    reported_cost_usd: float | None = Field(ge=0)
    record_ref: str | None
    limitations: list[str]

    @model_validator(mode="after")
    def complete_requires_identity(self):
        if self.actual is not None and self.actual != self.requested:
            raise ValueError("Strict selection prohibits model substitution")
        if self.status == "complete" and not (
            self.actual and self.submitted_sha256 and self.record_ref and self.ended_at
        ):
            raise ValueError("Completed pass requires actual model, rendition, record and end time")
        return self


def bind_receipt(sequence: ListeningSequence, receipt: PassReceipt):
    """Reject a receipt attributed to another step, selection, mode or excerpt."""
    step = next((item for item in sequence.steps if item.id == receipt.step_id), None)
    if step is None or (
        receipt.requested != step.audio_model
        or receipt.excerpt != sequence.excerpt
        or receipt.route != step.route
        or receipt.modality != step.modality
        or (step.context == "independent" and receipt.context_record_refs)
    ):
        raise ValueError("Receipt does not match sequence step")
    return receipt


# --- T1: role selections, decision routing and selection resolution ----------
#
# T1 additions (model-routing plan, 2026-09-20) define the four role selections
# (listening / reasoning / sounding / decision), specialist task+deployment
# selections, the versioned decision-routing contracts and strict selection
# resolution. They live beside the frozen M0/M1 classes above; those classes
# keep their historical shapes and published schemas unchanged.

ModelRole = Literal["listening", "reasoning", "sounding", "decision", "retrieval", "analysis"]
TEXT_ROLES = frozenset({"reasoning", "decision"})
AUDIO_ROLES = frozenset({"listening", "sounding"})
DECISION_ACTIONS = (
    "stop",
    "relisten",
    "analyze",
    "retrieve",
    "reason",
    "generate",
    "switch_source",
    "branch",
)
DECISION_SETTINGS_CONTRACT = "telar/decision-routing/settings/v1"
DECISION_CONTEXT_CONTRACT = "telar/decision-routing/context/v1"
DECISION_PROPOSAL_CONTRACT = "telar/decision-routing/proposal/v1"
MODEL_FEDERATION_CONTRACT = "telar/model-federation/v1"

# Transport is part of a pin. Oída can itself offer an external provider
# (including a host CLI), distinct from a Khipu-owned connection to that provider.
HarnessId = Literal["oida", "codex", "antigravity"]
HarnessRole = Literal["listening", "reasoning", "decision"]
HarnessTransport = Literal["oida_http", "codex_app_server", "antigravity_acp"]
HARNESS_TRANSPORTS: dict[HarnessId, HarnessTransport] = {
    "oida": "oida_http",
    "codex": "codex_app_server",
    "antigravity": "antigravity_acp",
}


class HarnessBinding(Contract):
    model_config = ConfigDict(frozen=True)
    harness_id: HarnessId
    transport: HarnessTransport

    @model_validator(mode="after")
    def matched_transport(self):
        if self.transport != HARNESS_TRANSPORTS[self.harness_id]:
            raise ValueError("Transport does not match the selected harness")
        return self


class HarnessTarget(HarnessBinding):
    """Exact requested execution identity. No credentials, endpoints or readiness claims."""

    role: HarnessRole
    provider_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
    model_id: str = Field(min_length=1, max_length=256, pattern=r"^\S+$")
    deployment_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")

    @model_validator(mode="after")
    def matched_provider(self):
        direct = {"codex": "openai", "antigravity": "google"}
        if self.provider_id != direct.get(self.harness_id, self.provider_id):
            raise ValueError("Provider does not match the direct harness")
        return self

    def audio_selector(self) -> AudioModel:
        if self.role != "listening" or self.harness_id != "oida":
            raise ValueError("Only an Oída listening target has an owner audio selector")
        return AudioModel(
            provider_id=self.provider_id, model_id=self.model_id, deployment_id=self.deployment_id
        )


class HarnessStatus(HarnessBinding):
    """Registration and observed transport availability are independent."""

    enabled: bool
    available: bool | None = None


class HarnessCapability(HarnessBinding):
    """Role-specific facts from a single owner read. Unknown facts stay null."""

    role: HarnessRole
    target: HarnessTarget | None = None
    provider_available: bool | None = None
    authenticated: bool | None = None
    audio_input: bool | None = None
    text_input: bool | None = None
    locality: Literal["local", "external", "unknown"] = "unknown"
    operations: list[str] | None = None
    qualification: str | None = None
    verified: bool | None = None

    @model_validator(mode="after")
    def matched_target(self):
        if self.target and (self.target.harness_id, self.target.role) != (
            self.harness_id,
            self.role,
        ):
            raise ValueError("Capability target does not match its harness and role")
        return self


class RoleSelection(Contract):
    """One role's explicit selection. ``None`` fields inherit the run default.

    Roles are independent by construction: a reasoning provider/model pair and
    a decision provider/model are separate fields, so selecting Qwen for one
    cannot silently change the other.
    """

    role: ModelRole
    deployment: AudioModel | None = None
    provider_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
    model_id: str | None = Field(default=None, max_length=256)
    enabled: bool | None = None  # None = inherit default; False = explicitly off

    @model_validator(mode="after")
    def consistent(self):
        if self.deployment is not None and self.provider_id is not None:
            raise ValueError("Name a deployment or a provider, not both")
        if self.role in AUDIO_ROLES and self.provider_id is not None:
            raise ValueError(f"The {self.role} role selects an audio deployment")
        if self.role in TEXT_ROLES and self.deployment is not None:
            raise ValueError(
                f"The {self.role} role selects a text provider, not an audio deployment"
            )
        if self.enabled is False and self.deployment is not None:
            raise ValueError("An explicitly disabled role cannot also name a deployment")
        return self


class SpecialistSelection(Contract):
    """A specialist task with an optional explicit deployment.

    Until the owners accept per-task deployments (T5 runtime extension), a
    task-only request maps to the owner's configured default; an explicit
    deployment is validated against the owner catalog when the run admits it.
    """

    task: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    deployment: AudioModel | None = None


class RunRoleSelections(Contract):
    """A run's four independent role selections plus specialist deployments."""

    contract: Literal["telar/role-selections/v1"] = "telar/role-selections/v1"
    listening: RoleSelection
    reasoning: RoleSelection
    sounding: RoleSelection
    decision: RoleSelection
    specialists: list[SpecialistSelection] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def roles_declared_once(self):
        for field in ("listening", "reasoning", "sounding", "decision"):
            selection = getattr(self, field)
            if selection.role != field:
                raise ValueError(f"The {field} field must declare role={field!r}")
        return self


class DecisionLimits(Contract):
    deadline_seconds: int = Field(default=120, ge=5, le=900)
    max_output_tokens: int = Field(default=1024, ge=64, le=8192)
    max_cost_usd: float | None = Field(default=None, ge=0)
    max_steps: int = Field(default=12, ge=1, le=64)
    max_relistens: int = Field(default=4, ge=0, le=16)
    max_generations: int = Field(default=3, ge=0, le=16)
    max_branches: int = Field(default=5, ge=0, le=16)


class DecisionSettings(Contract):
    """Versioned settings for the bounded decision-routing stage (plan §6.1).

    Defined in T1 so saved run options can already carry it additively; the
    decision service that consumes it is built in T3/T4. ``enabled`` defaults
    to false: a legacy disabled reasoning configuration must never enable
    autonomous routing, and nothing here flips a stored setting on by itself.
    """

    contract: Literal[DECISION_SETTINGS_CONTRACT] = DECISION_SETTINGS_CONTRACT
    enabled: bool = False
    provider_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
    model_id: str | None = Field(default=None, max_length=255)
    allowed_actions: list[str] = Field(default_factory=list, max_length=12)
    fallback: Literal["stop", "provider"] = "stop"
    fallback_provider_id: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$"
    )
    fallback_model_id: str | None = Field(default=None, max_length=255)
    # §7.3: sending listening transcripts or memory metadata to an external
    # decision provider needs its own permission; audio permission alone is not it.
    allow_external_text: bool = False
    limits: DecisionLimits = Field(default_factory=DecisionLimits)
    revision: str | None = None

    @model_validator(mode="after")
    def coherent(self):
        if len(set(self.allowed_actions)) != len(self.allowed_actions):
            raise ValueError("Duplicate allowed action")
        unknown = [a for a in self.allowed_actions if a not in DECISION_ACTIONS]
        if unknown:
            raise ValueError(f"Unknown allowed action: {unknown[0]}")
        if self.enabled and not self.provider_id:
            raise ValueError("An enabled decision router needs a provider")
        if self.fallback == "provider" and not self.fallback_provider_id:
            raise ValueError("Provider fallback requires fallback_provider_id")
        if self.fallback_provider_id and self.provider_id == self.fallback_provider_id:
            raise ValueError("Fallback must differ from the primary decision provider")
        if self.fallback_model_id and self.fallback != "provider":
            raise ValueError("A fallback model requires a fallback provider")
        return self


class DecisionCandidate(Contract):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    action: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=1, max_length=2000)
    arguments: dict[str, Any] = Field(default_factory=dict)


class DecisionContext(Contract):
    """The immutable, hashed state one decision is asked about (plan §6.1)."""

    contract: Literal[DECISION_CONTEXT_CONTRACT] = DECISION_CONTEXT_CONTRACT
    run_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")
    agent_id: str | None = Field(default=None, min_length=1, max_length=120)
    budget_scope_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,120}$")
    workspace_id: str | None = Field(default=None, min_length=1, max_length=120)
    owner_generation: str | None = Field(default=None, min_length=1, max_length=120)
    source_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    source_segment: dict[str, float] | None = None
    rendition: str | None = Field(default=None, min_length=1, max_length=200)
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=255)
    evidence_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    candidates: list[DecisionCandidate] = Field(default_factory=list, max_length=24)
    last_actions: list[str] = Field(default_factory=list, max_length=32)
    remaining: dict[str, int] = Field(default_factory=dict)
    permitted_operations: list[str] = Field(default_factory=list, max_length=12)
    fresh_until: str | None = Field(default=None, min_length=1, max_length=40)
    reasoning_job_ids: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def bounded(self):
        if self.source_segment is not None:
            if set(self.source_segment) != {"start_seconds", "seconds"} or any(
                isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v)
                for v in self.source_segment.values()
            ):
                raise ValueError("source_segment requires finite start_seconds and seconds")
            segment = self.source_segment
            if not 0 < segment["seconds"] <= 60 or segment["start_seconds"] < 0:
                raise ValueError("source_segment is outside the listening bounds")
        if len({c.id for c in self.candidates}) != len(self.candidates) or any(
            c.id == "abstain" for c in self.candidates
        ):
            raise ValueError("Candidate IDs must be unique and not reserved")
        if any(value < 0 for value in self.remaining.values()):
            raise ValueError("Remaining budgets cannot be negative")
        return self


class DecisionProposal(Contract):
    """What a decision provider answered about one context (plan §6.1).

    A proposal never authorizes anything by itself; admission stays with the
    existing authority path (T3). Probabilities are optional and must be finite
    values in [0, 1] where supplied — absent is recorded as absent, never
    fabricated for providers that do not produce them.
    """

    contract: Literal[DECISION_PROPOSAL_CONTRACT] = DECISION_PROPOSAL_CONTRACT
    context_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: str = Field(min_length=1, max_length=40)
    candidate_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")
    arguments: dict[str, Any] = Field(default_factory=dict)
    question_version: str | None = Field(default=None, min_length=1, max_length=120)
    requested_model: str | None = Field(default=None, min_length=1, max_length=255)
    actual_model: str | None = Field(default=None, min_length=1, max_length=255)
    probabilities: dict[str, float] | None = None
    input_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    usage_tokens: int | None = Field(default=None, ge=0)
    latency_ms: int | None = Field(default=None, ge=0)
    abstained: bool = False
    error: str | None = Field(default=None, min_length=1, max_length=2000)

    @model_validator(mode="after")
    def coherent(self):
        if self.abstained and self.candidate_id is not None:
            raise ValueError("An abstention selects no candidate")
        if self.probabilities is not None:
            for key, value in self.probabilities.items():
                if not 0.0 <= value <= 1.0:
                    raise ValueError(f"Probability {key!r} is outside [0, 1]")
        if self.candidate_id is not None and self.action == "abstain":
            raise ValueError("An abstain action names no candidate")
        return self


class ResolvedSelection(Contract):
    """The strict result of resolving a saved selection against an owner catalog."""

    audio_model: AudioModel | None = None
    model_id: str | None = None
    resolved_from: Literal["deployment", "alias", "identity", "unset"]
    deployment_id: str | None = None
    qualification: str | None = None
    available: bool | None = None

    @model_validator(mode="after")
    def exclusive(self):
        if self.audio_model is not None and self.model_id is not None:
            raise ValueError("Use either legacy model_id or audio_model")
        return self


def _dump(value):
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def resolve_selection(selection, catalog) -> ResolvedSelection:
    """Resolve a saved selection against the owner's catalog. Strict; read-only.

    Normalizes legacy ``model_id`` aliases (for example ``instruct``) to the
    deployment the catalog says they resolve to, rejects contradictory
    selectors and ambiguous deployments, and refuses unavailable choices with
    a useful reason. No call here loads, downloads or invokes a model.
    """
    if isinstance(selection, dict):
        selection = ModelSelection.model_validate(selection)
    rows = list(catalog or [])
    offered = [
        (row, _dump_audio(row.get("audio_model")))
        for row in rows
        if row.get("audio_model") is not None
    ]
    if selection.audio_model is not None:
        wanted = _dump_audio(selection.audio_model)
        matches = [row for row, dumped in offered if dumped == wanted]
        if not matches:
            known = ", ".join(
                sorted({dumped["deployment_id"] for _, dumped in offered if dumped})[:6]
            )
            raise ValueError(
                f"Unknown audio deployment {selection.audio_model.deployment_id!r}; "
                f"the owner catalog offers: {known or 'none'}"
            )
        # The same deployment id offered with a different provider or model is
        # an ambiguous identity, not two choices.
        conflicting = [
            dumped
            for row, dumped in offered
            if dumped
            and dumped["deployment_id"] == wanted["deployment_id"]
            and (dumped["provider_id"], dumped["model_id"])
            != (wanted["provider_id"], wanted["model_id"])
        ]
        if conflicting:
            raise ValueError(
                f"Ambiguous deployment {wanted['deployment_id']!r}: the same deployment "
                "id is offered with different providers or models"
            )
        row = matches[0]
        if not row.get("available"):
            raise ValueError(
                "Selected audio deployment is unavailable"
                + (f": {row.get('unavailable_reason')}" if row.get("unavailable_reason") else "")
            )
        return ResolvedSelection(
            audio_model=selection.audio_model,
            resolved_from="deployment",
            deployment_id=selection.audio_model.deployment_id,
            qualification=row.get("qualification_level"),
            available=True,
        )
    if selection.model_id is not None:
        matches = [row for row in rows if row.get("id") == selection.model_id]
        if not matches:
            known = ", ".join(sorted({row.get("id", "?") for row in rows})[:8])
            raise ValueError(
                f"Unknown audio model {selection.model_id!r}; available choices: {known or 'none'}"
            )
        if len(matches) > 1:
            raise ValueError(f"Ambiguous model id {selection.model_id!r} in the owner catalog")
        row = matches[0]
        if not row.get("available"):
            raise ValueError(
                "Selected audio model is unavailable"
                + (f": {row.get('unavailable_reason')}" if row.get("unavailable_reason") else "")
            )
        if row.get("audio_model"):
            return ResolvedSelection(
                audio_model=AudioModel.model_validate(row["audio_model"]),
                resolved_from="alias",
                deployment_id=row["audio_model"].get("deployment_id"),
                qualification=row.get("qualification_level"),
                available=True,
            )
        return ResolvedSelection(
            model_id=selection.model_id,
            resolved_from="identity",
            qualification=row.get("qualification_level"),
            available=True,
        )
    return ResolvedSelection(resolved_from="unset")


def _dump_audio(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {key: value.get(key) for key in ("provider_id", "model_id", "deployment_id")}
    return None


def selection_identity(
    *,
    route_preset,
    listening_mode,
    model_id=None,
    audio_model=None,
    harness=None,
    specialist_tasks=(),
    specialist_deployments=None,
    speech_vad=None,
    speech_alignment=None,
    speech_language=None,
    speech_task="transcribe",
    explicit_passes=None,
    context_refs=None,
    focus_question=None,
    context_policy=None,
    aperture=None,
    start_seconds=None,
    seconds=None,
    max_new_tokens=None,
    thinking_budget=None,
) -> dict:
    """A stable identity of the effective model/specialist/config/context setup.

    Source bytes are identified by their own content hash and are deliberately
    absent here; this digest names how the sound was listened to. Saved
    profiles, program snapshots and analysis-reuse keys carry both.
    """
    audio = _dump_audio(audio_model)
    deployments = {
        str(task): (
            deployment.model_dump(mode="json") if hasattr(deployment, "model_dump") else deployment
        )
        for task, deployment in (specialist_deployments or {}).items()
    }
    identity = {
        "route_preset": route_preset,
        "listening_mode": listening_mode,
        "model_id": model_id,
        "audio_model": audio,
        "specialist_tasks": sorted(specialist_tasks or []),
        "specialist_deployments": deployments,
        "speech_vad": speech_vad,
        "speech_alignment": speech_alignment,
        "speech_language": speech_language,
        "speech_task": speech_task,
        "explicit_passes": list(explicit_passes) if explicit_passes is not None else None,
        "context_refs": list(context_refs) if context_refs is not None else None,
        "focus_question": focus_question,
        "context_policy": context_policy,
        "aperture": (
            aperture.model_dump(mode="json", exclude_none=True)
            if hasattr(aperture, "model_dump")
            else aperture
        ),
        "start_seconds": start_seconds,
        "seconds": seconds,
    }
    # Name additions only when set so earlier identities retain their digests.
    if harness is not None:
        identity["harness"] = HarnessTarget.model_validate(harness).model_dump(mode="json")
    if max_new_tokens is not None:
        identity["max_new_tokens"] = max_new_tokens
    if thinking_budget is not None:
        identity["thinking_budget"] = thinking_budget
    payload = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"identity": identity, "sha256": hashlib.sha256(payload.encode()).hexdigest()}


class FederatedModelRow(Contract):
    """One federated inventory row. Catalog-derived; execution is separate."""

    owner: Literal["oida", "germ", "akousmata", "cosmoaudition"]
    roles: list[ModelRole] = Field(min_length=1, max_length=4)
    id: str = Field(min_length=1, max_length=255)
    label: str = Field(min_length=1, max_length=255)
    kind: Literal["model", "tool", "engine", "provider", "space"]
    harness: HarnessCapability | None = None
    provider_id: str | None = None
    model_id: str | None = None
    task_id: str | None = None
    deployment_id: str | None = None
    space_id: str | None = None
    deployment: AudioModel | dict | None = None
    capability: dict | None = None
    capabilities: list[str] | None = None
    catalog_check: dict | None = None
    installed: bool | None = None
    discovered: bool | None = None
    available: bool
    loaded: bool | None = None
    qualification: str | None = None
    unavailable_reason: str | None = None
    detail: str | None = Field(default=None, max_length=1000)
    size_gb: float | None = Field(default=None, ge=0)
    locality: str | None = Field(default=None, max_length=40)
    catalog_status: Literal["ok", "unavailable"] = "ok"

    @model_validator(mode="after")
    def truthful(self):
        if self.harness and self.harness.role not in self.roles:
            raise ValueError("Harness role is absent from the model row")
        if isinstance(self.deployment, dict) and self.kind != "space":
            self.deployment = AudioModel.model_validate(self.deployment)
        if self.harness and (target := self.harness.target):
            if (
                target.role == "listening"
                and self.owner == "oida"
                and target.audio_selector() != self.deployment
            ):
                raise ValueError("Harness target and listening deployment disagree")
        if self.catalog_status == "unavailable" and self.available:
            raise ValueError("An unavailable catalog source cannot offer an available row")
        return self


class FederatedCatalog(Contract):
    """Read-through federation of owner catalogs; never cached, never executable by itself."""

    contract: Literal[MODEL_FEDERATION_CONTRACT] = MODEL_FEDERATION_CONTRACT
    observed_at: str
    sources: dict[str, str] = Field(max_length=48)
    rows: list[FederatedModelRow] = Field(max_length=4096)
    harnesses: list[HarnessStatus] = Field(default_factory=list, max_length=3)
    catalogs: dict = Field(default_factory=dict)
    read_metrics: dict = Field(default_factory=dict)
