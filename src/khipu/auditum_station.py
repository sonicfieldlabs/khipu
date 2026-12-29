"""Owner-only export and re-admission of a stored encounter."""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

import auditum
from akousma import AkousmataStore
from akousmata_app import exports as akousmata_exports
from fastapi import HTTPException

from .audio_release import AudioReleases
from .auditum_export import (
    EXPORT_CONTRACT,
    MISSING_MEMBER_POLICIES,
    build_session_collection,
    export_encounter_auditum,
)
from .auditum_policy import (
    AuditumExportError,
    file_digest,
    publish,
    validate_run_for_weave,
)
from .export_safety import checked_directory, open_directory, open_regular
from .station_feed import load_receipts
from .station_publication import RecordStore

_LOOPBACK_NETLOC_RE = re.compile(r"^(?:\[::1\]|127\.0\.0\.1|localhost):([0-9]{1,5})$")
_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
_SESSION_OR_RUN_ID_RE = re.compile(r"^[a-zA-Z0-9._:-]{1,128}$")
_MAX_WEAVE_MEMBERS = 128
_GERM_HANDOFF_TIMEOUT_SECONDS = 5
_GERM_RESPONSE_LIMIT = 64 * 1024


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


def _research_registry(svc):
    registry = svc.reads.call("oida", "/sources/research-samples", limit=2 * 1024 * 1024)
    if (
        not isinstance(registry, dict)
        or registry.get("contract") != "oida/research-samples/v1"
        or registry.get("audience") != "local"
        or registry.get("exportable") is not False
    ):
        raise AuditumExportError("Uncertain research registry")
    return registry.get("samples")


def _normalize_utc_z(value):
    parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    utc_dt = parsed.astimezone(UTC)
    if utc_dt.microsecond:
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%f").rstrip("0") + "Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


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
            samples = _research_registry(svc)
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
                research_registry=samples,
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


def _check_id_list(value, *, field, pattern, max_len=_MAX_WEAVE_MEMBERS):
    if not isinstance(value, list) or len(value) > max_len:
        raise HTTPException(400, f"Invalid {field}")
    out = []
    seen = set()
    for item in value:
        if not isinstance(item, str) or not pattern.fullmatch(item):
            raise HTTPException(400, f"Invalid entry in {field}")
        if item in seen:
            raise HTTPException(400, f"Duplicate entry in {field}")
        seen.add(item)
        out.append(item)
    return out


def _check_weave_options(options):
    allowed = {
        "session_id",
        "akousma_ids",
        "run_ids",
        "audience",
        "projection",
        "missing_member_policy",
        "title",
        "description",
        "created_at",
        "include_audio",
        "require_audio_release",
        "lineage_attestations",
        "ties",
        "moves",
        "decision_records",
    }
    if not isinstance(options, dict) or options.keys() - allowed:
        raise HTTPException(400, "Unsupported session weave options")
    akousma_ids = (
        _check_id_list(options["akousma_ids"], field="akousma_ids", pattern=_ID_RE)
        if "akousma_ids" in options
        else []
    )
    run_ids = (
        _check_id_list(options["run_ids"], field="run_ids", pattern=_SESSION_OR_RUN_ID_RE)
        if "run_ids" in options
        else []
    )
    if not akousma_ids and not run_ids:
        raise HTTPException(400, "Provide at least one akousma_id or run_id")
    session_id = options.get("session_id")
    if session_id is not None and (
        not isinstance(session_id, str) or not _SESSION_OR_RUN_ID_RE.fullmatch(session_id)
    ):
        raise HTTPException(400, "Invalid session_id")
    audience = options.get("audience", "editorial")
    if audience not in ("editorial", "public", "local"):
        raise HTTPException(400, "Invalid audience")
    projection = options.get("projection", "redacted")
    if projection not in ("full", "redacted", "thin", "absent"):
        raise HTTPException(400, "Invalid projection")
    policy = options.get("missing_member_policy", "fail_closed")
    if policy not in MISSING_MEMBER_POLICIES:
        raise HTTPException(400, "Invalid missing_member_policy")
    for key in ("include_audio", "require_audio_release"):
        if key in options and type(options[key]) is not bool:
            raise HTTPException(400, "Expected a boolean")
    for key in ("lineage_attestations", "ties", "moves", "decision_records"):
        if key in options and not isinstance(options[key], list):
            raise HTTPException(400, "Expected a list")
    for key, max_len in (("title", 512), ("description", 4096), ("created_at", 64)):
        if key in options and options[key] is not None:
            if not isinstance(options[key], str) or len(options[key]) > max_len:
                raise HTTPException(400, f"Invalid {key}")
    return akousma_ids, run_ids, audience, projection, policy


def create_session_weave(svc, options):
    """Build and verify an auditum.collection/1 session_weave manifest fail-closed."""
    akousma_ids, run_ids, audience, projection, missing_policy = _check_weave_options(options)
    station = svc.workspace / "station"
    if svc.root != station / "feed":
        raise HTTPException(409, "Station workspace mismatch")
    receipt_time = _normalize_utc_z(datetime.now(UTC).isoformat())
    try:
        checked_directory(station)
        runs = load_receipts(svc.workspace, [], include_operations=False).runs
        ordered_ids: list[str] = list(akousma_ids)
        seen_ids = set(ordered_ids)
        run_role_by_id: dict[str, str] = {}
        for run_id in run_ids:
            matches = [run for run in runs if isinstance(run, dict) and run.get("id") == run_id]
            if len(matches) != 1:
                raise AuditumExportError("Missing or ambiguous recorded run")
            run_record_id = validate_run_for_weave(matches[0], receipt_time=receipt_time)
            if run_record_id not in seen_ids:
                ordered_ids.append(run_record_id)
                seen_ids.add(run_record_id)
            run_role_by_id.setdefault(run_record_id, "listening")
        if len(ordered_ids) > _MAX_WEAVE_MEMBERS:
            raise HTTPException(400, "Too many session weave members")

        attestations = options.get("lineage_attestations") or []
        attestation_ids: set[str] = set()
        for item in attestations:
            if not isinstance(item, dict):
                raise AuditumExportError("Invalid lineage receipt")
            child_id = item.get("child_record_id")
            parent_id = item.get("parent_record_id")
            if not isinstance(child_id, str) or not isinstance(parent_id, str):
                raise AuditumExportError("Invalid lineage reference")
            if child_id not in seen_ids and parent_id not in seen_ids:
                raise AuditumExportError("Unrelated lineage attestation")
            attestation_ids.update((child_id, parent_id))

        with WorkspaceSnapshot(svc.workspace) as store:
            samples = _research_registry(svc)
            releases = AudioReleases.load(station)
            present_ids: list[str] = []
            member_status: dict[str, str] = {}
            for member_id in ordered_ids:
                if store.forgotten(member_id):
                    if missing_policy == "fail_closed":
                        raise AuditumExportError("Forgotten member refused under fail_closed")
                    member_status[member_id] = "forgotten"
                elif store.get(member_id) is None:
                    if missing_policy == "fail_closed":
                        raise HTTPException(404, "Record unavailable")
                    member_status[member_id] = "unavailable"
                else:
                    member_status[member_id] = "present"
                    present_ids.append(member_id)

            visibility_ids = sorted(set(present_ids) | attestation_ids)
            if visibility_ids:
                states = svc.reads.visibility(visibility_ids)
                for vis_id in visibility_ids:
                    if (
                        vis_id not in attestation_ids
                        and vis_id in member_status
                        and member_status[vis_id] in ("forgotten", "unavailable")
                    ):
                        continue
                    if states.get(vis_id) != "available":
                        raise AuditumExportError("Current owner visibility required")

            encounter_entries: list[dict] = []
            common_public_fields: set[str] | None = None
            for member_id in ordered_ids:
                status = member_status[member_id]
                if status != "present":
                    encounter_entries.append({"akousma_id": member_id, "status": status})
                    continue
                record = store.get(member_id)
                if record is None or record.get("akousma_id") != member_id:
                    raise AuditumExportError("Record identity mismatch")
                review = _json_file(
                    station / "auditum-reviews" / f"{member_id}.{audience}.{projection}.json"
                )
                member_atts = [
                    item
                    for item in attestations
                    if member_id in (item["child_record_id"], item["parent_record_id"])
                ]
                exported = export_encounter_auditum(
                    store,
                    member_id,
                    target_projection=projection,
                    audience=audience,
                    audio_releases=releases,
                    research_registry=samples,
                    trusted_local=True,
                    disclosure_review=review,
                    receipt_time=receipt_time,
                    recorded_runs=runs,
                    lineage_attestations=member_atts,
                    include_audio=options.get("include_audio", False),
                    require_audio_release=options.get("require_audio_release", False),
                )
                entry: dict = {
                    "akousma_id": member_id,
                    "status": "present",
                    "genesis_id": exported["genesis_id"],
                    "head_ids": exported["head_ids"],
                }
                if member_id in run_role_by_id:
                    entry["role"] = run_role_by_id[member_id]
                if isinstance(record.get("created_at"), str) and record["created_at"].strip():
                    entry["start_utc"] = _normalize_utc_z(record["created_at"])
                member_fields = set(review["fields"])
                if audience == "public":
                    common_public_fields = (
                        member_fields
                        if common_public_fields is None
                        else common_public_fields & member_fields
                    )
                    if "summary" in member_fields:
                        sanitized = akousmata_exports.sanitize(
                            record, include_audio=False, fields=["summary"]
                        )
                        if (
                            isinstance(sanitized.get("summary"), str)
                            and sanitized["summary"].strip()
                        ):
                            entry["summary"] = sanitized["summary"]
                    audio_obj = record.get("audio") if isinstance(record.get("audio"), dict) else {}
                    dur_s = audio_obj.get("duration_seconds")
                    if (
                        "audio_metadata" in member_fields
                        and isinstance(dur_s, (int, float))
                        and not isinstance(dur_s, bool)
                        and dur_s >= 0
                    ):
                        entry["duration_ms"] = float(dur_s) * 1000.0
                else:
                    if isinstance(record.get("summary"), str) and record["summary"].strip():
                        entry["summary"] = record["summary"]
                    audio_obj = record.get("audio") if isinstance(record.get("audio"), dict) else {}
                    dur_s = audio_obj.get("duration_seconds")
                    if (
                        isinstance(dur_s, (int, float))
                        and not isinstance(dur_s, bool)
                        and dur_s >= 0
                    ):
                        entry["duration_ms"] = float(dur_s) * 1000.0
                encounter_entries.append(entry)

            session_id = options.get("session_id") or (
                "weave-"
                + hashlib.sha256(
                    json.dumps(
                        {"akousma_ids": ordered_ids, "run_ids": run_ids},
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()[:12]
            )
            disclosed_fields = (
                sorted(common_public_fields or set()) if audience == "public" else None
            )
            collection = build_session_collection(
                session_id,
                encounter_entries=encounter_entries,
                decision_records=options.get("decision_records"),
                moves=options.get("moves"),
                ties=options.get("ties"),
                title=options.get("title"),
                description=options.get("description"),
                created_at=options.get("created_at") or receipt_time,
                audience=audience,
                missing_member_policy=missing_policy,
                disclosed_fields=disclosed_fields,
            )
            # Re-verify directly via auditum.validate_collection as an explicit final check.
            auditum.validate_collection(collection)
            return {
                "contract": EXPORT_CONTRACT,
                "session_id": collection["collection_id"],
                "audience": audience,
                "projection": projection,
                "member_count": len(collection["members"]),
                "verified": True,
                "collection": collection,
            }
    except HTTPException:
        raise
    except (
        OSError,
        ValueError,
        LookupError,
        TypeError,
        sqlite3.Error,
        auditum.AuditumError,
    ) as exc:
        raise HTTPException(409, "Current owner approval could not be verified") from exc


def checked_germ_url(raw) -> tuple[str, str, int, str, str]:
    """Validate a loopback-only HTTP URL for local GERM handoff; reject redirects/SSRF targets."""
    if not isinstance(raw, str):
        raise HTTPException(400, "germ_url must be a loopback http:// URL")
    candidate = raw.strip()
    if (
        not candidate
        or len(candidate) > 300
        or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate)
        or any(ch in candidate for ch in ("@", "?", "#", "\\"))
    ):
        raise HTTPException(
            400, "germ_url must be a loopback http:// URL without userinfo or query"
        )
    parts = urlsplit(candidate)
    if parts.scheme != "http":
        raise HTTPException(400, "germ_url must use http:// on this computer")
    match = _LOOPBACK_NETLOC_RE.fullmatch(parts.netloc)
    if match is None:
        raise HTTPException(
            400,
            "germ_url must target loopback (127.0.0.1, localhost, or [::1]) with an explicit port",
        )
    port_text = match.group(1)
    port = int(port_text)
    if port < 1 or port > 65535 or str(port) != port_text:
        raise HTTPException(400, "germ_url port must be between 1 and 65535")
    path = parts.path
    if not path or path == "/" or not path.startswith("/"):
        raise HTTPException(400, "germ_url must include a target path")
    lower_path = path.lower()
    if "%2f" in lower_path or "%5c" in lower_path or ".." in path.split("/"):
        raise HTTPException(400, "germ_url path is invalid")
    host = parts.hostname or ""
    if host in ("127.0.0.1", "::1"):
        resolved_ip = host
    else:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise HTTPException(400, "germ_url host could not be resolved as loopback") from exc
        if not infos:
            raise HTTPException(400, "germ_url host could not be resolved as loopback")
        resolved_ips = [info[4][0] for info in infos]
        for ip_text in resolved_ips:
            try:
                if not ipaddress.ip_address(ip_text).is_loopback:
                    raise HTTPException(400, "germ_url must resolve strictly to loopback")
            except ValueError as exc:
                raise HTTPException(400, "germ_url must resolve strictly to loopback") from exc
        resolved_ip = resolved_ips[0]
    normalized_url = f"http://{parts.netloc}{path}"
    return normalized_url, parts.netloc, port, path, resolved_ip


def _post_loopback_germ(
    *,
    resolved_ip: str,
    host_header: str,
    port: int,
    path: str,
    payload: bytes,
    headers: dict[str, str],
) -> tuple[int, str]:
    conn = http.client.HTTPConnection(resolved_ip, port, timeout=_GERM_HANDOFF_TIMEOUT_SECONDS)
    try:
        conn.request(
            "POST",
            path,
            body=payload,
            headers={
                "Host": host_header,
                "Content-Length": str(len(payload)),
                "Connection": "close",
                **headers,
            },
        )
        response = conn.getresponse()
        body = response.read(_GERM_RESPONSE_LIMIT).decode("utf-8", errors="replace")
        return response.status, body
    finally:
        conn.close()


def send_to_germ(svc, options) -> dict:
    """Authorize an .auditum encounter or session weave and POST it to a local loopback GERM URL."""
    allowed = {
        "germ_url",
        "kind",
        "akousma_id",
        "akousma_ids",
        "run_ids",
        "session_id",
        "audience",
        "projection",
        "missing_member_policy",
        "title",
        "description",
        "include_audio",
        "require_audio_release",
        "lineage_attestations",
    }
    if not isinstance(options, dict) or options.keys() - allowed:
        raise HTTPException(400, "Unsupported GERM handoff options")
    normalized_url, netloc, port, path, resolved_ip = checked_germ_url(options.get("germ_url"))
    kind = options.get("kind")
    if kind is None:
        kind = "encounter" if options.get("akousma_id") is not None else "session_weave"
    if kind not in ("encounter", "session_weave"):
        raise HTTPException(400, "kind must be encounter or session_weave")

    audience = options.get("audience", "editorial")
    projection = options.get("projection", "redacted")
    if kind == "encounter":
        export_opts = {
            k: v
            for k, v in options.items()
            if k
            in (
                "akousma_id",
                "audience",
                "projection",
                "lineage_attestations",
                "include_audio",
                "require_audio_release",
            )
        }
        result, _ = create_export(svc, export_opts, persist=False)
        payload = result["bytes"] or b""
        archive_sha256 = result["archive_sha256"]
        send_headers = {
            "Content-Type": "application/vnd.auditum+zip",
            "X-Auditum-Format": "auditum/1",
            "X-Auditum-Genesis-Id": result["genesis_id"],
            "X-Auditum-Archive-Sha256": archive_sha256,
            "X-Auditum-Audience": result["audience"],
            "X-Auditum-Projection": result["projection"],
        }
        extra = {"genesis_id": result["genesis_id"], "akousma_id": result["akousma_id"]}
    else:
        weave_opts = {
            k: v
            for k, v in options.items()
            if k
            in (
                "session_id",
                "akousma_ids",
                "run_ids",
                "audience",
                "projection",
                "missing_member_policy",
                "title",
                "description",
                "include_audio",
                "require_audio_release",
                "lineage_attestations",
            )
        }
        weave = create_session_weave(svc, weave_opts)
        payload = json.dumps(
            weave["collection"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        archive_sha256 = hashlib.sha256(payload).hexdigest()
        send_headers = {
            "Content-Type": "application/json",
            "X-Auditum-Format": "auditum.collection/1",
            "X-Auditum-Collection-Id": weave["session_id"],
            "X-Auditum-Archive-Sha256": archive_sha256,
            "X-Auditum-Audience": weave["audience"],
            "X-Auditum-Projection": weave["projection"],
        }
        extra = {
            "collection_id": weave["session_id"],
            "member_count": weave["member_count"],
        }

    try:
        status_code, _ = _post_loopback_germ(
            resolved_ip=resolved_ip,
            host_header=netloc,
            port=port,
            path=path,
            payload=payload,
            headers=send_headers,
        )
    except (OSError, TimeoutError, http.client.HTTPException) as exc:
        raise HTTPException(
            503,
            f"Local GERM service is not reachable at http://{netloc}; start GERM locally or download the .auditum file instead.",
        ) from exc
    if 300 <= status_code < 400:
        raise HTTPException(502, "Local GERM endpoint attempted a redirect; handoff refused")
    if not 200 <= status_code < 300:
        raise HTTPException(502, f"Local GERM rejected the handoff (HTTP {status_code})")
    return {
        "contract": EXPORT_CONTRACT,
        "ok": True,
        "kind": kind,
        "target_url": normalized_url,
        "status_code": status_code,
        "audience": audience,
        "projection": projection,
        "archive_sha256": archive_sha256,
        "bytes": len(payload),
        **extra,
    }
