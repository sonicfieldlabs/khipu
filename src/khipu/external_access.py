"""Khipu disclosure checks. A selected model, a budget and source consent are separate."""

import math
from typing import Literal

from fastapi import HTTPException
from pydantic import ConfigDict, Field

from .model_contracts import Contract
from .preparation import LOCAL_AUDIO


class ExternalAccess(Contract):
    """Additional grants for one source. Raw audio still needs its own source switch."""

    model_config = ConfigDict(frozen=True)
    kind: Literal["file", "radio", "microphone", "library", "simulated", "cosmic"]
    ref: str = Field(min_length=1, max_length=4096)
    speech: bool = False
    text: bool = False
    memory: bool = False
    web: bool = False


def require_rights(kind, ref):
    if kind == "cosmic":
        raise HTTPException(400, "Cosmic signals cannot be dispatched to cloud audio providers")
    if kind == "radio":
        from .source_registry import Refused, require

        try:
            require(ref, "external_processing")
        except Refused as exc:
            raise HTTPException(403, "Radio terms do not permit external processing") from exc


def require_access(source, *scopes):
    require_rights(source.kind, source.ref)
    access = source.external
    if access and (access.kind, access.ref) != (source.kind, source.ref):
        raise HTTPException(403, "External permission belongs to a different source")
    for scope in scopes:
        if scope == "audio":
            if source.allow_external_audio is not True:
                if source.kind == "microphone":
                    raise HTTPException(
                        400, "Live microphone input requires explicit external audio permission"
                    )
                raise HTTPException(403, "This source requires explicit external audio permission")
        elif not access or getattr(access, scope) is not True:
            raise HTTPException(403, f"This source requires explicit external {scope} permission")


def same_source(source, **update):
    """Keep grants when resolving a device or retained excerpt of this same listening."""
    if access := source.external:
        require_access(source)
        update["external"] = access.model_copy(
            update={key: update[key] for key in ("kind", "ref") if key in update}
        )
    return source.model_copy(update=update)


def remote_audio_row(row):
    provider = (row.get("audio_model") or {}).get("provider_id")
    usage = (row.get("capability") or {}).get("usage") or {}
    return (provider is not None and provider not in LOCAL_AUDIO) or "external" in (
        row.get("locality"),
        usage.get("execution"),
    )


def external_audio(source, controls=None):
    if source.harness and source.harness.harness_id != "oida":
        return True
    if source.audio_model:
        if source.audio_model.provider_id not in LOCAL_AUDIO:
            return True
        if controls:
            for row in controls["models"]:
                if row.get("audio_model") == source.audio_model.model_dump():
                    if remote_audio_row(row):
                        return True
    return False


def check_audio(source, controls=None, *, informed=False):
    if (
        source.model_id
        and controls
        and any(
            row.get("id") == source.model_id and row.get("available") and remote_audio_row(row)
            for row in controls["models"]
        )
    ):
        raise HTTPException(403, "Select an explicit audio deployment for external listening")
    if not external_audio(source, controls):
        return False
    # A route name cannot establish that the window is free of voices.
    require_access(source, "audio", "speech")
    if source.focus_question or source.context_refs or informed:
        require_access(source, "text")
    if source.context_refs or informed:
        require_access(source, "memory")
    return True


def check_budget(budget):
    if budget.get("enabled", (budget.get("config") or {}).get("enabled")) is not True:
        raise HTTPException(400, "Cloud trial budget is not enabled")
    remaining = budget.get("remaining_usd", (budget.get("balance") or {}).get("remaining_usd"))
    if type(remaining) not in (float, int) or not math.isfinite(remaining) or remaining <= 0:
        raise HTTPException(400, "Cloud trial budget is exhausted or unavailable")


def text_locality(provider, call):
    # Ollama can point at a remote host. The provider name is insufficient.
    if provider == "ollama" and call:
        catalog = call("/reasoning/workspace/options")
        return next(
            (r.get("locality") for r in catalog.get("providers", []) if r.get("id") == provider),
            None,
        )
    return None


def remote_text(provider, model=None, locality=None):
    # An absent or unknown observation cannot make a hosted endpoint local.
    if provider == "ollama":
        return locality != "local" or not model or str(model).strip().lower().endswith("cloud")
    if locality in {"external", "unknown"} or str(model).lower().endswith(":cloud"):
        return True
    return provider not in {
        "akouo",
        "rules",
        "local_structured",
        "local_ecology",
    }


def check_text(source, provider, model, *, context=None, decision=None, locality=None):
    context = context or {}
    if context.get("web"):
        require_access(source, "web", "text")
    if not remote_text(provider, model, locality):
        return
    if decision is not None and decision.get("allow_external_text") is not True:
        raise HTTPException(403, "Enable external text for this decision provider")
    # Situated and routing packets may include speech and the current stored account.
    require_access(source, "text", "speech")
    if context.get("memories") or decision is not None or source.context_refs:
        require_access(source, "memory")
    if not model or not str(model).strip():
        raise HTTPException(409, "Select the external text model explicitly")


def check_policy(source, policy, *, call=None):
    if policy.get("enabled"):
        check_text(
            source,
            policy.get("provider_id"),
            policy.get("model_id"),
            context=policy.get("context"),
            locality=text_locality(policy.get("provider_id"), call),
        )
    decision = policy.get("decision") or {}
    if decision.get("enabled"):
        # Legacy radio loops use AKOÚŌ when their stored decision lacks a provider.
        check_text(
            source,
            decision.get("provider_id") or "akouo",
            decision.get("model_id"),
            locality=text_locality(decision.get("provider_id"), call),
            decision=decision,
        )
        if decision.get("fallback") == "provider":
            check_text(
                source,
                decision.get("fallback_provider_id"),
                decision.get("fallback_model_id"),
                locality=text_locality(decision.get("fallback_provider_id"), call),
                decision=decision,
            )
