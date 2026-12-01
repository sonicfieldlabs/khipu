"""Attesting a join that a stored record does not carry (`centaur/lineage-attestation/v1`).

Finding P1-02, second half. Oída can now be told a listening's lineage when the
record is written (``apply_declared_lineage``). That fixes records made from now
on. It does nothing for the ones already stored — and those are the ones the
paper argues from.

The retained Answer case is the example: ``akm_01M2K0ED…`` reviewed a sound
generated from ``akm_01M2K0DR…``, and both were written with
``parent_akousma_ids: []``. The join exists, in Khipu's run receipt. It is
simply not in either record.

Project rule 7 settles what may be done about that: **never rewrite a dated
record, a stored receipt or an attestation to match a later decision.** So the
records are left exactly as they were written, and Khipu states the join
separately, in its own voice, with the receipt it read and the date it said so.

An attestation is therefore a weaker and more honest object than owner-native
lineage, and it says which it is. A reader can tell the difference between "the
owner recorded this kinship when it wrote the record" and "Khipu noticed
afterwards that its run receipt implied one". Those are different evidence, and
collapsing them would be the same error as calling a derived edge recorded.

Nothing here writes to any owner store.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

CONTRACT = "centaur/lineage-attestation/v1"


class AttestationError(ValueError):
    """The join could not be attested, so it is not."""


@dataclass(frozen=True)
class LineageAttestation:
    """One stated kinship between two records that neither record carries."""

    child_record_id: str
    parent_record_id: str
    relation: str
    basis_run_id: str
    basis_locator: str
    attested_at: str
    note: str

    def as_dict(self) -> dict:
        return {
            "contract": CONTRACT,
            "child_record_id": self.child_record_id,
            "parent_record_id": self.parent_record_id,
            "relation": self.relation,
            "basis": {
                "run_id": self.basis_run_id,
                "locator": self.basis_locator,
                # The word that keeps this honest. An attestation is Khipu
                # reading its own receipt after the fact, not the owner recording
                # kinship at the moment it wrote the record.
                "origin": "deterministic_derived",
                "authority": "Khipu",
            },
            "attested_at": self.attested_at,
            "supersedes_owner_record": False,
            "note": self.note,
        }


def attest_generated_descendant(run: dict) -> LineageAttestation | None:
    """Attest the generated-sound join a run receipt records, if it has one.

    Returns None when the run has no such join — which is the common case and not
    a defect. Raises only when a run *claims* a review but cannot support it, so
    a malformed receipt cannot produce a half-stated kinship.
    """
    results = run.get("results") or {}
    review = results.get("generation_review")
    if not isinstance(review, dict):
        return None

    child = review.get("record_id")
    parent = review.get("parent_record_id")
    if not child and not parent:
        return None
    if not child or not parent:
        raise AttestationError(
            f"run {run.get('id')!r} records a generation review naming only "
            f"{'a child' if child else 'a parent'}. A kinship with one end is not "
            "attested; it is guessed."
        )
    if child == parent:
        raise AttestationError(
            f"run {run.get('id')!r} names the same record as both the review and "
            "its parent; a record cannot descend from itself"
        )

    return LineageAttestation(
        child_record_id=str(child),
        parent_record_id=str(parent),
        # The akousma vocabulary's word for this: the review is a response to the
        # account whose sound it describes.
        relation="response_to",
        basis_run_id=str(run.get("id")),
        basis_locator=f"runs[{run.get('id')}].results.generation_review",
        attested_at=datetime.now(UTC).isoformat(),
        note=(
            "The child record reviewed a sound generated from the parent account. "
            "Both records were written with an empty parent_akousma_ids, so this "
            "kinship is stated by Khipu from its run receipt and is not "
            "owner-native lineage. Neither record was modified. Records written "
            "after 15 September 2026 carry their lineage directly, because Oída "
            "can now be told it at the time of writing."
        ),
    )


def attest_all(runs: list[dict]) -> dict:
    """Attest every generated-descendant join in these runs.

    Failures are collected rather than raised, so one malformed receipt does not
    hide the attestations the rest support — but they are reported, never dropped.
    """
    attestations: list[dict] = []
    refused: list[dict] = []
    for run in runs:
        try:
            attestation = attest_generated_descendant(run)
        except AttestationError as exc:
            refused.append({"run_id": run.get("id"), "reason": str(exc)})
            continue
        if attestation is not None:
            attestations.append(attestation.as_dict())

    return {
        "contract": CONTRACT,
        "attestations": attestations,
        "refused": refused,
        "count": len(attestations),
        "note": (
            "Additive. No owner record was read for this beyond Khipu's own "
            "run receipts, and none was written. An attestation is evidence that "
            "Khipu joined two records after the fact; it is not a claim that "
            "the owner recorded the kinship."
        ),
    }
