"""Pure plan preview projection over explicitly supplied owner observations.

This module never reads an owner, starts work or persists state. The coordinator
supplies current preflight/retention/budget observations and the timestamp.
"""

from .authority import resolve_generation_authority
from .run_contracts import RunOptions


def project_preview(
    options: RunOptions,
    *,
    preflight_valid: bool,
    effective_retention: dict,
    refusal_reasons: list[str],
    cloud_budget_remaining_usd=None,
    timestamp: str,
) -> dict:
    refusal_reasons = list(refusal_reasons)
    source = options.source
    source_window = {
        "kind": source.kind,
        "ref": source.ref,
        "label": source.label,
        "start_seconds": getattr(source, "start_seconds", 0.0),
        "seconds": getattr(source, "seconds", 10.0),
        "duration": getattr(source, "seconds", 10.0),
    }

    aperture_data = source.aperture.model_dump() if getattr(source, "aperture", None) else None

    # Four states, kept apart. Passing preflight means the owner lists the
    # route and would admit it now; it does not mean anyone qualified this
    # model for a named task, and it certainly does not mean it ran here.
    # Qualification and use belong to the register and to History.
    # A disabled transport can be refused before any owner catalog is read.
    unverified_pin = source.harness is not None and not preflight_valid
    catalogue_state = (
        "available_in_runtime"
        if preflight_valid
        else ("unverified" if unverified_pin else "listed")
    )
    pins = {
        pin.role: pin.model_dump()
        for pin in (source.harness, options.reasoning_harness, options.decision_harness)
        if pin is not None
    }
    listener = "cosmoaudition" if source.kind == "cosmic" else "oida"
    model_route = {
        "route_preset": source.route_preset,
        "listening_mode": source.listening_mode,
        "model_id": source.model_id,
        "audio_model": source.audio_model.model_dump()
        if getattr(source, "audio_model", None)
        else None,
        "deployment_owner": source.harness.harness_id if source.harness else listener,
        "catalogue_state": catalogue_state,
        "states": {
            "listed": None if unverified_pin else True,
            "available_in_runtime": preflight_valid,
            "qualified_for_task": None,
            "used_in_case": None,
        },
        "states_note": (
            "Listed and available are answered by the owner catalogue at this moment. "
            "Qualified for a named task and used in a selected case are answered by the "
            "claim register and by History; a preview cannot know either."
        ),
    }

    authority_mode = (
        "deterministic_policy"
        if options.provider_id == "local_structured"
        else "model_proposed_admitted"
    )
    reasoning_plan = {
        "enabled": options.reasoning,
        "provider_id": options.provider_id,
        "model_id": options.model_id,
        "context": options.reasoning_context,
        "authority_mode": authority_mode,
    }

    auth_preview = resolve_generation_authority(
        options=options,
        run_initiator=options.initiator_class,
        execution_state="proposed",
    )

    generation_plan = {
        "mode": options.generation,
        "model": options.generation_model,
        "edit": options.generation_edit,
        "review_setting": options.review_generation,
        "input_requirements": (
            "retained_audio_clip"
            if options.generation == "audio"
            else ("memory_record" if options.generation == "memory" else "none")
        ),
    }
    if (
        options.generation == "audio"
        and not options.generation_audio_keys
        and (options.retention_mode == "do_not_preserve" or source.kind == "cosmic")
    ):
        refusal_reasons.append("Sound variation requires retained audio clip")

    # Bounds belong to the program that will run this, not to the preview.
    # A single admitted operation has no loop budget, and saying otherwise
    # would put a number on screen that governs nothing.
    budgets = {
        "scope": "single admitted operation",
        "time_limit_seconds": None,
        "max_operations": None,
        "cloud_budget_remaining_usd": cloud_budget_remaining_usd,
        "note": (
            "Loop, Chain and Swarm carry their own time, operation and territory "
            "bounds. This preview describes one operation."
        ),
    }

    status = "refused" if refusal_reasons else "admissible"
    explanations = (
        refusal_reasons
        if refusal_reasons
        else ["All owner routes, apertures, and models admitted for execution."]
    )

    # S08 / CAP-009: Explicit Three-Way Traffic Classification
    source_traffic = "context" if source.kind == "cosmic" else "audio"
    traffic_classification = {
        "audio": {
            "present": source_traffic == "audio" or options.generation == "audio",
            "streams": [
                {
                    "kind": "intake_sound_bytes",
                    "traffic_type": "audio",
                    "source_kind": source.kind,
                    "role": "Sound waveform admitted to analysis/transformation",
                }
            ]
            if source_traffic == "audio"
            else [],
            "guarantee": "Only raw audio bytes or admitted temporal sound windows are classified as audio.",
        },
        "context": {
            "present": options.reasoning or source_traffic == "context",
            "streams": (
                [
                    {
                        "kind": "reasoning_context",
                        "traffic_type": "context",
                        "context_mode": options.reasoning_context,
                        "role": "Account, analysis receipt, or text supplied to planner/model",
                    }
                ]
                if options.reasoning
                else []
            )
            + (
                [
                    {
                        "kind": "nonacoustic_observation_series",
                        "traffic_type": "context",
                        "source_ref": source.ref,
                        "role": "Nonacoustic observation account supplied as reasoning context",
                    }
                ]
                if source_traffic == "context"
                else []
            ),
            "guarantee": "A model reading a report has not received source audio. Nonacoustic observations are not acoustic measurements.",
        },
        "control": {
            "present": True,
            "streams": [
                {
                    "kind": "action_authority",
                    "traffic_type": "control",
                    "initiator": options.initiator_class,
                    "role": "Configuration, dispatch trigger, stop policy, or parameter schedule",
                }
            ],
            "guarantee": "A control receipt has not proved a sound was heard.",
        },
        "note": (
            "These are the traffic kinds this configuration would produce. "
            "What actually crossed is in the run's receipts."
        ),
    }

    return {
        "contract": "centaur/plan-preview/v1",
        "status": status,
        "refusal_reasons": refusal_reasons,
        "source_window": source_window,
        "aperture": aperture_data,
        "model_route": model_route,
        **({"harnesses": pins} if pins else {}),
        **({"reasoning_effort": options.reasoning_effort} if options.reasoning_effort else {}),
        **({"decision_effort": options.decision_effort} if options.decision_effort else {}),
        "effective_retention": effective_retention,
        "reasoning": reasoning_plan,
        "generation": generation_plan,
        "action_authority": auth_preview,
        "budgets": budgets,
        "traffic_classification": traffic_classification,
        "availability_explanations": explanations,
        "timestamp": timestamp,
    }
