"""Review presentation and audition without changing frozen evaluator semantics."""

from fastapi import HTTPException

from . import catalog
from .evaluations import require


def unavailable_reason(error):
    detail = str(error.detail).lower() if isinstance(error, HTTPException) else ""
    if "workspace" in detail:
        return "Workspace ownership or artifact integrity could not be verified. Reopen the original workspace."
    if "not found" in detail:
        return "A required source artifact is missing. Restore the original evidence before reopening this result."
    if "evaluator" in detail:
        return "The bound evaluator or its inputs changed. Use its supported historical evaluator or prepare a new evaluation."
    if "journal" in detail or "seal" in detail or "attestation" in detail:
        return "The source journal or sealed response failed verification. Restore intact source evidence."
    if "reference" in detail or "corpus" in detail or "rubric" in detail:
        return "Reference, corpus or rubric evidence changed. Restore the original version or prepare a new evaluation."
    return "Bound evidence is unavailable or changed. Restore the original evidence or prepare a new evaluation; saved judgments were not changed."


def listing(evaluations, kind):
    rows, failures = evaluations.store.scan(kind)
    out = []
    for row in rows:
        try:
            if kind == "references" and row["body"].get("dataset_id"):
                evaluations.datasets.read(row["body"]["dataset_id"])
            elif kind == "evaluations":
                evaluations.read(row["id"])
            elif kind == "reviews":
                evaluations.read(row["body"]["evaluation_id"])
            elif kind == "comparisons":
                evaluations.comparison(row["id"])
            body = row["body"]
            out.append(
                {
                    "id": row["id"],
                    "sha256": row["sha256"],
                    "created_at": row["created_at"],
                    **{
                        k: body[k]
                        for k in (
                            "selection",
                            "item_id",
                            "author",
                            "parents",
                            "reviewer",
                            "evaluation_id",
                            "result",
                            "evidence_class",
                            "dataset_id",
                        )
                        if k in body
                    },
                }
            )
        except (HTTPException, ValueError, KeyError, TypeError, OSError) as error:
            # Do not echo raw exception payloads or disclose another workspace's metadata.
            failures.append(
                {
                    "id": row["id"],
                    "reason": unavailable_reason(error),
                }
            )
    return {kind: out, "unavailable": len(failures), "unavailable_details": failures}


def task_audio(evaluations, identifier, expected):
    try:
        body = evaluations.read(identifier)["body"]
        require(body["task_sha256"] == expected, "Review task changed; reopen it before audition")
        spec = body["spec"]
        value = (
            evaluations.datasets.input(body["dataset_id"], spec["item_id"], spec["clip_id"])
            if body.get("dataset_id")
            else catalog.subject_input(spec["item_id"], spec["clip_id"])
        )
    except (ValueError, StopIteration, OSError):
        raise HTTPException(409, "Review audio is unavailable or changed") from None
    require(value["sha256"] == spec["input_sha256"], "Review audio source changed")
    return value["audio"]


def reference_audio(item, clip, expected):
    try:
        require(catalog.corpus()["sha256"] == expected, "Corpus changed; refresh reference inputs")
        return catalog.subject_input(item, clip)["audio"]
    except (ValueError, StopIteration, OSError):
        raise HTTPException(409, "Reference audio is unavailable or changed") from None


def campaign_listing(campaigns):
    failures = []
    rows, unavailable = campaigns.store.list(campaigns.project, failures)
    return {
        "campaigns": sorted(rows, key=lambda row: row["created_at"], reverse=True),
        "unavailable": unavailable,
        "unavailable_details": failures,
    }
