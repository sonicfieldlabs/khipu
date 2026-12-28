"""Owner-only export and re-admission of a stored encounter."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from uuid import uuid4

import auditum
from akousma import AkousmataStore
from fastapi import HTTPException

from .audio_release import AudioReleases
from .auditum_export import export_encounter_auditum
from .auditum_policy import AuditumExportError, file_digest, publish
from .export_safety import checked_directory, open_directory, open_regular
from .station_feed import load_receipts
from .station_publication import RecordStore


class WorkspaceSnapshot(RecordStore, AkousmataStore):
    """Use Akousma's media and overlay policies against Station's read-only snapshot.

    RecordStore owns the connection. Never open or migrate the live owner index.
    """

    def __init__(self, workspace):
        self.root = checked_directory(workspace / "akousmata")
        self.objects_dir = self.root / "objects"
        self.auditum_dir = self.root / "auditum"
        with open_regular(self.root / "index.sqlite"):
            super().__init__(workspace)


def _json_file(path):
    with open_regular(path) as handle:
        raw = handle.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise AuditumExportError("Oversized authorization")
    return auditum.parse_json_strict(raw)


def _check_options(options):
    allowed = {
        "akousma_id",
        "projection",
        "audience",
        "lineage_attestations",
        "research_sample_ids",
        "include_audio",
        "require_audio_release",
    }
    if not isinstance(options, dict) or options.keys() - allowed:
        raise HTTPException(400, "Unsupported export options")
    identifier = options.get("akousma_id")
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", identifier):
        raise HTTPException(400, "Invalid record ID")
    for key in ("include_audio", "require_audio_release"):
        if key in options and type(options[key]) is not bool:
            raise HTTPException(400, "Expected a boolean")
    for key in ("lineage_attestations", "research_sample_ids"):
        if key in options and not isinstance(options[key], list):
            raise HTTPException(400, "Expected a list")
    if options.get("audience", "editorial") not in ("editorial", "public", "local"):
        raise HTTPException(400, "Invalid audience")
    if options.get("projection", "redacted") not in ("full", "redacted", "thin", "absent"):
        raise HTTPException(400, "Invalid projection")


def _current(svc, options, receipt_time=None):
    _check_options(options)
    identifier = options["akousma_id"]
    audience = options.get("audience", "editorial")
    projection = options.get("projection", "redacted")
    station = svc.workspace / "station"
    if svc.root != station / "feed":
        raise HTTPException(409, "Station workspace mismatch")
    try:
        checked_directory(station)
        with WorkspaceSnapshot(svc.workspace) as store:
            if store.forgotten(identifier) or not store.get(identifier):
                raise HTTPException(404, "Record unavailable")
            registry = svc.reads.call("oida", "/sources/research-samples", limit=2 * 1024 * 1024)
            if (
                not isinstance(registry, dict)
                or registry.get("contract") != "oida/research-samples/v1"
                or registry.get("audience") != "local"
                or registry.get("exportable") is not False
            ):
                raise AuditumExportError("Uncertain research registry")
            ids = {identifier}
            runs = []
            if options.get("lineage_attestations"):
                runs = load_receipts(svc.workspace, [], include_operations=False).runs
                for item in options["lineage_attestations"]:
                    if not isinstance(item, dict):
                        raise AuditumExportError("Invalid lineage receipt")
                    ids.update((item["child_record_id"], item["parent_record_id"]))
            if any(not isinstance(key, str) for key in ids):
                raise AuditumExportError("Invalid lineage reference")
            states = svc.reads.visibility(sorted(ids))
            if any(states.get(key) != "available" for key in ids):
                raise AuditumExportError("Current owner visibility required")
            review = _json_file(
                station / "auditum-reviews" / f"{identifier}.{audience}.{projection}.json"
            )
            releases = AudioReleases.load(station)
            return export_encounter_auditum(
                store,
                identifier,
                target_projection=projection,
                audience=audience,
                audio_releases=releases,
                research_registry=registry.get("samples"),
                trusted_local=True,
                disclosure_review=review,
                receipt_time=receipt_time,
                recorded_runs=runs,
                lineage_attestations=options.get("lineage_attestations"),
                research_sample_ids=options.get("research_sample_ids"),
                include_audio=options.get("include_audio", True),
                require_audio_release=options.get("require_audio_release", False),
            )
    except (
        OSError,
        ValueError,
        LookupError,
        TypeError,
        sqlite3.Error,
        auditum.AuditumError,
    ) as exc:
        raise HTTPException(409, "Current owner approval could not be verified") from exc


def create_export(svc, options, *, persist):
    result = _current(svc, options)
    if not persist:
        return result, None
    receipt = {
        key: result[key] for key in ("receipt_time", "archive_sha256", "authorization_sha256")
    }
    receipt.update(options=options, nonce=uuid4().hex)
    encoded = json.dumps(receipt, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    name = hashlib.sha256(encoded).hexdigest() + ".auditum"
    directory = svc.root / "auditums"
    try:
        with open_directory(svc.root) as parent:
            try:
                os.mkdir("auditums", mode=0o700, dir_fd=parent)
            except FileExistsError:
                pass
        # Publish the archive last. A receipt without its archive grants nothing.
        publish(directory / (name + ".json"), encoded)
        publish(directory / name, result["bytes"])
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "Cannot publish this export safely") from exc
    return result, name


@contextmanager
def admitted_download(svc, name):
    if not re.fullmatch(r"[0-9a-f]{64}\.auditum", name):
        raise HTTPException(404, "No such Auditum export")
    path = svc.root / "auditums" / name
    try:
        with open_regular(path.with_suffix(".auditum.json")) as receipt_file:
            encoded = receipt_file.read(1024 * 1024)
        if hashlib.sha256(encoded).hexdigest() != path.stem:
            raise ValueError("Receipt identity mismatch")
        receipt = auditum.parse_json_strict(encoded)
        # Rebuild with the original creation timestamp but evaluate every policy
        # at the current instant. Never trust receipt options as permissions.
        result = _current(svc, receipt["options"], receipt["receipt_time"])
        if any(receipt[key] != result[key] for key in ("archive_sha256", "authorization_sha256")):
            raise ValueError("Export decision changed")
        with open_regular(path) as handle:
            if file_digest(handle) != result["archive_sha256"]:
                raise ValueError("Archive changed")
            yield handle, result["archive_bytes"]
    except (OSError, KeyError, TypeError, ValueError, auditum.AuditumError) as exc:
        raise HTTPException(404, "No current authorized export") from exc
