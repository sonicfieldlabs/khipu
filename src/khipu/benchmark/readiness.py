"""Local release review of verified evidence, never a scientific approval or signature.

The current portable contract admits only the frozen synthetic corpus and conformance
executor. These gates describe that limitation explicitly; a future real-corpus or
approval adapter requires its own versioned verifier, not a client-supplied override.
"""

from pathlib import Path

from . import catalog
from .imports import canonical
from .sources import digest


def assess(packages, identifier):
    archive, verified = packages.verified(identifier)
    report = verified["report"]
    corpus = catalog.corpus()
    gates = [
        {
            "id": "reproduction",
            "status": "verified",
            "title": "Saved evidence reproduction",
            "evidence": "Package membership, source hashes and selected statistics recomputed.",
            "next_step": "Retain the exact private package with this review.",
        },
        {
            "id": "real_corpus",
            "status": "blocked",
            "title": "Real pilot corpus",
            "evidence": "The supported corpus contains four synthetic fixture items.",
            "next_step": "Curate a versioned real corpus with frozen strata, splits and anonymous inputs.",
        },
        {
            "id": "live_execution",
            "status": "blocked",
            "title": "Qualified model execution",
            "evidence": "Saved campaigns use the synthetic conformance executor; no live model is qualified.",
            "next_step": "Qualify exact delivery, effective inputs, deployment, isolation and recovery in Oída, then run the real pilot.",
        },
        {
            "id": "independent_references",
            "status": "not_verified",
            "title": "Independent references",
            "evidence": "Reference annotations do not attest independent real-world source evidence.",
            "next_step": "Bind independent annotations, source records and adjudication to the real corpus; keep gold private.",
        },
        {
            "id": "calibration",
            "status": "not_verified",
            "title": "Listener and judge calibration",
            "evidence": "Review counts and exploratory scores do not establish training, independence or calibration.",
            "next_step": "Freeze a calibration protocol and blind review sample; collect independent judgments and assess agreement and bias.",
        },
        {
            "id": "rights",
            "status": "not_verified",
            "title": "Real-corpus rights and consent",
            "evidence": "Bundled synthetic input licenses were verified. No real-pilot rights or consent is attested.",
            "next_step": "Record per-asset rights, consent, custody and permitted distribution before real collection or release.",
        },
        {
            "id": "governance",
            "status": "not_verified",
            "title": "Preregistration and accountable review",
            "evidence": "This package has no verified release-role acceptances or approved real-pilot preregistration.",
            "next_step": "Assign accountable roles and obtain evidence-bound approvals in private custody.",
        },
        {
            "id": "publication",
            "status": "disabled",
            "title": "Publication and signed projection",
            "evidence": "This implementation is local only. Its report checksum is not a signature or approval.",
            "next_step": "Keep the report private. A future release needs explicit authority, a reviewed allowlist projection and an external signing identity.",
        },
    ]
    value = {
        "contract": "khipu/eval-release-readiness/v1",
        "scope": "local_private_review",
        "status": "blocked",
        "release_qualified": False,
        "publication_enabled": False,
        "signature": None,
        "package_file_sha256": identifier,
        "package_sha256": report["sha256"],
        "policy_sha256": digest(Path(__file__).read_bytes()),
        "origin": archive["origin"],
        "native_sources_rechecked": archive["origin"] == "local_export",
        "origin_assurance": report["origin_assurance"],
        "evidence": {
            "campaigns": report["campaigns"],
            "artifact_counts": report["counts"],
            "suite_id": corpus["suite_id"],
            "suite_version": corpus["suite_version"],
            "corpus_sha256": corpus["sha256"],
            "recipe_sha256": catalog.exercises()["sha256"],
            "evidence_class": corpus["evidence_class"],
            "quality_eligible": report["quality_eligible"],
            "inference_rerun": False,
            "neural_variability": "not_measured",
        },
        "gates": gates,
        "unmet_gates": [g["id"] for g in gates if g["status"] != "verified"],
        "limits": [
            "Applies only to this package and the installed readiness policy.",
            "Imported checksums establish consistency, not origin authenticity or current source access.",
            "No subject output, human identity, gold, workspace identifier or filesystem path is included.",
            "A downloaded copy is a snapshot; reopen the package to check current source access.",
            "No inference, owner inspection, approval recording, signing or publication occurs.",
        ],
    }
    return dict(value, sha256=digest(canonical(value)))
