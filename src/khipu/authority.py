"""Action authority and decision receipts for Khipu.

Decouples context references from execution authorization and records
initiator class, execution states, and independent execution branches.
Adheres to `centaur/action-authority/v1` and `centaur/decision-receipt/v1`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

InitiatorClass = Literal[
    "operator_manual",
    "deterministic_policy",
    "model_proposed_admitted",
    "schedule_program_dispatch",
]

ExecutionState = Literal[
    "proposed",
    "admitted",
    "dispatched",
    "scheduled",
    "rendered",
    "human_playback",
    "refused",
    "cancelled",
    "error",
]

# What an account's presence in an operation amounts to. Khipu can record
# that something was eligible and that it was delivered. Whether delivery changed
# the outcome is a comparison, not a receipt, so no value here asserts influence.
ContextLinkage = Literal[
    "configured_eligibility",
    "delivered_context",
    "unlinked",
]


def now() -> str:
    return datetime.now(UTC).isoformat()


def operation_id(operation_type: str, run_id: str | None) -> str:
    """A stable identifier, derived from the run rather than from the clock."""
    if run_id:
        return f"op_{operation_type}_{run_id}"
    # No run to derive from: say so rather than minting a timestamp that looks
    # like an identity and changes on every call.
    return f"op_{operation_type}_unidentified"


def create_action_authority(
    *,
    operation_type: Literal["listening", "memory", "retrieval", "reasoning", "generation"],
    initiator_class: InitiatorClass,
    execution_state: ExecutionState = "admitted",
    authority_source: str = "operator_manual",
    context_linkage: ContextLinkage = "unlinked",
    decision_id: str | None = None,
    decision_summary: str | None = None,
    decision_action: str | None = None,
    is_authorizing: bool = False,
    independent_branch: bool = False,
    operation_id: str | None = None,
    detail: str | None = None,
) -> dict[str, Any]:
    """Create a structured action authority record adhering to centaur/action-authority/v1."""
    record: dict[str, Any] = {
        "contract": "centaur/action-authority/v1",
        "operation_id": operation_id or f"op_{operation_type}_unidentified",
        "operation_type": operation_type,
        "initiator_class": initiator_class,
        "authority_source": authority_source,
        "execution_state": execution_state,
        "context_linkage": context_linkage,
        "is_authorizing": is_authorizing,
        "independent_branch": independent_branch,
        "created_at": now(),
        "updated_at": now(),
    }
    if decision_id:
        record["decision_ref"] = {
            "decision_id": decision_id,
            "decision_summary": decision_summary,
            "action": decision_action,
            "linkage": context_linkage,
            "is_authorizing": is_authorizing,
        }
    else:
        record["decision_ref"] = None

    if detail:
        record["detail"] = detail

    return record


def create_decision_receipt(
    *,
    decision_id: str,
    action: str,
    initiator_class: InitiatorClass = "model_proposed_admitted",
    execution_state: ExecutionState = "proposed",
    summary: str = "",
    is_authorizing: bool = False,
    context_linkage: ContextLinkage = "unlinked",
    reason: str | None = None,
    refusal_reason: str | None = None,
    independent_branches: list[dict[str, Any]] | None = None,
    # T1 additive routing attribution. All optional; receipts written before
    # these fields existed read unchanged, and absent stays absent (never
    # fabricated for providers that do not report a model).
    provider_id: str | None = None,
    requested_model_id: str | None = None,
    actual_model_id: str | None = None,
    proposal_ref: str | None = None,
    routing_basis: str | None = None,
) -> dict[str, Any]:
    """Create a typed decision receipt adhering to centaur/decision-receipt/v1."""
    receipt: dict[str, Any] = {
        "contract": "centaur/decision-receipt/v1",
        "decision_id": decision_id,
        "action": action,
        "initiator_class": initiator_class,
        "execution_state": execution_state,
        "summary": summary,
        "is_authorizing": is_authorizing,
        "context_linkage": context_linkage,
        "independent_branches": independent_branches or [],
        "created_at": now(),
    }
    if reason:
        receipt["reason"] = reason
    if refusal_reason:
        receipt["refusal_reason"] = refusal_reason
    if provider_id:
        receipt["provider_id"] = provider_id
    if requested_model_id:
        receipt["requested_model_id"] = requested_model_id
    if actual_model_id:
        receipt["actual_model_id"] = actual_model_id
    if proposal_ref:
        receipt["proposal_ref"] = proposal_ref
    if routing_basis:
        receipt["routing_basis"] = routing_basis
    return receipt


def resolve_generation_authority(
    *,
    options: Any,
    run_initiator: InitiatorClass | None = None,
    chain: dict[str, Any] | None = None,
    decision_id: str | None = None,
    decision_summary: str | None = None,
    execution_state: ExecutionState = "dispatched",
) -> dict[str, Any]:
    """Resolve action authority for the generation stage.

    Decouples deterministic stop from configured generation:
    When situated reasoning decides 'stop' (or any non-generation action), but
    the operator configured options.generation != 'off', generation executes
    as an INDEPENDENT BRANCH authorized by operator_manual (or program dispatch),
    with the reasoning decision acting strictly as delivered context, NOT authorization.
    """
    base_initiator: InitiatorClass = run_initiator or "operator_manual"
    last_decision = None
    if chain and chain.get("decisions"):
        last_decision = chain["decisions"][-1]

    decision_action = (
        last_decision.get("action") if last_decision and isinstance(last_decision, dict) else None
    )

    if decision_id and decision_action == "generate":
        # The model proposed; the host admitted. Authority is the admission,
        # never the proposal, and a proposal that was followed is not evidence
        # that it changed anything: showing influence needs a comparison.
        return create_action_authority(
            operation_type="generation",
            initiator_class="model_proposed_admitted",
            execution_state=execution_state,
            authority_source="host_admission",
            context_linkage="delivered_context",
            decision_id=decision_id,
            decision_summary=decision_summary,
            decision_action="generate",
            is_authorizing=False,
            independent_branch=False,
            detail=(
                "A model proposed generation and the host admitted it under operator "
                "policy. The proposal is delivered context; the admission is the authority."
            ),
        )

    if decision_id:
        # Situated reasoning completed with a non-generate decision (e.g. stop),
        # but operator configured generation is executing.
        # This is an INDEPENDENT BRANCH authorized by operator manual configuration.
        return create_action_authority(
            operation_type="generation",
            initiator_class=base_initiator,
            execution_state=execution_state,
            authority_source=str(base_initiator),
            context_linkage="delivered_context",
            decision_id=decision_id,
            decision_summary=decision_summary,
            decision_action=decision_action or "stop",
            is_authorizing=False,
            independent_branch=True,
            detail=(
                f"Generation executed as an independent branch authorized by {base_initiator}. "
                f"Reasoning decision '{decision_action or 'stop'}' provided delivered context only."
            ),
        )

    # Generation configured directly without situated reasoning chain
    return create_action_authority(
        operation_type="generation",
        initiator_class=base_initiator,
        execution_state=execution_state,
        authority_source=str(base_initiator),
        context_linkage="configured_eligibility",
        decision_id=None,
        decision_summary=None,
        decision_action=None,
        is_authorizing=False,
        independent_branch=False,
        detail=f"Generation authorized directly by {base_initiator} configuration.",
    )
