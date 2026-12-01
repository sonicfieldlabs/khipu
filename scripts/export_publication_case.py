#!/usr/bin/env python3
"""Export one publication case as ``centaur/publication-case/v1``.

A reader kept apart from Khipu replays what Khipu retained. This is the
only path by which a retained case leaves Khipu, and everything it refuses
to do is as much the point as what it emits:

* The store is frozen into a staging snapshot and that copy is read. An export
  never writes to the workspace it reads, so running it during a session is
  safe, and — unlike the immutable read this replaced — it cannot silently miss
  a row the session committed. See ``khipu.store_snapshot``.
* **Audio requires a current owner grant and an exact audio authorization.** Without these the asset is
  named, its digest is carried, and the bytes stay here. ``--require-media``
  turns that into a refusal instead, for a case that is meant to be replayable.
* Absolute paths, hostnames, credentials and scratch directories are removed
  from every object, and the result is checked again before it is written. A
  disclosure failure aborts the export rather than trimming the field quietly.
* Nothing is computed that the records do not hold. Where a value is absent the
  bundle says so, in the vocabulary the paper uses: a claim carries its status,
  an aperture limit reads ``unknown``, and reproducibility is reported as one of
  four named levels rather than as a score.

Usage:
    python3 scripts/export_publication_case.py \
        --store <workspace>/akousmata --case amsterdam --out ./bundles
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from khipu import audio_release, media_packaging, trace_export  # noqa: E402
from khipu.disclosure_policy import (  # noqa: E402
    DisclosureError,
    check_editorial_decision,
    check_media_permitted,
    decision_scope,
    projection_for,
)
from khipu.export_safety import (  # noqa: E402
    checked_directory,
    digest,
    promote_new_directory,
)
from khipu.observatory_export import (  # noqa: E402
    PRIVACY_OMITTED_FIELDS,
    REPRODUCIBILITY_LEVELS,
)
from khipu.store_snapshot import SnapshotError, SnapshotSet  # noqa: E402

CONTRACT = "centaur/publication-case/v1"

# Checked against every string in the finished bundle. These are the shapes a
# private detail takes on this machine; a hit aborts the export.
DISCLOSURE = [
    (re.compile(r"/Users/[^/\s\"]+"), "an absolute home path"),
    (re.compile(r"/Library/Application Support"), "an application-support path"),
    (re.compile(r"\b[A-Za-z0-9-]+\.ts\.net\b"), "a Tailnet hostname"),
    (
        re.compile(r"\b(?:100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|192\.168)\.\d{1,3}\.\d{1,3}\b"),
        "a private address",
    ),
    (re.compile(r"(?i)\b(api[_-]?key|bearer|authorization)\b\s*[:=]"), "a credential"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{10,}"), "a Google API key"),
]


class ReadOnlyCaseStore:
    """The workspace store, frozen first and then read so it cannot change.

    Finding P0-05. This used to open the live store with ``mode=ro&immutable=1``
    and say so in the module docstring as a safety feature. It was the opposite:
    ``immutable=1`` is the caller promising SQLite that the file will not change,
    which licenses SQLite to skip locking and change detection. Against a
    workspace store that a session is still writing, the promise is false, and
    the documented consequence — a committed row that simply is not returned —
    was reproduced in a disposable fixture.

    The store is now copied into a staging snapshot with SQLite's online backup
    mechanism, which is built to run against a live writer. The frozen copy is
    then read immutably, where the flag is finally a true statement. The source
    is never written to, checkpointed, or held open across the export.
    """

    def __init__(
        self, root: Path, *, staging_dir: Path | None = None, workspace: Path | None = None
    ):
        path = Path(root).resolve() / "index.sqlite"
        if not path.is_file():
            raise ValueError(f"No Akousmata store at {path}")
        self.source = path
        self._snapshots = SnapshotSet(staging_dir)
        try:
            self.snapshot = self._snapshots.add("akousmata", path)
            self.conn = self.snapshot.connect()
        except BaseException:
            self._snapshots.close()
            raise
        self.trace_requested = workspace is not None

        # The control stores hold the receipts publication-case v1 never reached
        # (finding P0-03). They are frozen in the *same* snapshot set as the
        # records. The set records their actual intervals and enforces a join
        # window; independent copies do not become one transaction.
        self.control_snapshots: dict = {}
        self.control_unavailable: dict[str, str] = {}
        if workspace is not None:
            for name, relative in trace_export.CONTROL_STORES.items():
                store = Path(workspace) / relative
                if not store.is_file():
                    self.control_unavailable[name] = f"no store at {store.name}"
                    continue
                try:
                    self.control_snapshots[name] = self._snapshots.add(name, store)
                except BaseException:
                    self.close()
                    raise

    def extraction_receipt(self) -> dict:
        """Per-store watermarks and the instant each store was frozen.

        Kept out of the bundle's identity on purpose: a second export of
        identical content should not have to invent a new semantic release
        merely because it was extracted later."""
        return self._snapshots.receipt()

    def public_record(self, record_id: str) -> dict | None:
        try:
            from akousmata_app import publication

            return publication.public_record(self, record_id)
        except Exception as exc:
            raise DisclosureError("owner public projection unavailable or malformed") from exc

    def authority_state(self, records: list[dict], *, reviewer_group: str | None = None) -> dict:
        return {
            r["akousma_id"]: {
                "record_sha256": digest(r),
                "grant": self.grants(r["akousma_id"], reviewer_group=reviewer_group),
            }
            for r in records
        }

    def close(self) -> None:
        try:
            self.conn.close()
        finally:
            self._snapshots.close()

    def __enter__(self) -> ReadOnlyCaseStore:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def get(self, identifier: str) -> dict | None:
        """One record by id. Akousmata's grant check calls this to re-digest."""
        row = self.conn.execute(
            "SELECT akousma_id, record FROM akousmata WHERE akousma_id=?", (identifier,)
        ).fetchone()
        return self._decode_record(row) if row else None

    @staticmethod
    def _decode_record(row) -> dict:
        record = json.loads(row["record"])
        if (
            not isinstance(record, dict)
            or not isinstance(record.get("akousma_id"), str)
            or record["akousma_id"] != row["akousma_id"]
        ):
            raise ValueError("malformed record or mismatched stored identity; export refused")
        return record

    def records(self, like: str | None, identifiers: list[str] | None = None) -> list[dict]:
        """Select by stored content, or by explicit identity.

        Naming the records is the most contestable selection there is: a reader
        can see exactly which ones were chosen and ask why those. A content
        match is convenient and says less, so both travel in the bundle.
        """
        if identifiers:
            rows = self.conn.execute(
                "SELECT akousma_id, created_at, record FROM akousmata "
                f"WHERE akousma_id IN ({','.join('?' * len(identifiers))}) ORDER BY created_at",
                tuple(identifiers),
            ).fetchall()
            found = {self._decode_record(row)["akousma_id"] for row in rows}
            missing = [i for i in identifiers if i not in found]
            if missing:
                raise ValueError(f"No record for {', '.join(missing)}")
        elif like:
            rows = self.conn.execute(
                "SELECT akousma_id, created_at, record FROM akousmata "
                "WHERE record LIKE ? ORDER BY created_at",
                (f"%{like}%",),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT akousma_id, created_at, record FROM akousmata ORDER BY created_at"
            ).fetchall()
        records = [self._decode_record(row) for row in rows]
        if len({r["akousma_id"] for r in records}) != len(records):
            raise ValueError("duplicate stored record identity; export refused")
        return records

    def grants(self, record_id: str, *, reviewer_group: str | None = None) -> dict:
        """Ask Akousmata whether this record may be published. Never assume.

        Three outcomes, and they are not the same: granted, refused, and
        unable to ask. The third must not be reported as the second. An
        exporter that cannot reach the grant service has learned nothing about
        permission, and saying "no grant" would be a claim it cannot support.
        """
        if reviewer_group is not None:
            try:
                from akousmata_app import editorial_grants

                status = editorial_grants.grant_status(
                    self, record_id, reviewer_group=reviewer_group
                )
                return {
                    **status,
                    "granted": status["state"] == "granted",
                    "basis": status.get("basis", "No owner grant for this private reviewer group"),
                }
            except Exception as exc:
                return {
                    "state": "unavailable",
                    "granted": False,
                    "audience": "editorial",
                    "reviewer_group": reviewer_group,
                    "basis": f"Owner editorial grant could not be checked: {type(exc).__name__}",
                }
        try:
            from akousmata_app import publication
        except Exception as exc:
            return {
                "state": "unavailable",
                "granted": False,
                "basis": f"the grant service could not be reached: {type(exc).__name__}",
            }
        try:
            # grant_status reads the store, not a bare connection: it re-digests
            # the record to decide whether a grant is still current.
            status = dict(publication.grant_status(self, record_id) or {})
        except Exception as exc:
            return {
                "state": "unavailable",
                "granted": False,
                "basis": f"the grant service refused the query: {type(exc).__name__}",
            }
        # Akousmata's own vocabulary, carried through rather than flattened:
        # "granted" is a live grant, "unpublished" means none was ever made,
        # "stale" means the record changed after the grant, "revoked" means it
        # was withdrawn. Only the first lets media travel, and the other three
        # are different facts that a reader may want to tell apart.
        state = str(status.get("state") or "unpublished")
        granted = state == "granted"
        reasons = {
            "granted": "Akousmata holds a current grant",
            "unpublished": "Akousmata holds no grant for this record",
            "stale": "the record changed after its grant was made",
            "revoked": "the grant was withdrawn",
        }
        return {
            "state": state,
            "granted": granted,
            "fields": status.get("fields") or [],
            "basis": reasons.get(state, f"Akousmata reports state {state!r}"),
        }


def _model_name(value):
    """A model identity travels as a name, never as a path on someone's disk.

    Oída records a local model as the directory it was loaded from. The
    directory is machine detail; the leaf is the identity a reader needs, and it
    is what the paper's component table names.
    """
    if not isinstance(value, str) or "/" not in value:
        return value
    if value.startswith(("http://", "https://")):
        return value
    leaf = value.rstrip("/").rsplit("/", 1)[-1]
    return leaf or value


# An absolute POSIX path anywhere inside a string, including in prose. Model
# identities and bases embed them, so replacing whole values is not enough.
_ABSOLUTE_PATH = re.compile(r"(?<![\w:])/(?:[\w.@+-]+/)+[\w.@+-]+")


def _strip_paths(text: str) -> str:
    """Reduce any absolute path in a string to its leaf.

    The leaf is what a reader needs — which model, which file — and the
    directories above it are this machine's business. Applied to prose as well
    as to identifiers, because a claim's basis reads
    "/Users/.../MOSS-Audio-4B-Instruct dense audio caption".
    """
    if "://" in text:  # leave URLs alone; they are addresses, not local paths
        return text
    return _ABSOLUTE_PATH.sub(lambda m: m.group(0).rsplit("/", 1)[-1], text)


def _scrub(value):
    """Drop the fields that carry machine detail, at any depth."""
    if isinstance(value, dict):
        return {
            k: _scrub(v)
            for k, v in value.items()
            if k not in PRIVACY_OMITTED_FIELDS and k not in {"path", "data_ref", "uri"}
        }
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    if isinstance(value, str):
        return _strip_paths(value)
    return value


def _apparatus(apparatus: dict) -> dict:
    value = _scrub(apparatus)
    ids = value.get("model_ids")
    if isinstance(ids, list):
        value["model_ids"] = [_model_name(item) for item in ids]
    return value


def _account(record: dict) -> dict:
    listen = (record.get("listening") or {}).get("oida.listen") or {}
    payload = listen.get("payload") or {}
    provenance = payload.get("pass_provenance") or []
    first = provenance[0] if provenance else {}
    effective = first.get("effective_input") or {}
    return {
        "account_id": record.get("akousma_id"),
        "native_identity": {
            "owner": "akousmata",
            "kind": "record",
            "id": record.get("akousma_id"),
            "revision_sha256": digest(record),
        },
        "pass_provenance": _scrub(provenance),
        "created_at": record.get("created_at"),
        "title": payload.get("title"),
        "summary": payload.get("summary") or listen.get("summary"),
        "route_namespaces": sorted(record.get("listening") or {}),
        "model": _model_name(first.get("model")),
        "provider": first.get("provider"),
        # The four limits, reported only where a receipt holds them.
        "effective_input": {
            "status": effective.get("status", "unknown"),
            "sample_rate_hz": effective.get("sample_rate_hz", "unknown"),
            "channels": effective.get("channels", "unknown"),
            "duration_s": effective.get("duration_s", "unknown"),
            "sha256": effective.get("sha256"),
        },
        "apparatus": _apparatus(payload.get("apparatus") or {}),
        "disagreements": _scrub(payload.get("disagreements") or []),
        "listening_identity": (record.get("extensions") or {}).get("oida.listening_identity"),
    }


def _asset(
    record: dict,
    grant: dict,
    include_media: bool,
    *,
    projection=None,
    resolver=None,
    media_dir=None,
    packaged: list | None = None,
    releases=None,
    dry_run=False,
) -> dict | None:
    """One asset, with permission and packaging kept apart.

    Finding P0-06: ``media_included`` used to be ``granted and include_media`` —
    a claim about permission wearing the clothes of a claim about bytes. It is
    now whatever ``media_packaging`` actually achieved.
    """
    audio = record.get("audio") or {}
    if not audio:
        return None
    granted = bool(grant.get("granted"))
    state = grant.get("state", "unavailable")
    asset_id = audio.get("asset_id")

    if projection is None:
        permitted, permission_reason = False, "an explicit disclosure projection is required"
    else:
        permitted, permission_reason = check_media_permitted(
            projection,
            state,
            asset_id=str(asset_id),
            releases=releases,
            record_id=record.get("akousma_id"),
            record_sha256=digest(record),
            content_sha256=media_packaging.normalise_hash(audio.get("content_hash")),
        )

    result = media_packaging.package_asset(
        asset_id=str(asset_id),
        content_hash=audio.get("content_hash"),
        permitted=permitted and include_media,
        permission_reason=(permission_reason if permitted else permission_reason),
        resolver=resolver,
        media_dir=media_dir,
        dry_run=dry_run,
    )
    if packaged is not None:
        packaged.append(result)

    return {
        "asset_id": audio.get("asset_id"),
        "account_id": record.get("akousma_id"),
        "type": audio.get("type"),
        "content_hash": audio.get("content_hash"),
        "duration_seconds": audio.get("duration_seconds"),
        "sample_rate": audio.get("sample_rate"),
        "channels": audio.get("channels"),
        "grant": {
            "state": grant.get("state", "unavailable"),
            "granted": granted,
            "basis": grant.get("basis"),
            **{
                key: grant[key]
                for key in ("audience", "reviewer_group", "revision", "record_sha256", "expires_at")
                if key in grant
            },
        },
        # True only where bytes were located by digest, copied and re-verified
        # after writing. Without that the asset is still named and digested, so
        # a reader can see what exists and that it did not travel — which is not
        # the same as the asset not existing.
        "media_included": result.included,
        "media_path": result.relative_path,
        "media_sha256": result.sha256,
        "media_size_bytes": result.size_bytes,
        # Withheld, permission-unknown, unretained and digest-mismatched are
        # four different states, and the reason says which one applies.
        "withheld_reason": None if result.included else result.reason,
    }


# The paper's claim grammar, in the order §6 introduces it. A claim carries its
# status; the status is not a confidence and does not rank the claims.
CLAIM_STATUSES = ("heard", "measured", "inferred", "interpreted", "speculative", "undetermined")


def _claims(record: dict) -> list[dict]:
    """Every claim each AKOÚŌ route made, with the status that route gave it.

    Claims live under each route's ``claim_summary``, keyed by status, not on
    the auditum listenings. Routes are kept apart: five readings of one array
    are five accounts, and flattening them into one list would be the averaging
    the record exists to refuse. Each claim names the account it belongs to, so
    a reader can attribute it; a claim that cannot be attributed is not one.
    """
    out = []
    for namespace, block in sorted((record.get("listening") or {}).items()):
        summary = ((block or {}).get("payload") or {}).get("claim_summary") or {}
        for status in CLAIM_STATUSES:
            for claim in summary.get(status) or []:
                out.append(
                    {
                        "account_id": record.get("akousma_id"),
                        "route": namespace,
                        "status": status,
                        "statement": claim.get("statement"),
                        "basis": claim.get("basis"),
                        "source": claim.get("source"),
                        "confidence": claim.get("confidence"),
                    }
                )
    return out


def _governance(record: dict) -> dict:
    """What the record says about absence, action and refusal.

    Absence is a state, not silence: an honest absence names what was not
    retained and under which rule. A route decision records a gate and its
    outcome. Neither is a claim about the sound, so neither is mixed in with
    the claims.
    """
    auditum = record.get("auditum") or {}
    return {
        "honest_absences": _scrub(auditum.get("honest_absences") or []),
        "route_decisions": _scrub(auditum.get("route_decisions") or []),
        "actions": _scrub(auditum.get("actions") or []),
        "disagreements": _scrub(auditum.get("disagreements") or []),
    }


def _relations(records: list[dict]) -> list[dict]:
    """Only relations the records state. Nothing is drawn between neighbours."""
    known = {r.get("akousma_id") for r in records}
    out = []
    for record in records:
        lineage = record.get("lineage") or {}
        for parent in lineage.get("parent_akousma_ids") or []:
            out.append(
                {
                    "from": parent,
                    "to": record.get("akousma_id"),
                    "type": "derivation",
                    "traffic": "audio" if record.get("audio") else "context",
                    "basis": f"lineage.parent_akousma_ids; operation={lineage.get('operation')}",
                    "both_ends_in_case": parent in known,
                }
            )
    return out


def _reproducibility(records: list[dict], assets: list[dict], packaged: list | None = None) -> dict:
    # Finding P0-06, second half. "reached: replayable" was set when *any* asset
    # carried the flag, so one playable sound made a whole case sound replayable.
    # The level still names the best reached, but the scope says for which
    # assets, and a reader following a case can tell which sounds they can hear.
    included = [a for a in assets if a.get("media_included")]
    replayable = bool(included)
    scope = (
        media_packaging.reproducibility_scope(packaged)
        if packaged is not None
        else {
            "playable_asset_ids": [a["asset_id"] for a in included],
            "unplayable_asset_ids": [a["asset_id"] for a in assets if not a.get("media_included")],
            "scope": f"{len(included)} of {len(assets)} assets can be played from this bundle",
        }
    )
    return {
        "levels": REPRODUCIBILITY_LEVELS,
        "reached": "replayable" if replayable else "inspectable",
        "asset_scope": scope,
        "basis": (
            f"{len(included)} of {len(assets)} assets had permitted bytes copied and "
            "verified, so those sounds can be played again from this bundle. The "
            "others cannot, and each says why."
            if replayable
            else "records and their limits can be read; no media travelled"
        ),
        "not_reached": {
            "rerunnable": "needs a qualified environment and permitted inputs",
            "reproducible_result": "needs stated comparison criteria, which no case here states",
        },
    }


def producer() -> dict:
    """Who made this bundle. The artifact must be able to say which Khipu instance it
    shows: the snapshot the v28 evidence came from and the one that exported
    this are different programs, and a colophon that names only one is wrong
    about the other."""
    import subprocess
    import tomllib

    version = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["version"]
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True
            ).stdout.strip()
        )
    except Exception:
        commit, dirty = None, None
    return {
        "system": "Khipu",
        "version": version,
        "commit": commit,
        "tree_dirty": dirty,
        "exporter": Path(__file__).name,
        "exporter_contract": CONTRACT,
    }


def check_disclosure(bundle: dict) -> list[str]:
    text = json.dumps(bundle, ensure_ascii=False)
    return [why for pattern, why in DISCLOSURE if pattern.search(text)]


def _trace(store: ReadOnlyCaseStore, records: list[dict], case_id: str) -> dict:
    """The run, decision, authority, job and review receipts for these records."""
    sources = trace_export.open_sources(store.control_snapshots, store.control_unavailable)
    record_ids = {r.get("akousma_id") for r in records if r.get("akousma_id")}
    try:
        return trace_export.build_trace(sources, record_ids, case_id=case_id)
    finally:
        for conn in sources.connections.values():
            conn.close()


def build(
    store: ReadOnlyCaseStore,
    case_id: str,
    like: str | None,
    include_media: bool,
    require_media: bool,
    identifiers: list[str] | None = None,
    *,
    audience: str = "local",
    media_dir: Path | None = None,
    audio_roots: tuple[Path, ...] = (),
    with_trace: bool = True,
    station_root: Path | None = None,
    disclosure_decision: Path | None = None,
    prepare_decision: bool = False,
    reviewer_group: str | None = None,
) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", case_id):
        raise ValueError("case must be a safe identifier (letters, digits, underscore, hyphen)")
    records = store.records(like, identifiers)
    if not records:
        raise ValueError(f"No records matched case {case_id!r}")

    # Finding P0-08: an export now names the audience it was authorised for.
    # An unknown audience is refused here rather than resolved to whatever
    # projection still runs.
    projection = projection_for(audience)
    if reviewer_group is not None and (
        audience != "editorial" or not isinstance(reviewer_group, str) or not reviewer_group.strip()
    ):
        raise DisclosureError(
            "reviewer group requires the editorial audience and a nonempty identity"
        )
    if audience == "editorial" and (include_media or require_media) and not reviewer_group:
        raise DisclosureError("editorial audio requires an explicit private reviewer group")
    # Enforce the join policy before touching any media. Snapshot receipts are
    # not a claim of global transactional consistency.
    extraction = store.extraction_receipt()
    if audience == "public":
        if include_media or require_media:
            raise DisclosureError("public metadata exports carry no audio")
        records_public = [
            p for r in records if (p := store.public_record(r["akousma_id"])) is not None
        ]
        return {
            "contract": "centaur/publication-metadata/v1",
            "audience": "public",
            "records": records_public,
            "disclosure": {
                "audience": "public",
                "sections": ["records"],
                "omissions": "Only owner-approved fields travel; native traces, selection and authorizations are withheld.",
            },
        }
    resolver = (
        media_packaging.MediaResolver(roots=tuple(audio_roots))
        if include_media and audio_roots
        else None
    )
    packaged: list = []
    # Audio permission is separate from Akousmata's metadata grant, and both are
    # required (P0-06). An unreadable release file raises rather than silently
    # meaning "no releases".
    releases = audio_release.AudioReleases.load(station_root)

    accounts, assets, claims, governance = [], [], [], []
    for record in records:
        grant = (
            store.grants(record.get("akousma_id"), reviewer_group=reviewer_group)
            if reviewer_group
            else store.grants(record.get("akousma_id"))
        )
        if reviewer_group and grant.get("state") != "granted":
            raise DisclosureError(
                "owner private metadata grant is not current for the selected reviewer group"
            )
        account = _account(record)
        account["claim_counts"] = {
            status: sum(1 for c in _claims(record) if c["status"] == status)
            for status in CLAIM_STATUSES
        }
        accounts.append(account)
        governance.append({"account_id": record.get("akousma_id"), **_governance(record)})
        asset = _asset(
            record,
            grant,
            include_media,
            projection=projection,
            resolver=resolver,
            media_dir=media_dir,
            packaged=packaged,
            releases=releases,
            dry_run=True,
        )
        if asset:
            assets.append(asset)
        claims.extend(_claims(record))

    if require_media and not any(a["media_included"] for a in assets):
        reasons = sorted(
            {str(a.get("withheld_reason")) for a in assets if a.get("withheld_reason")}
        )
        raise ValueError(
            "--require-media was given and no media travelled. Refusing to export a "
            "case that claims to be replayable. Reasons: "
            + ("; ".join(reasons) if reasons else "no assets in this case")
        )

    if not projection.governance:
        # The public projection carries no governance block: absences, decisions
        # and actions quote and describe records that a metadata grant never
        # covered.
        governance = []
    if not projection.native_claim_text:
        for claim in claims:
            claim["statement"] = None
            claim["redacted"] = (
                f"native claim text does not travel to the {projection.audience} audience"
            )

    # A bundle declares the contract it actually satisfies. With a trace it is
    # v2; without one it remains a perfectly valid v1 bundle, so an export taken
    # without --workspace is not mislabelled as carrying receipts it does not.
    trace = (
        _trace(store, records, case_id)
        if with_trace
        and (getattr(store, "control_snapshots", None) or getattr(store, "trace_requested", False))
        else None
    )

    bundle = {
        "contract": trace_export.CONTRACT if trace else CONTRACT,
        "case_id": case_id,
        "exported_at": datetime.now(UTC).isoformat(),
        "producer": {
            **producer(),
            "exporter_contract": trace_export.CONTRACT if trace else CONTRACT,
        },
        "extraction": extraction,
        "selection": {
            **({"reviewer_group": reviewer_group} if reviewer_group else {}),
            "match": like,
            "record_ids": list(identifiers or []),
            "record_count": len(records),
            "note": (
                "Selected by explicit record identity; the selection is stated so it can be contested."
                if identifiers
                else "Selected by stored content match; the selection is stated so it can be contested."
            ),
        },
        "accounts": accounts,
        "assets": assets,
        "claims": claims,
        "governance": governance,
        "relations": _relations(records),
        **({"trace": trace} if trace else {}),
        "reproducibility": _reproducibility(records, assets, packaged),
        "disclosure": {
            **projection.describe(),
            "audio_releases": [
                {
                    "record_id": r["akousma_id"],
                    "asset_id": r["audio"]["asset_id"],
                    "authorization_revision": release.revision,
                }
                for r in records
                if r.get("audio", {}).get("asset_id")
                if (release := releases.find(r["audio"]["asset_id"], audience, r["akousma_id"]))
                and release.revision is not None
            ],
        },
        "media_manifest": media_packaging.manifest(packaged, audience=audience),
        "cannot_establish": [
            "An account is not a hearing. Reading a report is not receiving the sound.",
            "Several accounts of one encounter may all be legitimate; none is promoted here.",
            "A digest proves which bytes were read, not what caused the sound.",
        ],
    }
    envelope = {"contract", "case_id", "exported_at", "disclosure"}
    bundle = {k: v for k, v in bundle.items() if k in projection.sections or k in envelope}
    bundle = _scrub(bundle)
    # Only this typed manifest may retain a path. Native paths remain scrubbed.
    if "media_manifest" in projection.sections:
        bundle["media_manifest"] = media_packaging.manifest(packaged, audience=audience)
    if audience == "editorial":
        scope = decision_scope(bundle, records)
        if prepare_decision:
            bundle["disclosure"]["approval_proposal"] = {
                "contract": "centaur/editorial-disclosure/v1",
                "audience": audience,
                "state": "unapproved",
                "revision": 1,
                "decision_id": "",
                "authorized_by": "",
                "reviewer": "",
                "basis": "",
                "authorized_at": "",
                "expires_at": "",
                "scope": scope,
            }
        else:
            bundle["disclosure"]["decision"] = check_editorial_decision(disclosure_decision, scope)
    problems = check_disclosure(bundle)
    if problems:
        raise DisclosureError("bundle contains " + ", ".join(sorted(set(problems))))
    # Pure preflight: build never copies, even when a legacy caller passes a
    # media_dir. Included flags describe the verified proposed bundle until the
    # transaction below copies and verifies it; previews are explicitly labeled.
    return bundle


def copy_media(bundle: dict, records: list[dict], roots: tuple[Path, ...], staging: Path) -> None:
    resolver = media_packaging.MediaResolver(roots)
    for record in records:
        for asset in bundle.get("assets", []):
            if asset["account_id"] != record["akousma_id"] or not asset["media_included"]:
                continue
            result = media_packaging.package_asset(
                asset_id=asset["asset_id"],
                content_hash=asset["media_sha256"],
                permitted=True,
                permission_reason="approved preflight",
                resolver=resolver,
                media_dir=staging / "media",
            )
            if (
                not result.included
                or result.sha256 != asset["media_sha256"]
                or result.relative_path != asset["media_path"]
                or result.size_bytes != asset["media_size_bytes"]
            ):
                raise DisclosureError("media changed during staging; nothing published")


def staged_files_manifest(bundle: dict, staging: Path, filename: str) -> dict:
    expected = {
        entry["path"]: entry
        for entry in bundle.get("media_manifest", {}).get("entries", [])
        if entry["media_included"]
    }
    files = []
    paths = [p for p in staging.rglob("*") if p.is_file()]
    if {p.relative_to(staging).as_posix() for p in paths} != {*expected, filename}:
        raise DisclosureError("unexpected or missing staged files")
    for path in sorted(paths):
        relative = path.relative_to(staging).as_posix()
        sha = media_packaging.sha256_of(path)
        size = path.stat().st_size
        if relative in expected and (
            sha != expected[relative]["sha256"] or size != expected[relative]["size_bytes"]
        ):
            raise DisclosureError("staged file does not match the approved media manifest")
        files.append({"path": relative, "sha256": sha, "size_bytes": size})
    return {
        "contract": "centaur/export-files/v1",
        "files": files,
        "excludes": "export-files.json itself; this digest manifest is not a signature",
    }


def export_transaction(
    *,
    root: Path,
    case_id: str,
    like=None,
    identifiers=None,
    workspace=None,
    audience="local",
    station_root=None,
    audio_roots=(),
    include_media=False,
    require_media=False,
    out=None,
    dry_run=False,
    disclosure_decision=None,
    prepare_decision=False,
    reviewer_group=None,
) -> dict:
    """Preflight, stage privately, revalidate live authority, publish once.

    Owner stores remain read-only. Final validation is a fresh observation, not
    a distributed lock against future owner revocations or downloaded copies.
    """
    if prepare_decision and (not dry_run or audience != "editorial"):
        raise DisclosureError("decision preparation requires --audience editorial --dry-run")
    destination = Path(out).absolute() if out is not None else None
    if not dry_run:
        if destination is None:
            raise ValueError("an output directory is required")
        checked_directory(destination.parent)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("output must be a new directory; existing releases are immutable")
    kwargs = dict(
        case_id=case_id,
        like=like,
        identifiers=identifiers,
        include_media=include_media,
        require_media=require_media,
        audience=audience,
        audio_roots=audio_roots,
        station_root=station_root,
        disclosure_decision=disclosure_decision,
        prepare_decision=prepare_decision,
        reviewer_group=reviewer_group,
    )
    with ReadOnlyCaseStore(root, workspace=workspace) as store:
        bundle = build(store, **kwargs)
        records = store.records(like, identifiers)
        authority = store.authority_state(records, reviewer_group=reviewer_group)
    if dry_run:
        return {"preview_only": True, "published": False, "bundle": bundle}
    with tempfile.TemporaryDirectory(
        prefix=".centaur-export-", dir=destination.parent
    ) as temporary:
        staging = Path(temporary)
        copy_media(bundle, records, audio_roots, staging)
        filename = f"publication-case-{case_id}.json"
        (staging / filename).write_text(
            json.dumps(bundle, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        )
        file_manifest = staged_files_manifest(bundle, staging, filename)
        (staging / "export-files.json").write_text(json.dumps(file_manifest, indent=2) + "\n")
        # Final check after all staged writes, using a new owner snapshot. It
        # catches changed records, grants, expiries and revoked scoped decisions.
        with ReadOnlyCaseStore(root) as current:
            latest = current.records(None, [r["akousma_id"] for r in records])
            if current.authority_state(latest, reviewer_group=reviewer_group) != authority:
                raise DisclosureError("record or owner grant changed during export")
            if audience == "public":
                fresh = [
                    p for r in latest if (p := current.public_record(r["akousma_id"])) is not None
                ]
                if fresh != bundle["records"]:
                    raise DisclosureError("public authority changed during export")
        if audience == "editorial":
            receipt = check_editorial_decision(disclosure_decision, decision_scope(bundle, records))
            if receipt != bundle["disclosure"]["decision"]:
                raise DisclosureError("editorial decision changed during export")
        releases = audio_release.AudioReleases.load(station_root)
        for asset in bundle.get("assets", []):
            if asset["media_included"]:
                record = next(r for r in records if r["akousma_id"] == asset["account_id"])
                allowed, _ = check_media_permitted(
                    projection_for(audience),
                    authority[asset["account_id"]]["grant"]["state"],
                    asset_id=asset["asset_id"],
                    record_id=asset["account_id"],
                    content_sha256=asset["media_sha256"],
                    record_sha256=digest(record),
                    releases=releases,
                )
                if not allowed:
                    raise DisclosureError("audio authority changed during export")
                release = releases.find(asset["asset_id"], audience, asset["account_id"])
                if not any(
                    r["authorization_revision"] == release.revision
                    and r["record_id"] == asset["account_id"]
                    and r["asset_id"] == asset["asset_id"]
                    for r in bundle["disclosure"]["audio_releases"]
                ):
                    raise DisclosureError("audio authorization revision changed during export")
        promote_new_directory(staging, destination)
    return bundle


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--store", required=True, help="the workspace's akousmata directory")
    parser.add_argument("--case", required=True, help="an identifier for this bundle")
    parser.add_argument("--match", help="select records whose stored JSON contains this string")
    parser.add_argument(
        "--record",
        action="append",
        default=[],
        metavar="AKOUSMA_ID",
        help="select this record by identity; repeatable, and refused if one is missing",
    )
    parser.add_argument(
        "--out", help="directory to write the bundle into; not needed with --dry-run"
    )
    parser.add_argument(
        "--workspace",
        help="workspace root, so the complete trace can join the "
        "Khipu's run, decision and generation receipts",
    )
    parser.add_argument(
        "--audience",
        default="local",
        choices=sorted(__import__("khipu.disclosure_policy", fromlist=["PROJECTIONS"]).PROJECTIONS),
        help="which projection this export is authorised for",
    )
    parser.add_argument(
        "--station-root",
        metavar="DIR",
        help="workspace station directory holding audio-releases.json",
    )
    parser.add_argument(
        "--reviewer-group",
        help="exact owner private reviewer-group identity; required for editorial audio",
    )
    parser.add_argument(
        "--audio-root",
        action="append",
        default=[],
        metavar="DIR",
        help="owner audio directory to resolve permitted bytes from; repeatable",
    )
    parser.add_argument(
        "--include-media",
        action="store_true",
        help="copy permitted audio into <out>/media, verified by digest",
    )
    parser.add_argument(
        "--require-media",
        action="store_true",
        help="refuse unless at least one asset carries a grant",
    )
    parser.add_argument("--dry-run", action="store_true", help="print, write nothing")
    parser.add_argument(
        "--disclosure-decision", type=Path, help="explicit exact-content editorial approval JSON"
    )
    parser.add_argument(
        "--prepare-editorial-decision",
        action="store_true",
        help="dry-run only: print an UNAPPROVED review proposal",
    )
    args = parser.parse_args()

    if not args.out and not args.dry_run:
        parser.error("--out is required unless --dry-run is given")
    if args.record and args.match:
        parser.error("Choose --match or --record, not both: a selection states one rule")
    if args.include_media and not args.dry_run and not args.audio_root:
        parser.error(
            "--include-media needs at least one --audio-root to resolve bytes from. "
            "Without one the exporter could only assert that media travelled, which "
            "is the defect this option was repaired for."
        )

    try:
        result = export_transaction(
            root=Path(args.store),
            case_id=args.case,
            like=args.match,
            identifiers=args.record,
            workspace=Path(args.workspace) if args.workspace else None,
            audience=args.audience,
            out=args.out,
            dry_run=args.dry_run,
            audio_roots=tuple(Path(r) for r in args.audio_root),
            station_root=Path(args.station_root) if args.station_root else None,
            include_media=args.include_media,
            require_media=args.require_media,
            disclosure_decision=args.disclosure_decision,
            prepare_decision=args.prepare_editorial_decision,
            reviewer_group=args.reviewer_group,
        )
    except (DisclosureError, ValueError, OSError, SnapshotError, media_packaging.MediaError) as exc:
        raise SystemExit(f"Refusing to export: {exc}") from None
    if args.dry_run:
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        print(f"published {args.out} ({result['contract']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
