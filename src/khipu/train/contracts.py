"""Typed Train records; owner records and earlier contract identifiers remain intact."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ID = r"^[a-f0-9]{64}$"
SLUG = r"^[a-z0-9][a-z0-9_-]{0,63}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Budget(Strict):
    turns: int = Field(default=8, ge=1, le=32)
    calls: int = Field(default=4, ge=0, le=16)
    seconds: int = Field(default=120, ge=1, le=300)
    bytes: int = Field(default=1048576, ge=1024, le=16777216)


class Source(Strict):
    key: str = Field(pattern=ID)
    family: str = Field(pattern=SLUG)
    receipt_sha256: str | None = Field(default=None, pattern=ID)
    parents: list[str] = Field(default_factory=list, max_length=16)
    split: Literal["development", "reserved"] = "development"
    explore_allowed: bool = False
    copy_allowed: bool = False
    rights_basis: str = Field(min_length=1, max_length=2000)
    expires_at: str | None = None
    restricted: bool = False
    origin: Literal["recorded", "procedural", "model_generated", "unknown"] = "unknown"
    audio_path: str | None = Field(default=None, max_length=240)
    audio_sha256: str | None = Field(default=None, pattern=ID)

    @field_validator("parents")
    @classmethod
    def parent_ids(cls, values):
        import re

        if len(set(values)) != len(values) or any(not re.fullmatch(ID, v) for v in values):
            raise ValueError("Invalid parents")
        return values

    @field_validator("expires_at")
    @classmethod
    def expiration(cls, value):
        from datetime import datetime

        if (
            value is not None
            and datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is None
        ):
            raise ValueError("Expiry needs timezone")
        return value


class FamilyRegistry(Strict):
    family: str = Field(pattern=SLUG)
    reserved: bool
    rationale: str = Field(min_length=1, max_length=2000)


class AgentConfig(Strict):
    name: Literal["hmm-0", "local_structured", "moss-instruct", "moss-thinking"]
    provider: Literal["local_structured", "local_ecology", "moss"]
    model_revision: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=4000)
    tools: list[Literal["read", "measure", "propose"]] = Field(max_length=3)
    decoding: Literal["deterministic", "owner_configured"]
    qualification: Literal["deterministic_reference", "unqualified"] = "unqualified"


class Session(Strict):
    brief: str = Field(min_length=1, max_length=4000)
    sources: list[str] = Field(max_length=16)
    agent: Literal["local_structured", "hmm-0", "moss-instruct", "moss-thinking"] = (
        "local_structured"
    )
    language: Literal["en", "es"] = "en"
    budget: Budget = Field(default_factory=Budget)
    stop_rule: Literal["budget_or_no_new_evidence"] = "budget_or_no_new_evidence"


class Idea(Strict):
    type: Literal["question", "hypothesis", "experiment", "relation", "critique", "creative"]
    text: str = Field(min_length=1, max_length=4000)
    sources: list[str] = Field(max_length=16)
    author: Literal["human", "local_structured"] = "human"
    status: Literal["draft", "kept", "revised", "discarded", "promoted"] = "draft"
    supersedes: str | None = Field(default=None, pattern=ID)


class Recipe(Strict):
    recipe: Literal["l1", "l2", "l3", "l4", "l5"]
    source: str = Field(pattern=ID)
    effect: Literal["identity", "lowpass", "amplitude_modulation"] = "identity"
    cutoff_hz: float = Field(default=1000.0, ge=20, le=20000)
    modulation_hz: float = Field(default=4.0, ge=0.1, le=50)
    depth: float = Field(default=0.5, ge=0, le=1)
    seconds: float = Field(default=3.0, ge=2, le=10)
    budget: Budget = Field(default_factory=Budget)


class CycleReceipt(Strict):
    recipe_id: str = Field(pattern=ID)
    source: str = Field(pattern=ID)
    state: Literal["completed", "not_executed", "cancelled", "unknown", "failed"]
    physical_model_calls: int = Field(ge=0)
    elapsed_seconds: float = Field(ge=0)
    written_bytes: int = Field(ge=0)
    outcome: str | None = Field(default=None, pattern=ID)
    reason: str = Field(max_length=500)


class CycleAttempt(Strict):
    """One explicit start of a frozen recipe; its terminal state is the receipt that names it."""

    recipe_id: str = Field(pattern=ID)
    source: str = Field(pattern=ID)
    logical_id: str = Field(pattern=ID)
    instance: str = Field(min_length=1, max_length=64)
    deadline_at: str
    seconds: int = Field(ge=1, le=300)
    retry_of: str | None = Field(default=None, pattern=ID)

    @field_validator("deadline_at")
    @classmethod
    def deadline(cls, value):
        return Source.expiration(value)


class CycleDispatch(Strict):
    """Written before a neural child call leaves Khipu, so a restart knows it may have run."""

    attempt_id: str = Field(pattern=ID)
    owner: Literal["oida"]
    route: Literal["/listen-event"]
    model_id: str = Field(min_length=1, max_length=200)
    model_selector: str | None = Field(default=None, max_length=200)
    owner_profile: str = Field(min_length=1, max_length=64)
    request_sha256: str = Field(pattern=ID)


class CycleCancel(Strict):
    """A durable cancellation request; it stops dispatch and never deletes what was committed."""

    attempt_id: str = Field(pattern=ID)
    origin: Literal["user", "transport"]


class ResearchReference(Strict):
    """An exact consulted reference as Oida's research-reference/v1 names it."""

    kind: Literal["sonicfield", "local_passage"]
    reference: str = Field(pattern=r"^(sfref:[a-f0-9]{64}|[a-z0-9][a-z0-9_-]{0,127})$")
    title: str = Field(min_length=1, max_length=300)
    content_sha256: str = Field(pattern=ID)


class ResearchExposure(Strict):
    """Research consulted for a Train record. Consultation never grants training use."""

    target: str = Field(pattern=ID)
    references: list[ResearchReference] = Field(min_length=1, max_length=16)
    use: Literal["consultation"] = "consultation"
    training_permission: Literal["not_granted"] = "not_granted"


class Tie(Strict):
    sources: list[str] = Field(min_length=1, max_length=16)
    recipe_id: str = Field(pattern=ID)
    input_sha256: str = Field(pattern=ID)
    output_sha256: str | None = Field(default=None, pattern=ID)
    origin: Literal["procedural", "model_generated", "unknown"]
    support: Literal["measured", "interpreted", "undetermined"]
    label_status: Literal["unreviewed", "reviewed"] = "unreviewed"
    measured_rms_delta: float | None = None
    supersedes: str | None = Field(default=None, pattern=ID)


class Review(Strict):
    other_target: str | None = Field(default=None, pattern=ID)
    target: str = Field(pattern=ID)
    dimension: Literal[
        "technical_correctness",
        "evidential_grounding",
        "conceptual_fidelity",
        "artistic_usefulness",
    ]
    operation: Literal[
        "accept",
        "correct",
        "prefer_a",
        "both",
        "neither",
        "not_comparable",
        "insufficient",
        "evaluate_result",
    ]
    rationale: str = Field(min_length=1, max_length=4000)
    replacement: str | None = Field(default=None, max_length=4000)
    reviewer_kind: Literal["human"] = "human"
    outcome_visibility: Literal["prospective", "retrospective", "unknown_exposure"]
    prior_outcome_exposure: Literal["yes", "no", "unknown"]
    rubric: Literal["four-dimensions/v1"] = "four-dimensions/v1"


class ExportPreview(Strict):
    track: Literal["g_caption", "o_task", "h_decision"]
    selected: list[str] = Field(max_length=100)
    is_release: Literal[False] = False


MODELS = {
    "source": Source,
    "family-registry": FamilyRegistry,
    "agent-config": AgentConfig,
    "session": Session,
    "idea": Idea,
    "cycle-recipe": Recipe,
    "cycle-receipt": CycleReceipt,
    "cycle-attempt": CycleAttempt,
    "cycle-cancel": CycleCancel,
    "cycle-dispatch": CycleDispatch,
    "research-exposure": ResearchExposure,
    "tie": Tie,
    "review": Review,
    "export-preview": ExportPreview,
}
CONTRACTS = {kind: f"khipu/train-{kind}/v1" for kind in MODELS}


class Turn(Strict):
    author: Literal["human", "local_structured"]
    text: str = Field(min_length=1, max_length=4000)
    evidence: list[str] = Field(max_length=16)
    ladder: Literal["interpreted", "undetermined"]
    configuration: str | None = Field(default=None, pattern=ID)


class SessionRecord(Session):
    logical_id: str = Field(pattern=ID)
    state: Literal["active", "cancelled", "stopped"]
    turns: list[Turn] = Field(max_length=32)
    used_turns: int = Field(ge=0, le=32)
    used_calls: Literal[0]
    dialog_bytes: int = Field(ge=0, le=16777216)
    started_at: str
    configuration: str = Field(pattern=ID)
    instance: str
    stop_reason: str | None


class Measurement(Strict):
    renderer: Literal["train-pcm16-onepole-am/v1"]
    frames: int = Field(ge=1)
    rate: int = Field(ge=8000, le=96000)
    channels: int = Field(ge=1, le=2)
    rms_delta: float = Field(ge=0)
    audio_origin: Literal["procedural"]
    human_listened: Literal[False]


class ReceiptRecord(CycleReceipt):
    measurements: Measurement | None
    # True only when the recipe's listening step ran and returned (L3 since P9).
    full_listening_cycle_complete: bool


class PreviewRow(Strict):
    record_id: str = Field(pattern=ID)
    family_ids: list[str]
    input: dict[str, list[str]]
    review_ids: list[str]
    future_grants: Literal["awaiting_scoped_grant"]
    trainable: Literal[False]


class PreviewRecord(ExportPreview):
    rows: list[PreviewRow] = Field(max_length=100)
    excluded: int = Field(ge=0, le=100)
    trainable: Literal[False]
    gaps: list[str]


RECORD_MODELS = dict(
    MODELS,
    session=SessionRecord,
    **{"cycle-receipt": ReceiptRecord, "export-preview": PreviewRecord},
)


class Workspace(Strict):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,120}$")
    generation: str = Field(min_length=1, max_length=120)


class Record(Strict):
    id: str = Field(pattern=ID)
    contract: str
    kind: str
    workspace: Workspace
    created_at: str
    body: dict
    sources: list[str] = Field(max_length=16)
    parents: list[str] = Field(max_length=200)
    source_bindings: dict[str, str] = Field(max_length=16)
    key_hash: str = Field(pattern=ID)
    request_hash: str = Field(pattern=ID)

    @field_validator("sources", "parents")
    @classmethod
    def identifiers(cls, values):
        return Source.parent_ids(values)

    @field_validator("source_bindings")
    @classmethod
    def bindings(cls, values):
        import re

        if any(not re.fullmatch(ID, v) for pair in values.items() for v in pair):
            raise ValueError("Invalid source binding")
        return values

    @field_validator("created_at")
    @classmethod
    def created(cls, value):
        return Source.expiration(value)
