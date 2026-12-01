"""Deprecated historical schema fixture, NOT a runtime permission boundary.

Production evidence is assembled and disclosed by Oída's routing service.
This compatibility helper is retained only for old schema/fixture consumers.

A bundle is a read-only, hashed assembly of what one decision or reasoning
task is allowed to see: attributed interpretation passes, honest absences and
disagreements, quantitative module outputs, relation/retrieval candidates and
comparison records. Nothing is rewritten: the bundle references existing
records exactly as the owners retain them, and every item is re-verified at
assembly time — a record the owner no longer returns is dropped with a note,
never silently included.
"""

from __future__ import annotations

import hashlib
import json
import warnings
from datetime import UTC, datetime

BUNDLE_CONTRACT = "telar/evidence-bundle/v1"
MAX_ITEMS = 24
MAX_TEXT = 600


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _canon(value) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _text(value, limit=MAX_TEXT) -> str | None:
    text = str(value or "").strip()
    return text[:limit] if text else None


def build_bundle(call, record_id: str, *, retrieval=None, comparison_ids=()) -> dict:
    """One bundle over the record the owner currently exposes.

    ``call(owner, path)`` is the runner's bounded owner read. Visibility and
    retention are rechecked here: a revoked record yields no items, not an
    empty placeholder that pretends to be evidence.
    """
    warnings.warn(
        "build_bundle is a historical fixture; use Oída routing evidence for runtime decisions",
        DeprecationWarning,
        stacklevel=2,
    )
    try:
        record = call("akousmata", "/api/records/" + record_id)["record"]
    except Exception as exc:
        raise ValueError(
            f"The record behind this decision is unavailable ({type(exc).__name__}); "
            "no evidence bundle was built"
        ) from exc
    if not isinstance(record, dict):
        raise ValueError("The record behind this decision is not a retained Auditum")
    items: list[dict] = []
    auditum = record.get("auditum") if isinstance(record.get("auditum"), dict) else {}
    listenings = auditum.get("listenings") or []
    for listening in listenings[:8]:
        if not isinstance(listening, dict):
            continue
        items.append(
            dict(
                kind="interpretation",
                ref=str(
                    listening.get("listening_id")
                    or listening.get("listening_pass_ref")
                    or record_id
                )[:120],
                record_id=record_id,
                attributed_to=_text(listening.get("listener_id") or listening.get("listener_type")),
                text=None,
                report_namespace=_text(listening.get("report_namespace")),
                route=_text(listening.get("route"), 80),
            )
        )
    for absence in (auditum.get("honest_absences") or [])[:6]:
        if not isinstance(absence, dict):
            continue
        items.append(
            dict(
                kind="absence",
                ref=str(absence.get("id") or "")[:120] or "absence",
                record_id=record_id,
                attributed_to=_text(absence.get("attributed_to")),
                text=_text(absence.get("note") or absence.get("subject")),
            )
        )
    for disagreement in (auditum.get("disagreements") or [])[:8]:
        if not isinstance(disagreement, dict):
            continue
        items.append(
            dict(
                kind="contradiction",
                ref=str(disagreement.get("id") or "")[:120] or "disagreement",
                record_id=record_id,
                text=_text(disagreement.get("note") or disagreement.get("summary")),
            )
        )
    modules = record.get("listening")
    if isinstance(modules, dict):
        for name, payload in list(modules.items())[:6]:
            module = payload.get("payload", payload) if isinstance(payload, dict) else {}
            summary = module.get("claim_summary") if isinstance(module, dict) else None
            measured = (summary or {}).get("measured") if isinstance(summary, dict) else None
            if isinstance(measured, list) and measured:
                items.append(
                    dict(
                        kind="analysis",
                        ref=f"{name}",
                        record_id=record_id,
                        attributed_to=_text(name, 80),
                        text=_text(
                            measured[0].get("statement")
                            if isinstance(measured[0], dict)
                            else measured[0]
                        ),
                    )
                )
    for identifier in list(dict.fromkeys(comparison_ids or []))[:6]:
        if identifier == record_id:
            continue
        try:
            other = call("akousmata", "/api/records/" + str(identifier))["record"]
        except Exception:
            # A comparison record the owner no longer exposes is dropped with
            # a note; the bundle never pretends a comparison exists.
            items.append(
                dict(
                    kind="comparison",
                    ref=str(identifier)[:120],
                    record_id=str(identifier)[:120],
                    text=None,
                    note="comparison record unavailable at assembly time",
                )
            )
            continue
        items.append(
            dict(
                kind="comparison",
                ref=str(other.get("akousma_id") or identifier)[:120],
                record_id=str(other.get("akousma_id") or identifier)[:120],
                attributed_to=None,
                text=_text(other.get("summary")),
            )
        )
    results = (retrieval or {}).get("results") or []
    if (retrieval or {}).get("status") == "complete":
        for row in results[:6]:
            items.append(
                dict(
                    kind="retrieval",
                    ref=str(row.get("library_key") or row.get("record_id") or "")[:120],
                    record_id=str(row.get("record_id") or "")[:120] or None,
                    text=_text(row.get("title") or row.get("basis")),
                    note="acoustic resemblance hypothesis; not an identity",
                )
            )
    items = items[:MAX_ITEMS]
    body = dict(
        contract=BUNDLE_CONTRACT,
        record_id=record_id,
        items=items,
    )
    sha256 = hashlib.sha256(_canon(body).encode()).hexdigest()
    body["sha256"] = sha256
    body["ref"] = f"bundle-{sha256[:16]}"
    body["created_at"] = _now()
    return body
