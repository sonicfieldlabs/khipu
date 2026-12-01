"""Finding P1-02, second half: attesting a join a stored record does not carry.

Oída can now be told a listening's lineage when the record is written. That fixes
records made from now on and does nothing for the ones already stored — which are
the ones the paper argues from. Rule 7 forbids rewriting them, so the Central
states the join separately, in its own voice.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.lineage_attestation import (  # noqa: E402
    CONTRACT,
    AttestationError,
    attest_all,
    attest_generated_descendant,
)

PARENT = "akm_parent"
CHILD = "akm_child"


def _run(review, run_id="run-1"):
    return {"id": run_id, "results": {"generation_review": review}}


def test_a_run_with_no_review_attests_nothing():
    assert attest_generated_descendant({"id": "run-1", "results": {}}) is None


def test_the_join_is_attested_with_the_receipt_it_was_read_from():
    attestation = attest_generated_descendant(
        _run({"record_id": CHILD, "parent_record_id": PARENT})
    ).as_dict()

    assert attestation["contract"] == CONTRACT
    assert attestation["child_record_id"] == CHILD
    assert attestation["parent_record_id"] == PARENT
    assert attestation["relation"] == "response_to"
    assert attestation["basis"]["locator"] == "runs[run-1].results.generation_review"
    assert attestation["attested_at"]


def test_an_attestation_never_poses_as_owner_native_lineage():
    """The distinction this object exists to keep. An attestation is the Central
    reading its own receipt afterwards, not the owner recording kinship when it
    wrote the record."""
    attestation = attest_generated_descendant(
        _run({"record_id": CHILD, "parent_record_id": PARENT})
    ).as_dict()

    assert attestation["basis"]["origin"] == "deterministic_derived", (
        "an attestation marked `imported` would claim the owner recorded it"
    )
    assert attestation["basis"]["authority"] == "Khipu"
    assert attestation["supersedes_owner_record"] is False
    assert "not owner-native lineage" in attestation["note"]
    assert "Neither record was modified" in attestation["note"]


def test_a_kinship_with_one_end_is_refused():
    """A half-stated kinship is a guess, and a malformed receipt must not make one."""
    with pytest.raises(AttestationError, match="one end"):
        attest_generated_descendant(_run({"record_id": CHILD}))
    with pytest.raises(AttestationError, match="one end"):
        attest_generated_descendant(_run({"parent_record_id": PARENT}))


def test_a_record_cannot_descend_from_itself():
    with pytest.raises(AttestationError, match="cannot descend from itself"):
        attest_generated_descendant(_run({"record_id": CHILD, "parent_record_id": CHILD}))


def test_a_malformed_receipt_is_reported_not_dropped():
    """One bad receipt must not hide the attestations the others support, and must
    not vanish either."""
    result = attest_all(
        [
            _run({"record_id": CHILD, "parent_record_id": PARENT}, "run-good"),
            _run({"record_id": CHILD}, "run-bad"),
        ]
    )
    assert result["count"] == 1
    assert [r["run_id"] for r in result["refused"]] == ["run-bad"]
    assert "one end" in result["refused"][0]["reason"]


def test_attest_all_writes_to_no_store():
    """Stated as a test because it is the whole safety property: this module reads
    run receipts the caller already holds and writes nothing anywhere."""
    import inspect

    from khipu import lineage_attestation

    source = inspect.getsource(lineage_attestation)
    for forbidden in ("sqlite3", "open(", ".write(", "requests", "urllib"):
        assert forbidden not in source, (
            f"lineage_attestation references {forbidden!r}; it must only read the "
            "receipts it is handed"
        )
