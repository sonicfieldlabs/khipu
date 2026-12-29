"""Owner decisions for portable encounters. HTTP request bodies supply no approvals."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from akousma.retained_policy import retained_covenant
from akousmata_app import editorial_grants, exports, publication

from .export_safety import digest, open_directory
from .lineage_attestation import attest_generated_descendant


class AuditumExportError(ValueError):
    """An encounter or collection cannot be exported under current policy."""


def _lineage_time(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(UTC)
    except (TypeError, ValueError, OverflowError) as exc:
        raise AuditumExportError("A zoned lineage timestamp is required") from exc


def _check_generation_review_run(run, *, receipt_time=None, expected_record_id=None):
    results = run.get("results")
    review = results.get("generation_review") if isinstance(results, dict) else None
    steps = run.get("steps")
    # review_output saves the result before RunService.done saves the final step.
    # A restart in that gap retains the result, but it cannot certify completion.
    if (
        run.get("status") != "complete"
        or run.get("stage") not in ("complete", "generation_review")
        or not isinstance(review, dict)
        or review.get("status") != "complete"
        or (expected_record_id is not None and results.get("record_id") != expected_record_id)
        or not isinstance(steps, list)
        or not steps
        or any(not isinstance(step, dict) for step in steps)
        or steps[-1].get("stage") != "generation_review"
    ):
        raise AuditumExportError("Inconsistent generation review receipt")

    created = _lineage_time(run.get("created_at"))
    started = _lineage_time(run.get("stage_started_at"))
    completed = _lineage_time(steps[-1].get("at"))
    previous = created
    for step in steps[:-1]:
        if step.get("stage") == "generation_review":
            raise AuditumExportError("Ambiguous generation review receipt")
        # Waiting for a listening slot can finish during the review itself.
        latest = completed if step.get("stage") == "queue" else started
        at = _lineage_time(step.get("at"))
        if not previous <= at <= latest:
            raise AuditumExportError("Step chronology conflicts with the generation review")
        previous = at
    upper = datetime.now(UTC)
    if receipt_time is not None:
        upper = min(upper, _lineage_time(receipt_time))
    if (
        not created <= started <= completed <= upper
        or (
            "created_at" in review
            and not started <= _lineage_time(review["created_at"]) <= completed
        )
        or ("updated_at" in run and not completed <= _lineage_time(run["updated_at"]) <= upper)
    ):
        raise AuditumExportError("Attestation chronology conflicts with the recorded run")
    return review, completed, upper


def validate_run_for_weave(run, *, receipt_time=None):
    """Validate a recorded run is complete, chronologically consistent, and names one record."""
    if not isinstance(run, dict):
        raise AuditumExportError("Invalid recorded run")
    if run.get("status") != "complete":
        raise AuditumExportError("Run is not complete")
    stage = run.get("stage")
    if stage not in ("complete", "generation_review"):
        raise AuditumExportError("Run stage is not complete")
    results = run.get("results")
    if not isinstance(results, dict):
        raise AuditumExportError("Run has no results")
    steps = run.get("steps")
    has_review = (
        stage == "generation_review"
        or "generation_review" in results
        or (
            isinstance(steps, list)
            and any(
                isinstance(step, dict) and step.get("stage") == "generation_review"
                for step in steps
            )
        )
    )
    if has_review:
        _check_generation_review_run(run, receipt_time=receipt_time)
    else:
        created = _lineage_time(run.get("created_at"))
        upper = datetime.now(UTC)
        if receipt_time is not None:
            upper = min(upper, _lineage_time(receipt_time))
        if created > upper:
            raise AuditumExportError("Run timestamp is in the future")
        if "stage_started_at" in run and run["stage_started_at"] is not None:
            started = _lineage_time(run["stage_started_at"])
            if not created <= started <= upper:
                raise AuditumExportError("Run stage chronology is inconsistent")
        else:
            started = None
        previous = created
        if steps is not None:
            if not isinstance(steps, list) or any(not isinstance(step, dict) for step in steps):
                raise AuditumExportError("Run steps are malformed")
            for step in steps:
                at = _lineage_time(step.get("at"))
                if not previous <= at <= upper:
                    raise AuditumExportError("Run step chronology is inconsistent")
                previous = at
        if "updated_at" in run and run["updated_at"] is not None:
            updated = _lineage_time(run["updated_at"])
            lower = max(previous, started) if started is not None else previous
            if not lower <= updated <= upper:
                raise AuditumExportError("Run updated_at chronology is inconsistent")
    rec_id = results.get("record_id")
    akm_id = results.get("akousma_id")
    if rec_id is not None and (not isinstance(rec_id, str) or not rec_id.strip()):
        raise AuditumExportError("Run record_id is invalid")
    if akm_id is not None and (not isinstance(akm_id, str) or not akm_id.strip()):
        raise AuditumExportError("Run akousma_id is invalid")
    if rec_id is not None and akm_id is not None and rec_id.strip() != akm_id.strip():
        raise AuditumExportError("Run record_id and akousma_id conflict")
    resolved = (rec_id or akm_id or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", resolved):
        raise AuditumExportError("Run does not identify a valid encounter record")
    return resolved


def validate_attestation(raw, recorded_runs, identifier, *, receipt_time=None):
    basis = raw.get("basis")
    run_id = basis.get("run_id") if isinstance(basis, dict) else None
    if (
        not isinstance(run_id, str)
        or not run_id.strip()
        or identifier not in (raw.get("child_record_id"), raw.get("parent_record_id"))
    ):
        raise AuditumExportError("Missing lineage run or unrelated record")
    runs = [run for run in recorded_runs if run.get("id") == run_id]
    if len(runs) != 1:
        raise AuditumExportError("Missing or ambiguous recorded lineage run")
    run = runs[0]
    review, completed, upper = _check_generation_review_run(
        run,
        receipt_time=receipt_time,
        expected_record_id=raw["parent_record_id"],
    )
    timestamp = raw.get("attested_at")
    when = _lineage_time(timestamp)
    if (
        not completed <= when <= upper
        or ("updated_at" in run and not completed <= _lineage_time(run["updated_at"]) <= when)
        or ("attested_at" in review and _lineage_time(review["attested_at"]) != when)
    ):
        raise AuditumExportError("Attestation chronology conflicts with the recorded run")
    expected = attest_generated_descendant(run)
    if not expected or raw != {**expected.as_dict(), "attested_at": timestamp}:
        raise AuditumExportError("Attestation differs from the recorded run")
    return raw


def research_identities(rows):
    if not isinstance(rows, list):
        raise AuditumExportError("Authoritative research registry unavailable")
    identities = set()
    sample_ids = set()
    for row in rows:
        if not isinstance(row, dict):
            raise AuditumExportError("Invalid research sample")
        sample_id = row.get("id")
        if (
            not isinstance(sample_id, str)
            or not re.fullmatch(r"rs_[0-9a-f]{24}", sample_id)
            or sample_id in sample_ids
            or row.get("contract", "oida/research-sample/v1") != "oida/research-sample/v1"
            or row.get("audience", "local") != "local"
            or row.get("exportable", False) is not False
        ):
            raise AuditumExportError("Invalid or ambiguous research sample identity")
        sample_ids.add(sample_id)
        sha = row.get("sha256")
        if not isinstance(sha, str) or not re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}", sha):
            raise AuditumExportError("Uncertain research content identity")
        identities.add(sha.removeprefix("sha256:"))
        for key in ("record_id", "asset_id"):
            value = row.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or not value or value != value.strip():
                raise AuditumExportError("Uncertain research sample identity")
            identities.add(value)
    return identities | sample_ids


def check_source(record):
    covenant = retained_covenant(record)
    if (
        not exports.exportable(record)[0]
        or any(covenant.get(key) for key in ("withheld", "rules_applied", "commitments"))
        or (
            (record.get("extensions") or {})
            .get("akousmata.app", {})
            .get("human_record", {})
            .get("privacy")
            in ("private", "restricted")
        )
    ):
        raise AuditumExportError("Record policy does not allow export")


def reject_local_uri(value):
    if re.search(
        r"(?<![a-z0-9+.-])file:", json.dumps(value, ensure_ascii=False, allow_nan=False), re.I
    ):
        raise AuditumExportError("Local file URIs cannot be exported")


def authorize_metadata(store, record, overlays, attestations, audience, projection, review):
    """Bind the exact reviewed source and artifacts to a still-current owner grant."""
    if not isinstance(review, dict) or review.get("approved") is not True:
        raise AuditumExportError("An explicit disclosure review is required")
    identifier = record["akousma_id"]
    expected = {
        "record_id": identifier,
        "record_sha256": digest(record),
        "overlays_sha256": digest(overlays),
        "attestations_sha256": digest(attestations),
        "audience": audience,
        "projection": projection,
    }
    if any(review.get(key) != value for key, value in expected.items()):
        raise AuditumExportError("Disclosure review is stale or outside its scope")
    if (audience, projection) == ("local", "full") and review.get("owner_disclosures") is not True:
        raise AuditumExportError("Local disclosures require explicit owner approval")
    fields = review.get("fields")
    if not isinstance(fields, list) or not all(isinstance(key, str) for key in fields):
        raise AuditumExportError("An explicit field review is required")
    public = None
    if audience == "editorial":
        group = review.get("reviewer_group")
        if not isinstance(group, str) or not group.strip():
            raise AuditumExportError("An editorial reviewer group is required")
        grant = editorial_grants.grant_status(store, identifier, reviewer_group=group)
        if grant.get("record_sha256") != digest(record):
            raise AuditumExportError("No matching editorial grant")
    elif audience == "public":
        grant = publication.grant_status(store, identifier)
        if attestations or not set(fields) <= set(grant["fields"]):
            raise AuditumExportError("Public disclosure exceeds the owner grant")
        # A field-scoped grant cannot authorize the original immutable profile.
        public = exports.sanitize(record, include_audio=False, fields=fields)
    else:
        grant = {"state": "granted", "audience": "local"}
    if grant.get("state") != "granted":
        raise AuditumExportError("Metadata grant is not current")
    reviewed = public is not None or sorted(fields) == sorted(record)
    if not reviewed:
        raise AuditumExportError("Review does not cover the complete immutable source")
    context = {"public_fields_reviewed": reviewed, "destination_audience": audience}
    for key in ("reviewed_profiles", "approved_feature", "approved_external"):
        values = review.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
            raise AuditumExportError("Invalid reviewed artifact list")
        context[key] = list(values)
    return context, public, digest([review, grant])


def publish(path: Path, payload: bytes, *, overwrite=False):
    """Stage privately and publish on the same no-follow directory descriptor."""
    with open_directory(path.parent) as directory:
        staging = ".auditum-" + uuid4().hex
        fd = os.open(
            staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if overwrite:
                os.replace(staging, path.name, src_dir_fd=directory, dst_dir_fd=directory)
                return
            os.link(
                staging,
                path.name,
                src_dir_fd=directory,
                dst_dir_fd=directory,
                follow_symlinks=False,
            )
        finally:
            try:
                os.unlink(staging, dir_fd=directory)
            except FileNotFoundError:
                pass


def file_digest(handle):
    handle.seek(0)
    hasher = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        hasher.update(chunk)
    handle.seek(0)
    return hasher.hexdigest()
