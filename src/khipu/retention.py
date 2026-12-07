"""Retention and re-listening lifecycle contracts and helpers for Khipu.

Adheres to 'centaur/effective-retention/v1' and 'centaur/retention-receipt/v1'.
Defines three explicit operator modes:
  - "preserve": durable library clip retained with provenance for repeated passes
  - "temp_buffer": bounded working window retained only for buffer TTL
  - "do_not_preserve": temporary processing only, audio disposed after required use
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

LOGGER = logging.getLogger(__name__)

RetentionMode = Literal["preserve", "temp_buffer", "do_not_preserve"]


def calculate_buffer_ttl(seconds: float | None) -> float:
    """Calculate buffer TTL as max(60.0, 2.0 * listened_seconds)."""
    listened = float(seconds or 10.0)
    return max(60.0, 2.0 * listened)


def resolve_effective_retention(
    requested_mode: RetentionMode | str | None,
    source: Any,
    source_constraint: str | None = None,
    buffer_ttl: float | None = None,
    call: Any = None,
) -> dict[str, Any]:
    """Derive versioned effective retention policy from operator choice, source constraints, and bounds.

    Returns a dict adhering to 'centaur/effective-retention/v1'.
    """
    mode: RetentionMode
    if requested_mode in ("preserve", "temp_buffer", "do_not_preserve"):
        mode = requested_mode  # type: ignore[assignment]
    elif getattr(source, "retain_library_audio", True):
        mode = "preserve"
    else:
        mode = "do_not_preserve"

    source_kind = getattr(source, "kind", "file")
    source_ref = getattr(source, "ref", "")
    source_label = getattr(source, "label", "")
    source_seconds = getattr(source, "seconds", 10.0)

    # If constraint not passed directly, query via call if available
    if source_constraint is None and call is not None:
        if source_kind == "radio":
            try:
                sources = call("/sources/capture").get("sources", [])
                found = next((s for s in sources if s.get("id") == source_ref), None)
                if found is not None:
                    source_constraint = found.get("retention")
            except Exception as exc:
                LOGGER.debug(
                    "retention: the source's constraint is unread (%s)", type(exc).__name__
                )
        elif source_kind == "microphone":
            try:
                state = call(f"/inputs/{source_ref}/status")
                source_constraint = state.get("source_type")
            except Exception as exc:
                LOGGER.debug("retention: the input's status is unread (%s)", type(exc).__name__)

    status: Literal["admitted", "constrained", "refused"] = "admitted"
    effective_mode: RetentionMode = mode
    reason: str = "Admitted under operator request"

    # Source-specific constraints
    if source_kind == "radio" and source_constraint == "temp_only":
        if mode == "preserve":
            status = "constrained"
            effective_mode = "temp_buffer"
            reason = "Radio permits temporary capture only; durable library preservation is refused"
        else:
            status = "admitted"
            effective_mode = mode
            reason = "Admitted under radio temporary-only constraints"

    elif source_kind == "radio" and source_constraint == "research_sample":
        status = "admitted"
        effective_mode = mode
        reason = (
            "Admitted: this station is opted in to research samples; preserving keeps the "
            "exact listened input in Oída, local only, until it expires"
            if mode == "preserve"
            else "Admitted under radio research-sample constraints"
        )

    elif source_kind == "microphone" and source_constraint == "system_output":
        if mode == "preserve":
            status = "constrained"
            effective_mode = "temp_buffer"
            reason = "System output permits temporary audio only; durable library preservation is refused"
        else:
            status = "admitted"
            effective_mode = mode
            reason = "Admitted under system output temporary-only constraints"

    # Determine persistence and location class
    ttl_seconds: float | None = None
    available_until: str | None = None
    source_audio_persists: bool = False
    relistening_supported: bool = False

    research = source_kind == "radio" and source_constraint == "research_sample"
    if effective_mode == "preserve":
        location_class = "research_sample" if research else "library"
        source_audio_persists = True
        relistening_supported = True
    elif effective_mode == "temp_buffer":
        location_class = "temp_buffer"
        ttl = (
            buffer_ttl
            if (buffer_ttl is not None and buffer_ttl > 0)
            else calculate_buffer_ttl(source_seconds)
        )
        ttl_seconds = round(ttl, 1)
        now_utc = datetime.now(UTC)
        available_until = (now_utc + timedelta(seconds=ttl_seconds)).isoformat()
        source_audio_persists = True
        relistening_supported = True
    else:  # do_not_preserve
        location_class = "ephemeral"
        source_audio_persists = False
        relistening_supported = False

    enforcement = (
        "owner-managed research sample: Oída keeps the exact listened input, local only, "
        "and deletes it when its retention elapses"
        if effective_mode == "preserve" and research
        else "owner-managed Library copy"
        if effective_mode == "preserve"
        else (
            "declared by Khipu; no owner enforces this lifetime, so treat it as a "
            "stated intention rather than a guarantee"
            if effective_mode == "temp_buffer"
            else "processing only; temporary files may exist until the owner disposes of them"
        )
    )
    return {
        "contract": "centaur/effective-retention/v1",
        "enforcement": enforcement,
        "requested_mode": mode,
        "effective_mode": effective_mode,
        "status": status,
        "reason": reason,
        "source_kind": source_kind,
        "source_ref": source_ref,
        "source_label": source_label,
        "segment_id": None,
        "ttl_seconds": ttl_seconds,
        "available_until": available_until,
        "location_class": location_class,
        "source_audio_persists": source_audio_persists,
        "numeric_derivatives_persist": True,
        "account_metadata_persists": True,
        "relistening_supported": relistening_supported,
        "external_original": source_kind == "file",
    }


def create_retention_receipt(
    effective: dict[str, Any],
    status: Literal["retained", "declared_buffer", "unverified", "unsettled"],
    detail: str,
    retained_clip_id: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """State what custody Khipu can actually vouch for.

    Khipu orchestrates; Oída and Akousmata hold the bytes. So a receipt
    says ``retained`` only when a managed clip was found and named, and
    ``unverified`` when the working audio's disposal belongs to an owner that
    did not report it. A deletion nobody confirmed is not a deletion.
    """
    receipt: dict[str, Any] = {
        "contract": "centaur/retention-receipt/v1",
        "status": status,
        "written_at": datetime.now(UTC).isoformat(),
        "detail": detail,
        "requested_mode": effective.get("requested_mode"),
        "effective_mode": effective.get("effective_mode"),
        "retained_clip_id": retained_clip_id,
        "available_until": effective.get("available_until"),
        "external_original_intact": bool(effective.get("external_original")),
        "verified_by": "station" if status == "retained" else None,
    }
    if error:
        receipt["error"] = error
    return receipt


def is_buffer_expired(available_until: str | None) -> bool:
    """Check if a temporary buffer's expiration timestamp has passed."""
    if not available_until:
        return True
    try:
        expires = datetime.fromisoformat(available_until)
        return datetime.now(UTC) > expires
    except Exception as exc:
        LOGGER.debug("retention: an unreadable expiry counts as expired (%s)", type(exc).__name__)
        return True
