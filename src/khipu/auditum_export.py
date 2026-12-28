"""Opt-in Auditum Record (`.auditum`) encounter export and session collections (`khipu/auditum-export/v1`).

Bridges Khipu's workspace authorizations and post-hoc receipts into vendor-agnostic
``auditum/1`` containers without altering canonical owner records (Rule 7) or
existing station package / station publication formats:

- Maps verified ``AudioRelease`` records into Core
  ``governance`` ``media_release`` layers; non-local exports without a valid
  matching release refuse embedded audio fail-closed.
- Marks ``research_sample`` audio unconditionally as ``ephemeral_local``
  (``absence_kind="not_retained"``) so temporary radio research audio is never
  packed into a portable archive even if an audio release exists.
- Appends post-hoc ``LineageAttestation`` receipts as additive
  ``annotation`` layers carrying ``supersedes_owner_record: false`` while
  keeping the canonical encounter ``genesis_id`` unchanged.
- Composes multi-encounter sessions and ``khipu/decision-record/v1`` moves into
  schema-valid ``auditum.collection/1`` manifests.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import auditum
from akousma import fold_overlays
from akousma.auditum_bridge import (
    AUDITUM_AKOUSMA_PROFILE_ID,
    akousma_to_auditum,
    canonical_legacy_sha256,
)

from .audio_release import AUDIENCES, AudioRelease, AudioReleases
from .audio_release import CONTRACT as AUDIO_RELEASE_CONTRACT
from .auditum_collection import validate_collection
from .auditum_policy import (
    AuditumExportError,
    authorize_metadata,
    check_source,
    file_digest,
    publish,
    reject_local_uri,
    research_identities,
    validate_attestation,
)
from .export_safety import digest, open_regular
from .lineage_attestation import CONTRACT as LINEAGE_CONTRACT
from .lineage_attestation import LineageAttestation

EXPORT_CONTRACT = "khipu/auditum-export/v1"
COLLECTION_SCHEMA = "auditum.collection/1"
KHIPU_PROFILE_ID = "org.sonicfieldlabs.khipu/1"
DECISION_RECORD_CONTRACT = "khipu/decision-record/v1"

# Attributions placed inside restricted Auditum MediaEntry descriptors must not
# carry URI-like scheme colons (e.g. "foo:bar"), which auditum/1's locator guard
# rejects fail-closed under AUDITUM_E_EPHEMERAL_MEDIA_EXPORT.
RESEARCH_SAMPLE_ATTRIBUTION = "khipu-research-sample-policy"
AUDIO_RELEASE_REFUSAL_ATTRIBUTION = "khipu-audio-release-policy"

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA256_REF_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_SAFE_REL_PATH_RE = re.compile(
    r"^(?![A-Za-z]:)(?!(?:[\s\S]*/)?\.{1,2}(?:/|$))[^/\\\x00-\x1f\x7f-\x9f]+(?:/[^/\\\x00-\x1f\x7f-\x9f]+)*$"
)
_PROJECTIONS = ("full", "thin", "redacted", "absent")


def _parse_utc(value: str | None) -> datetime:
    if not isinstance(value, str) or not value.strip():
        return datetime.now(UTC)
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _format_utc_z(dt: datetime) -> str:
    utc_dt = dt.astimezone(UTC)
    if utc_dt.microsecond:
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%f").rstrip("0") + "Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_utc_z(value: str | None) -> str:
    return _format_utc_z(_parse_utc(value))


def _clean_sha256_hex(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.removeprefix("sha256:").strip().lower()
    return cleaned if _SHA256_HEX_RE.fullmatch(cleaned) else None


def _is_research_sample(
    record: dict[str, Any],
    *,
    akousma_id: str,
    asset_id: str | None,
    content_sha256: str | None,
    research_sample_ids: set[str],
) -> bool:
    if akousma_id in research_sample_ids:
        return True
    if asset_id and asset_id in research_sample_ids:
        return True
    if content_sha256 and content_sha256 in research_sample_ids:
        return True
    prov = record.get("provenance") if isinstance(record.get("provenance"), dict) else {}
    if prov.get("origin") == "research_sample":
        return True
    capture = record.get("capture") if isinstance(record.get("capture"), dict) else {}
    if capture.get("location_class") == "research_sample":
        return True
    ext = record.get("extensions") if isinstance(record.get("extensions"), dict) else {}
    khipu_ext = ext.get("khipu") if isinstance(ext.get("khipu"), dict) else {}
    if (
        khipu_ext.get("location_class") == "research_sample"
        or khipu_ext.get("sound_kind") == "research_sample"
    ):
        return True
    tags = record.get("tags") if isinstance(record.get("tags"), list) else []
    return "research_sample" in tags


def _normalize_attestation(
    item: dict[str, Any] | LineageAttestation,
) -> dict[str, Any]:
    raw = item.as_dict() if isinstance(item, LineageAttestation) else deepcopy(item)
    if not isinstance(raw, dict):
        raise AuditumExportError("lineage attestation must be an object")
    if raw.get("contract") != LINEAGE_CONTRACT:
        raise AuditumExportError(
            f"unsupported lineage attestation contract: {raw.get('contract')!r}"
        )
    if raw.get("supersedes_owner_record") is not False:
        raise AuditumExportError("lineage attestation must declare supersedes_owner_record=false")
    for key in ("child_record_id", "parent_record_id", "relation"):
        val = raw.get(key)
        if not isinstance(val, str) or not val.strip():
            raise AuditumExportError(f"lineage attestation missing {key}")
    if raw["child_record_id"] == raw["parent_record_id"]:
        raise AuditumExportError(
            "lineage attestation cannot reference the same record at both ends"
        )
    return raw


def _load_releases(audio_releases: AudioReleases | Path | str | None) -> AudioReleases:
    if audio_releases is None:
        return AudioReleases([])
    if isinstance(audio_releases, AudioReleases):
        return audio_releases
    return AudioReleases.load(Path(audio_releases))


def export_encounter_auditum(
    store,
    akousma_id: str,
    *,
    output_path: Path | str | None = None,
    target_projection: str = "redacted",
    audio_releases: AudioReleases | Path | str | None = None,
    lineage_attestations: list[dict[str, Any] | LineageAttestation] | None = None,
    research_sample_ids: set[str] | frozenset[str] | list[str] | None = None,
    audience: str = "editorial",
    authority: str = "khipu",
    include_audio: bool = True,
    require_audio_release: bool = False,
    overwrite: bool = False,
    disclosure_review: dict | None = None,
    research_registry: list[dict] | None = None,
    recorded_runs: list[dict] | None = None,
    trusted_local: bool = False,
    receipt_time: str | None = None,
) -> dict[str, Any]:
    """Export one Akousmata encounter into a verified ``.auditum`` archive.

    Never modifies the canonical owner record in ``store``.
    """
    if not isinstance(akousma_id, str) or not akousma_id.strip():
        raise AuditumExportError("akousma_id must be a non-empty string")
    if target_projection not in _PROJECTIONS:
        raise AuditumExportError(f"unsupported target_projection: {target_projection!r}")
    if audience not in AUDIENCES:
        raise AuditumExportError(f"unknown audience: {audience!r}")
    if not isinstance(authority, str) or not authority.strip():
        raise AuditumExportError("authority must be a non-empty string")

    if store.forgotten(akousma_id):
        raise AuditumExportError(f"record {akousma_id} is forgotten and cannot be exported")
    record = store.get(akousma_id)
    if record is None:
        raise AuditumExportError(f"record not found: {akousma_id}")

    if record.get("akousma_id") != akousma_id:
        raise AuditumExportError("Record identity mismatch")
    if audience == "local" and trusted_local is not True:
        raise AuditumExportError("Trusted local owner ingress required")
    owner_only = audience == "local" and target_projection == "full"
    receipt_time = _normalize_utc_z(receipt_time)
    overlays = store.list_overlays(akousma_id)
    source_hash = canonical_legacy_sha256(record)
    if any(
        overlay.get("target_record_sha256") != source_hash
        or overlay.get("target_akousma_id") != akousma_id
        for overlay in overlays
    ):
        raise AuditumExportError("Overlay belongs to another source revision")
    effective = fold_overlays(record, overlays)
    check_source(record)
    check_source(effective)
    matched_attestations = [
        validate_attestation(
            _normalize_attestation(item), recorded_runs or [], akousma_id, receipt_time=receipt_time
        )
        for item in lineage_attestations or []
    ]
    reject_local_uri([record, overlays, matched_attestations, authority])
    export_context, public, decision = authorize_metadata(
        store,
        record,
        overlays,
        matched_attestations,
        audience,
        target_projection,
        disclosure_review,
    )
    sample_ids = research_identities(research_registry)
    sample_ids.update(str(value).removeprefix("sha256:") for value in research_sample_ids or ())
    audio = record.get("audio") or {}
    asset_id = audio.get("asset_id")
    actual_sha = _clean_sha256_hex(audio.get("content_hash"))
    resolved_audio_path = None
    uri = audio.get("uri")
    if isinstance(uri, str) and uri.startswith("akousmata://objects/"):
        candidate = store.resolve_uri(uri, content_hash=audio.get("content_hash"))
        if candidate is None:
            raise AuditumExportError("Unverifiable audio identity")
        if candidate.is_file():
            with open_regular(candidate) as handle:
                actual_sha = file_digest(handle)
            resolved_audio_path = candidate
    is_research = any(
        _is_research_sample(
            source,
            akousma_id=akousma_id,
            asset_id=asset_id,
            content_sha256=actual_sha,
            research_sample_ids=sample_ids,
        )
        for source in (record, effective)
    )
    releases = _load_releases(audio_releases)
    permitted, reason = (
        releases.permits(
            asset_id,
            audience,
            record_id=akousma_id,
            content_sha256=actual_sha,
            record_sha256=digest(record),
        )
        if asset_id and actual_sha
        else (False, "No verifiable source audio")
    )
    # The owner's public projection never grants asset IDs, source digests or
    # private release text. Keep registry diagnostics out of every public channel.
    if public is not None:
        authority = "khipu"
        if not permitted:
            reason = "No current audio release permits this export"
    if require_audio_release and (not permitted or is_research):
        raise AuditumExportError(reason if not permitted else "Research audio is not releasable")
    matched_release: AudioRelease | None = None
    audio_refusal_reason = refusal_policy_authority = effective_media_status = None
    effective_include_audio = False
    base_authority = authority.strip()
    if is_research:
        effective_media_status = "ephemeral_local"
        base_authority = refusal_policy_authority = RESEARCH_SAMPLE_ATTRIBUTION
        audio_refusal_reason = (
            "research sample is local only, marked ephemeral_local and refused from packed audio"
        )
    elif audio:
        if target_projection == "absent":
            effective_media_status = "absent"
        elif target_projection == "thin":
            if not permitted or not include_audio:
                raise AuditumExportError("External media require an active audio release")
            effective_media_status = "external"
            matched_release = releases.find(asset_id, audience, akousma_id)
        elif not include_audio or not permitted:
            effective_media_status = "withheld"
            base_authority = AUDIO_RELEASE_REFUSAL_ATTRIBUTION
            if include_audio:
                refusal_policy_authority = base_authority
            audio_refusal_reason = reason if include_audio else "audio omitted by export options"
        elif resolved_audio_path is None:
            effective_media_status = "absent"
            audio_refusal_reason = "audio bytes unavailable in store"
        else:
            matched_release = releases.find(asset_id, audience, akousma_id)
            effective_include_audio = True
            effective_media_status = "embedded"
    if matched_release is not None:
        reject_local_uri(matched_release.as_dict())
        # A Khipu release cannot supersede a withdrawal or expand the source
        # archive's audience. This also covers field-only public projections,
        # which are built directly with Core instead of the Akousma bridge.
        if store.media_revoked(akousma_id, actual_sha, audience=audience, for_export=True) or not (
            store.canonical_media_allowed(akousma_id, actual_sha, audience=audience)
        ):
            raise AuditumExportError("Source media authorization is not current")

    with tempfile.TemporaryDirectory(prefix="khipu-auditum-") as tmp_str:
        work_dir = Path(tmp_str) / "encounter.auditum.d"
        if public is None:
            akousma_to_auditum(
                record,
                store=store,
                output_path=work_dir,
                target_projection="full",
                local_only=True,
                include_audio=effective_include_audio,
                media_status=effective_media_status,
                authority=base_authority,
                overlays=overlays,
                include_markdown=True,
            )
        else:
            # Only Akousmata's field-scoped projection is public. Never place the
            # original record, overlay chain or owner-local disclosures in this bundle.
            media = []
            files = []
            if effective_include_audio or effective_media_status == "external":
                if resolved_audio_path is None:
                    raise AuditumExportError("External media identity is unavailable")
                ext = resolved_audio_path.suffix.lstrip(".")
                mime = {
                    "wav": "audio/wav",
                    "flac": "audio/flac",
                    "mp3": "audio/mpeg",
                    "ogg": "audio/ogg",
                    "m4a": "audio/mp4",
                }.get(ext)
                if mime is None:
                    raise AuditumExportError("Unsupported public audio format")
            if effective_include_audio:
                files.append(("m0", resolved_audio_path, ext, mime))
            elif effective_media_status == "external":
                media.append(
                    {
                        "id": "m0",
                        "status": "external",
                        "sha256": actual_sha,
                        "bytes": resolved_audio_path.stat().st_size,
                        "mime": mime,
                        "resolvers": ["cas:sha256:" + actual_sha],
                    }
                )
            elif effective_media_status:
                media.append(
                    {
                        "id": "m0",
                        "status": effective_media_status,
                        "absence_kind": "not_retained"
                        if is_research
                        else "refused"
                        if effective_media_status == "withheld"
                        else "unavailable",
                        "attributed_to": base_authority,
                    }
                )
            auditum.init_bundle(
                work_dir,
                subject="Public encounter",
                profiles=[KHIPU_PROFILE_ID],
                logical_ids=[f"urn:sfl:akousma:{akousma_id}"],
                created_at=_normalize_utc_z(record["created_at"]),
                media_entries=media,
                media_files=files,
                ext={KHIPU_PROFILE_ID: {"metadata": public}},
                media_absence=None
                if media or files
                else {"absence_kind": "unavailable", "attributed_to": base_authority},
            )

        manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
        genesis_id = manifest["genesis_id"]
        if public is not None and (
            store.forgotten(genesis_id)
            or (
                matched_release is not None
                and store.media_revoked(
                    akousma_id,
                    actual_sha,
                    genesis_id=genesis_id,
                    audience=audience,
                    for_export=True,
                )
            )
        ):
            raise AuditumExportError("Public encounter is no longer authorized")

        # 1. Attach decoupled Core governance media_release layer when audio was released & embedded
        embedded_entry = next(
            (m for m in manifest.get("media") or [] if m.get("status") in ("embedded", "external")),
            None,
        )
        release_layer_id: str | None = None
        if embedded_entry is not None and (
            matched_release is None or embedded_entry["sha256"] != matched_release.content_sha256
        ):
            raise AuditumExportError("Packaged media does not match the released bytes")
        if matched_release is not None and embedded_entry is not None:
            if public is None:
                rel_auth = matched_release.authorized_by.strip()[:512]
                release_basis = matched_release.basis[:512]
            else:
                # Core requires attribution and a basis. The detailed receipt stays local.
                rel_auth = "Audio release authority (identity withheld)"
                release_basis = "Khipu verified a current release for this media and audience"
            media_release_item: dict[str, Any] = {
                "media_sha256": embedded_entry["sha256"],
                "genesis_id": genesis_id,
                "audience": matched_release.audience[:256],
                "authorized_by": rel_auth,
                "basis": release_basis,
                "revoked": False,
            }
            if matched_release.expires_at:
                media_release_item["expires_at"] = _normalize_utc_z(matched_release.expires_at)

            khipu_release_ext: dict[str, Any] = {
                "contract": AUDIO_RELEASE_CONTRACT,
                "audience": matched_release.audience,
            }
            if public is None:
                khipu_release_ext.update(
                    asset_id=matched_release.asset_id,
                    record_id=matched_release.record_id,
                    record_sha256=matched_release.record_sha256,
                    revision=matched_release.revision,
                )
                if matched_release.source_terms:
                    khipu_release_ext["source_terms"] = matched_release.source_terms

            rel_layer: dict[str, Any] = {
                "kind": "governance",
                "subtype": "media_release",
                "authority": rel_auth,
                "media_releases": [media_release_item],
                "ext": {KHIPU_PROFILE_ID: khipu_release_ext},
            }
            release_layer_id, manifest = auditum.append_layer(
                work_dir,
                rel_layer,
                parent_ids=sorted(manifest["head_ids"]),
                created_at=_normalize_utc_z(matched_release.authorized_at),
                include_markdown=True,
            )
        elif refusal_policy_authority is not None and audio_refusal_reason is not None:
            khipu_refusal_ext: dict[str, Any] = {
                "policy": refusal_policy_authority,
                "media_status": effective_media_status,
            }
            if asset_id and public is None:
                khipu_refusal_ext["asset_id"] = asset_id
            refusal_layer: dict[str, Any] = {
                "kind": "governance",
                "subtype": "refusal",
                "authority": refusal_policy_authority,
                "absence_kind": "refused",
                "attributed_to": refusal_policy_authority,
                "reason": audio_refusal_reason[:2048],
                "content_included": False,
                "ext": {KHIPU_PROFILE_ID: khipu_refusal_ext},
            }
            _, manifest = auditum.append_layer(
                work_dir,
                refusal_layer,
                parent_ids=sorted(manifest["head_ids"]),
                created_at=receipt_time,
                include_markdown=True,
            )

        # 2. Append post-hoc lineage attestations as additive annotation layers (Rule 7)
        for att in matched_attestations:
            other_id = (
                att["parent_record_id"]
                if att["child_record_id"] == akousma_id
                else att["child_record_id"]
            )
            note_text = str(
                att.get("note")
                or "Post-hoc lineage attestation recorded by Khipu; does not supersede owner record."
            )
            ann_layer: dict[str, Any] = {
                "kind": "annotation",
                "target_layer_ids": [genesis_id],
                "annotation_type": "attestation",
                "actor": {"type": "ensemble", "id": authority.strip()[:512]},
                "relations": [
                    {
                        "relation_type": str(att["relation"])[:128],
                        "target_logical_id": f"urn:sfl:akousma:{other_id}",
                        "note": note_text[:2048],
                    }
                ],
                "note": note_text[:8192],
                "ext": {
                    KHIPU_PROFILE_ID: {
                        **att,
                        "supersedes_owner_record": False,
                    }
                },
            }
            _, manifest = auditum.append_layer(
                work_dir,
                ann_layer,
                parent_ids=sorted(manifest["head_ids"]),
                created_at=_normalize_utc_z(att["attested_at"]),
                include_markdown=True,
            )

        if not owner_only:
            projected_dir = Path(tmp_str) / "projected.auditum.d"
            export_context.update(
                evaluation_time=_normalize_utc_z(None),
                approved_receipts=[release_layer_id] if release_layer_id else [],
            )
            try:
                _, manifest, _ = auditum.project(
                    work_dir,
                    projected_dir,
                    target_projection=target_projection,
                    authority=authority.strip()[:512],
                    strip_audiences=["owner_local"],
                    strip_media=target_projection == "absent",
                    context=export_context,
                    created_at=receipt_time,
                    include_markdown=True,
                )
                if target_projection == "thin" and not any(
                    media["status"] == "external" for media in manifest["media"]
                ):
                    raise AuditumExportError("No explicitly reviewed external resolver")
                auditum.authorize_export(projected_dir, export_context)
            except auditum.AuditumError as exc:
                raise AuditumExportError("Unauthorized Auditum projection") from exc
            work_dir = projected_dir

        # 4. Verify unpacked bundle, pack deterministically, and re-verify packed archive
        pre_report = auditum.verify(work_dir, verify_signatures=False)
        pre_report.raise_if_invalid()

        packed_tmp = Path(tmp_str) / "out.auditum"
        auditum.pack(work_dir, packed_tmp, overwrite=True, verify_signatures=False)
        packed_report = auditum.verify(packed_tmp, verify_signatures=False)
        packed_report.raise_if_invalid()
        archive_bytes = packed_tmp.read_bytes()
        archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()

        if not owner_only:
            export_context["evaluation_time"] = _normalize_utc_z(None)
            auditum.authorize_export(packed_tmp, export_context)
        if (
            matched_release
            and not releases.permits(
                asset_id,
                audience,
                record_id=akousma_id,
                content_sha256=actual_sha,
                record_sha256=digest(record),
            )[0]
        ):
            raise AuditumExportError("Audio release is no longer current")
        written_path = None
        if output_path is not None:
            dst = Path(output_path)
            if dst.suffix != ".auditum":
                raise AuditumExportError("Export destination must be a packed .auditum file")
            publish(dst, archive_bytes, overwrite=overwrite)
            written_path = str(dst)

        final_manifest = packed_report.manifest or manifest
        return {
            "contract": EXPORT_CONTRACT,
            "akousma_id": akousma_id,
            "genesis_id": genesis_id,
            "head_ids": list(final_manifest["head_ids"]),
            "profiles": list(final_manifest["profiles"]),
            "projection": final_manifest["projection"],
            "audience": audience,
            "audio_included": any(
                m.get("status") == "embedded" for m in final_manifest.get("media") or []
            ),
            "media": deepcopy(final_manifest.get("media") or []),
            "audio_refusal_reason": audio_refusal_reason,
            "research_sample": is_research,
            "lineage_attestation_count": len(matched_attestations),
            "archive_sha256": archive_sha256,
            "authorization_sha256": digest(
                [
                    decision,
                    record,
                    overlays,
                    is_research,
                    matched_release.as_dict() if matched_release else None,
                ]
            ),
            "receipt_time": receipt_time,
            "archive_bytes": len(archive_bytes),
            "verified": packed_report.ok,
            "path": written_path,
            "bytes": archive_bytes if output_path is None else None,
        }


def build_session_collection(
    session_id: str,
    *,
    encounter_entries: list[dict[str, Any]],
    decision_records: list[dict[str, Any]] | None = None,
    ties: list[dict[str, Any]] | None = None,
    title: str | None = None,
    description: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Emit a schema-valid ``auditum.collection/1`` manifest for a Khipu session weave."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise AuditumExportError("session_id must be a non-empty string")
    if not isinstance(encounter_entries, list) or not encounter_entries:
        raise AuditumExportError("encounter_entries must contain at least one encounter")

    members: list[dict[str, Any]] = []
    has_sfl_logical = False
    for index, raw in enumerate(encounter_entries):
        if not isinstance(raw, dict):
            raise AuditumExportError(f"encounter_entries[{index}] must be an object")
        genesis_id = raw.get("genesis_id")
        if not isinstance(genesis_id, str) or not _SHA256_REF_RE.fullmatch(genesis_id):
            raise AuditumExportError(
                f"encounter_entries[{index}].genesis_id must be sha256:<64-hex>"
            )
        head_ids = raw.get("head_ids")
        if not isinstance(head_ids, list) or not head_ids:
            raise AuditumExportError(
                f"encounter_entries[{index}].head_ids must be a non-empty list"
            )
        dedup_heads: list[str] = []
        for hid in head_ids:
            if not isinstance(hid, str) or not _SHA256_REF_RE.fullmatch(hid):
                raise AuditumExportError(f"invalid head_id in encounter_entries[{index}]: {hid!r}")
            if hid not in dedup_heads:
                dedup_heads.append(hid)

        member: dict[str, Any] = {
            "genesis_id": genesis_id,
            "head_ids": dedup_heads,
        }
        logical_ids: list[str] = []
        if not isinstance(raw.get("logical_ids", []), list):
            raise AuditumExportError("Expected a list of logical IDs")
        for lid in raw.get("logical_ids", []):
            if not isinstance(lid, str) or not lid.strip() or lid.strip() in logical_ids:
                raise AuditumExportError("Invalid or duplicate logical ID")
            logical_ids.append(lid.strip())
        if isinstance(raw.get("akousma_id"), str) and raw["akousma_id"].strip():
            urn = f"urn:sfl:akousma:{raw['akousma_id'].strip()}"
            if urn not in logical_ids:
                logical_ids.append(urn)
        if logical_ids:
            member["logical_ids"] = logical_ids
            if any(lid.startswith("urn:sfl:akousma:") for lid in logical_ids):
                has_sfl_logical = True

        if isinstance(raw.get("role"), str) and raw["role"].strip():
            member["role"] = raw["role"].strip()[:128]
        if raw.get("offset_ms") is not None:
            val = raw["offset_ms"]
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0:
                raise AuditumExportError(f"encounter_entries[{index}].offset_ms must be >= 0")
            member["offset_ms"] = float(val)
        if raw.get("start_utc") is not None:
            member["start_utc"] = _normalize_utc_z(raw["start_utc"])
        if raw.get("duration_ms") is not None:
            val = raw["duration_ms"]
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0:
                raise AuditumExportError(f"encounter_entries[{index}].duration_ms must be >= 0")
            member["duration_ms"] = float(val)
        if "relative_path" in raw:
            rel_path = raw["relative_path"]
            if (
                not isinstance(rel_path, str)
                or not rel_path.strip()
                or rel_path != rel_path.strip()
            ):
                raise AuditumExportError("Invalid relative path")
            if not _SAFE_REL_PATH_RE.fullmatch(rel_path):
                raise AuditumExportError(f"unsafe relative_path in encounter_entries[{index}]")
            member["relative_path"] = rel_path
        if "resolver_uri" in raw:
            member["resolver_uri"] = raw["resolver_uri"]
        members.append(member)

    validated_ties: list[dict[str, Any]] = []
    for index, raw_tie in enumerate(ties or []):
        if not isinstance(raw_tie, dict):
            raise AuditumExportError(f"ties[{index}] must be an object")
        from_id = raw_tie.get("from_genesis_id")
        to_id = raw_tie.get("to_genesis_id")
        rel_type = raw_tie.get("relation_type")
        if not isinstance(from_id, str) or not _SHA256_REF_RE.fullmatch(from_id):
            raise AuditumExportError(f"ties[{index}].from_genesis_id must be sha256:<64-hex>")
        if not isinstance(to_id, str) or not _SHA256_REF_RE.fullmatch(to_id):
            raise AuditumExportError(f"ties[{index}].to_genesis_id must be sha256:<64-hex>")
        if not isinstance(rel_type, str) or not rel_type.strip():
            raise AuditumExportError(f"ties[{index}].relation_type must be non-empty")
        tie_item: dict[str, Any] = {
            "from_genesis_id": from_id,
            "to_genesis_id": to_id,
            "relation_type": rel_type.strip()[:128],
        }
        if isinstance(raw_tie.get("note"), str) and raw_tie["note"].strip():
            tie_item["note"] = raw_tie["note"].strip()[:2048]
        validated_ties.append(tie_item)

    normalized_decisions: list[dict[str, Any]] = []
    for index, raw_dec in enumerate(decision_records or []):
        if not isinstance(raw_dec, dict):
            raise AuditumExportError(f"decision_records[{index}] must be an object")
        dec_copy = deepcopy(raw_dec)
        dec_copy.setdefault("contract", DECISION_RECORD_CONTRACT)
        if dec_copy["contract"] != DECISION_RECORD_CONTRACT:
            raise AuditumExportError(
                f"decision_records[{index}] has unsupported contract {dec_copy['contract']!r}"
            )
        normalized_decisions.append(dec_copy)

    profiles = [KHIPU_PROFILE_ID]
    if has_sfl_logical:
        profiles.append(AUDITUM_AKOUSMA_PROFILE_ID)

    collection: dict[str, Any] = {
        "schema": COLLECTION_SCHEMA,
        "collection_id": f"khipu:session:{session_id.strip()}"[:256],
        "title": (
            title.strip()
            if isinstance(title, str) and title.strip()
            else f"Khipu session {session_id.strip()}"
        )[:512],
        "created_at": _normalize_utc_z(created_at),
        "profiles": profiles,
        "logical_ids": [f"urn:sfl:khipu:session:{session_id.strip()}"],
        "members": members,
        "ext": {
            KHIPU_PROFILE_ID: {
                "session_id": session_id.strip(),
                "decision_contract": DECISION_RECORD_CONTRACT,
                "decision_records": normalized_decisions,
            }
        },
    }
    if isinstance(description, str) and description.strip():
        collection["description"] = description.strip()[:4096]
    if validated_ties:
        collection["ties"] = validated_ties
    return validate_collection(collection)


__all__ = [
    "AUDIO_RELEASE_REFUSAL_ATTRIBUTION",
    "AuditumExportError",
    "COLLECTION_SCHEMA",
    "DECISION_RECORD_CONTRACT",
    "EXPORT_CONTRACT",
    "KHIPU_PROFILE_ID",
    "RESEARCH_SAMPLE_ATTRIBUTION",
    "build_session_collection",
    "export_encounter_auditum",
]
