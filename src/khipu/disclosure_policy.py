"""Audience projections for an export (`centaur/disclosure-projection/v1`).

Finding P0-08. The publication exporter had no audience binding at all. It
emitted the same fields to whoever ran it, and treated any current Akousmata
metadata grant as sufficient authority for everything in the bundle — including
raw claim prose and the governance block, which that grant never covered.

Akousmata already draws the boundary this module reuses: its public projection
is an *allowlist of fields*, and its selected export packs are a different,
owner-chosen thing. The lesson is that permission is scoped to a field set and
an audience, not held as one boolean on a record.

Three projections, and they are genuinely different permissions:

``local``
    The owner reading their own workspace. Everything the exporter can join.
    Never leaves the machine, and is not a publication of any kind.

``editorial``
    A named reviewer under an editorial grant , such as an editorial board. Native
    claim text and governance travel, because the argument is about exactly
    those records, but private configuration, paths and operational scratch do
    not. This is not a public licence and does not become one by being shared.

``public``
    Anyone. Metadata only, matching Akousmata's own public allowlist. Native
    claim prose does **not** travel: it may quote a source, name a place, or
    describe a person, and no metadata grant covers that.

Unknown authority fails closed: an unrecognised audience is refused rather than
resolved to the most permissive thing that still runs.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .audio_release import timestamp
from .export_safety import digest

CONTRACT = "centaur/disclosure-projection/v1"
EDITORIAL_DECISION = "centaur/editorial-disclosure/v1"


class DisclosureError(RuntimeError):
    """The requested disclosure is not authorised, so nothing is written."""


@dataclass(frozen=True)
class Projection:
    """One audience, and exactly what may be said to it."""

    audience: str
    #: Human-readable purpose, recorded in the bundle so a reader knows which
    #: permission produced it.
    purpose: str
    #: Top-level bundle sections this audience may receive.
    sections: frozenset[str]
    #: Whether native claim text travels verbatim.
    native_claim_text: bool
    #: Whether the governance block (absences, decisions, actions) travels.
    governance: bool
    #: Whether audio bytes may be packaged at all, given a current grant.
    media_permitted: bool
    #: Grant states that authorise media for this audience. Never includes
    #: ``unavailable``: being unable to ask is not permission.
    media_grant_states: frozenset[str] = field(default_factory=frozenset)

    def describe(self) -> dict:
        return {
            "contract": CONTRACT,
            "audience": self.audience,
            "purpose": self.purpose,
            "native_claim_text": self.native_claim_text,
            "governance": self.governance,
            "media_permitted": self.media_permitted,
            "media_grant_states": sorted(self.media_grant_states),
            "sections": sorted(self.sections),
            "note": (
                "This bundle names its requested audience. The audience label alone "
                "grants no permission: the owner's field grants, scoped editorial "
                "decision and exact audio approvals are checked separately. No public "
                "licence is implied by an editorial decision."
            ),
        }


_ALL_SECTIONS = frozenset(
    {
        "selection",
        "accounts",
        "claims",
        "assets",
        "governance",
        "relations",
        "reproducibility",
        "extraction",
        "producer",
        "trace",
        "media_manifest",
        "cannot_establish",
    }
)

PROJECTIONS: dict[str, Projection] = {
    "local": Projection(
        audience="local",
        purpose="the owner reading their own workspace; not a publication",
        sections=_ALL_SECTIONS,
        native_claim_text=True,
        governance=True,
        media_permitted=True,
        media_grant_states=frozenset({"granted"}),
    ),
    "editorial": Projection(
        audience="editorial",
        purpose=("a named editorial reviewer under an editorial grant; not a public licence"),
        sections=_ALL_SECTIONS,
        native_claim_text=True,
        governance=True,
        media_permitted=True,
        media_grant_states=frozenset({"granted"}),
    ),
    "public": Projection(
        audience="public",
        purpose="anyone; metadata only, matching Akousmata's public allowlist",
        sections=frozenset({"records"}),
        native_claim_text=False,
        governance=False,
        # A metadata grant is not an audio grant. Public audio needs its own
        # approval, which this exporter has no way to establish, so it refuses.
        media_permitted=False,
        media_grant_states=frozenset(),
    ),
}


def projection_for(audience: str) -> Projection:
    """Resolve an audience, or refuse.

    Fails closed: an unknown audience is an error, never a fallback to the most
    permissive projection that happens to run.
    """
    try:
        return PROJECTIONS[audience]
    except KeyError:
        raise DisclosureError(
            f"Unknown audience {audience!r}. Known audiences are "
            f"{', '.join(sorted(PROJECTIONS))}. An export whose authority cannot be "
            "identified is refused rather than guessed."
        ) from None


def check_media_permitted(
    projection: Projection,
    grant_state: str,
    *,
    asset_id: str,
    releases=None,
    record_id: str | None = None,
    content_sha256: str | None = None,
    record_sha256: str | None = None,
) -> tuple[bool, str]:
    """May this asset's bytes travel to this audience?

    Two independent permissions, and **both** are required.

    Akousmata's grant governs *metadata fields*: ``publication.grant`` takes a
    field list and sanitizes with ``include_audio=False``. Reading it as audio
    permission was the residual half of finding P0-06 — the same conflation one
    level in. So audio also needs a ``centaur/audio-release/v1``: an explicit
    operator authorization naming this asset, this audience, who authorised it,
    when, and on what basis.

    Returns ``(allowed, reason)``. The reason is recorded either way, because
    "withheld", "could not establish permission" and "the record may be
    disclosed but its audio was never released" are different states and a reader
    is entitled to know which one applies.
    """
    if not projection.media_permitted:
        return False, (
            f"the {projection.audience} projection carries no audio; a metadata "
            "grant does not authorise audio disclosure"
        )
    if grant_state == "unavailable":
        return False, (
            "permission could not be established: the grant service could not be "
            "asked. Being unable to ask is not a grant."
        )
    if grant_state not in projection.media_grant_states:
        return False, (
            f"Akousmata reports {grant_state!r} for {asset_id}, which does not "
            f"authorise disclosure to the {projection.audience} audience"
        )

    # The record may be disclosed. Its audio is a separate question.
    if releases is None:
        return False, (
            f"Akousmata holds a current grant for {asset_id}, but no audio releases "
            "were loaded, so audio permission could not be established. A metadata "
            "grant is not an audio grant."
        )
    allowed, reason = releases.permits(
        asset_id,
        projection.audience,
        record_id=record_id,
        content_sha256=content_sha256,
        record_sha256=record_sha256,
    )
    if not allowed:
        return False, reason
    return True, (f"Akousmata holds a current grant for the record, and {reason}")


def decision_scope(bundle: dict, records: list[dict]) -> dict:
    """Approve exact projected content, not a wildcard field or audience switch.

    Only exporter-generated extraction clocks/attempt counters may vary on
    re-extraction. Store digests, watermarks, producer, trace, fields and selected
    identities are bound. A later field or changed byte needs review.
    """
    content = copy.deepcopy(
        {k: v for k, v in bundle.items() if k not in {"exported_at", "disclosure"}}
    )
    extraction = content.get("extraction", {})
    extraction.pop("spread_seconds", None)
    for store in extraction.get("stores", {}).values():
        for key in (
            "taken_at",
            "started_at",
            "completed_at",
            "attempts",
            "source_wal_observed_at_start",
        ):
            store.pop(key, None)
    for attestation in (
        content.get("trace", {}).get("lineage_attestations", {}).get("attestations", [])
    ):
        # This timestamp is generated by lineage_attestation on every export;
        # the source run clocks, relation, locator and origin remain bound.
        attestation.pop("attested_at", None)
    return {
        "records": {r["akousma_id"]: digest(r) for r in records},
        "sections": sorted(content),
        "content_sha256": digest(content),
    }


def check_editorial_decision(path: Path | None, scope: dict) -> dict:
    if path is None:
        raise DisclosureError("editorial export requires an explicit disclosure decision")
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError, TypeError) as exc:
        raise DisclosureError(f"invalid editorial disclosure decision: {exc}") from exc
    return check_editorial_decision_value(raw, scope)


def check_editorial_decision_value(raw, scope: dict) -> dict:
    """The same check for a decision already in memory, e.g. from an owner request body."""
    try:
        if not isinstance(raw, dict):
            raise ValueError("decision must be an object")
        if (
            raw.get("contract") != EDITORIAL_DECISION
            or raw.get("audience") != "editorial"
            or raw.get("state") != "approved"
            or type(raw.get("revision")) is not int
            or raw["revision"] < 1
            or raw.get("scope") != scope
        ):
            raise ValueError("decision is not approved for this exact content and record revision")
        for key in ("decision_id", "authorized_by", "reviewer", "basis"):
            if not isinstance(raw.get(key), str) or not raw[key].strip():
                raise ValueError(f"missing {key}")
        if (
            not timestamp(raw.get("authorized_at"))
            <= datetime.now(UTC)
            < timestamp(raw.get("expires_at"))
        ):
            raise ValueError("decision expired or not yet current")
    except (OSError, ValueError, TypeError) as exc:
        raise DisclosureError(f"invalid editorial disclosure decision: {exc}") from exc
    # Attribution prose stays in the local decision. Do not leak author contacts,
    # rights notes, or unrelated authorization history through the receipt.
    return {
        "contract": raw["contract"],
        "decision_sha256": digest(raw),
        "revision": raw["revision"],
        "scope": scope,
    }
