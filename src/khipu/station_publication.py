"""Editorial publications of one session (`telar/station-publication/v1`).

A Station package (`station_package`) is a local copy: its audience is ``local`` and the
Station section's sharing settings decide what it holds. A publication is the same envelope
written for a named editorial audience, and those settings do not decide it. It carries
exactly the authority the publication-case exporter already requires, applied to a session:

* **Records.** A record summary or tag list travels only while Akousmata holds a current grant
  for the record (an editorial grant for the named reviewer group, or its publication grant).
  Otherwise the answer is ``not_shared`` and says why.
* **Audio.** A sound's bytes travel only under an exact audio release for the
  ``editorial`` audience that names these exact bytes. The release binds to the record whose
  audio they are; a rendered sound that no record carries binds to GERM's own identity for it.
  A record's audio also needs the record's grant. Research samples never travel.
* **The decision.** An approved editorial disclosure decision whose scope is this exact
  projection: the session, the reviewer group, every record's digest, every sound's digest
  and the digest of the timeline, content and audio index together. ``prepare`` returns the
  unapproved decision to review; any later change needs a new approval.
* **Producer.** A publication names a committed Khipu: a dirty tree or a checkout without a
  commit is refused.

The build stages privately, verifies what it staged, then reads everything again from the
owners, fresh, and promotes only if the projection, the decision and every byte are unchanged.
A completed publication cannot be recalled by a later revocation; its manifest says so.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from .audio_release import AudioReleases
from .disclosure_policy import EDITORIAL_DECISION as DECISION_CONTRACT
from .disclosure_policy import DisclosureError, check_editorial_decision_value
from .export_safety import digest
from .station_package import (
    AUDIO_FILE_BYTES,
    AUDIO_TOTAL_BYTES,
    PackageError,
    scan,
    verify,
)
from .store_snapshot import SnapshotSet

CONTRACT = "telar/station-publication/v1"
AUDIENCE = "editorial"

#: What an editorial publication may carry, independent of the local Station settings.
#: Program names stay out: they are operator-typed and may say anything (D-03).
CONTENT = {
    "record_summaries": True,
    "tags": True,
    "source_labels": True,
    "decision_reasons": True,
    "program_names": False,
    "sound_titles": True,
    "reports": True,
}
AUDIO = {"generated": True, "input_excerpts": True, "research_samples": False}

CANNOT_ESTABLISH = [
    "This publication was written for a named editorial audience; it is not a public licence.",
    "Content and audio were resolved when it was written; a grant, release or decision withdrawn later does not recall this copy.",
    "Research samples (radio input kept by Oída for local research) are never published.",
    "A digest shows which bytes were written, not who is entitled to them beyond the stated authority.",
]

REPO = Path(__file__).resolve().parents[2]


class PublicationError(ValueError):
    pass


def producer(version: str | None = None, source_sha256: str | None = None) -> dict:
    """The committed Khipu that writes the publication. Refuses a dirty tree."""
    # A source checkout must establish its own Git root. Installed distributions
    # verify an embedded payload identity; ancestor Git repositories never count.
    if not (REPO / "pyproject.toml").is_file():
        from .producer_provenance import verify_installed

        try:
            identity = verify_installed(Path(__file__).resolve().parent.parent)
            if version is not None and version != identity["version"]:
                raise ValueError("Producer version differs from installed build")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise PublicationError(
                "Installed editorial producer identity unavailable or mismatched; a committed Khipu build is required"
            ) from exc
        value = dict(
            system="Khipu",
            version=identity["version"],
            commit=identity["commit"],
            tree_dirty=False,
            exporter="station_publication.py",
            exporter_contract=CONTRACT,
            source_sha256=identity["source_sha256"],
            payload_sha256=identity["payload_sha256"],
            provenance_contract=identity["contract"],
        )
        return value
    try:
        git_root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if Path(git_root).resolve() != REPO.resolve():
            raise ValueError("Producer checkout has no own Git identity")
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=REPO,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        )
    except Exception:
        commit, dirty = None, None
    if not commit or not re.fullmatch(r"[0-9a-f]{40}", commit) or dirty is not False:
        raise PublicationError(
            "An editorial publication names a committed Khipu; this checkout is dirty or has no commit"
        )
    if version is None:
        import tomllib

        version = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["version"]
    value = {
        "system": "Khipu",
        "version": version,
        "commit": commit,
        "tree_dirty": False,
        "exporter": "station_publication.py",
        "exporter_contract": CONTRACT,
    }
    if source_sha256:
        value["source_sha256"] = source_sha256
    return value


class RecordStore:
    """A frozen, read-only copy of the workspace's Akousmata index, as Akousmata's grant
    functions expect it: ``get`` re-reads a record and ``conn`` reaches the grant tables."""

    def __init__(self, workspace: Path):
        import sqlite3

        path = Path(workspace) / "akousmata" / "index.sqlite"
        if not path.is_file():
            raise PublicationError("No Akousmata store in this workspace; nothing can be granted")
        self._snapshots = SnapshotSet()
        try:
            self.conn = self._snapshots.add("akousmata", path).connect()
            self.conn.row_factory = sqlite3.Row
        except BaseException:
            self._snapshots.close()
            raise

    def close(self):
        try:
            self.conn.close()
        finally:
            self._snapshots.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def get(self, identifier: str) -> dict | None:
        row = self.conn.execute(
            "SELECT akousma_id, record FROM akousmata WHERE akousma_id=?", (identifier,)
        ).fetchone()
        if row is None:
            return None
        record = json.loads(row["record"])
        if not isinstance(record, dict) or record.get("akousma_id") != row["akousma_id"]:
            raise PublicationError("A stored record does not match its identity; refused")
        return record

    def carrying(self, sha256: str) -> list[dict]:
        """Records whose audio is exactly these bytes."""
        rows = self.conn.execute(
            "SELECT akousma_id FROM akousmata WHERE content_hash=? ORDER BY akousma_id",
            (f"sha256:{sha256}",),
        ).fetchall()
        records = [self.get(row["akousma_id"]) for row in rows]
        return [
            r
            for r in records
            if r
            and str(((r.get("audio") or {}).get("content_hash")) or "").removeprefix("sha256:")
            == sha256
        ]

    def grant(self, record_id: str, reviewer_group: str | None) -> dict:
        """Akousmata's own answer; being unable to ask is reported, never read as a refusal."""
        try:
            if reviewer_group:
                from akousmata_app import editorial_grants

                status = editorial_grants.grant_status(
                    self, record_id, reviewer_group=reviewer_group
                )
            else:
                from akousmata_app import publication

                status = dict(publication.grant_status(self, record_id) or {})
        except Exception as exc:
            return {"state": "unavailable", "reason": type(exc).__name__}
        state = str(status.get("state") or "unpublished")
        out = {"state": state}
        for key in ("revision", "expires_at", "reviewer_group"):
            if key in status:
                out[key] = status[key]
        return out


def settings_for(service) -> dict:
    """The local settings' shape, with the editorial projection's values."""
    current = copy.deepcopy(service.settings.read())
    current["streams"] = {name: True for name in current["streams"]}
    current["content"] = {**current["content"], **CONTENT}
    current["audio"] = {**current["audio"], **AUDIO}
    return current


def _read_bytes(location: Path) -> tuple[str, int]:
    from .export_safety import open_regular

    state, size = hashlib.sha256(), 0
    with open_regular(location) as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            size += len(chunk)
            if size > AUDIO_FILE_BYTES:
                raise PublicationError("A sound exceeds the publication audio limit")
            state.update(chunk)
    return state.hexdigest(), size


def _germ_subject(sound: dict) -> dict:
    # GERM's sound ids can embed a slug of the generation prompt; its library key is opaque.
    # The id is bound through the digest and never written out.
    identity = {k: sound.get(k) for k in ("sound_id", "key", "kind", "memory_ids")}
    if not isinstance(sound.get("key"), str) or not re.fullmatch(r"[0-9a-f]{64}", sound["key"]):
        raise PublicationError("GERM names no opaque key for this sound")
    asset = f"germ:{sound['key']}"
    return {
        "kind": "germ_output",
        "asset_id": asset,
        "record_id": asset,
        "record_sha256": digest(identity),
    }


def project(
    service, store: RecordStore, key: str, *, reviewer_group, include_audio, fresh=False, shape=None
):
    """The editorial projection of one session, with where each included sound's bytes are.

    Returns ``(public, locations)``: ``public`` is everything that would be written, and
    ``locations`` maps an included alias to its owner-resolved file.

    ``shape`` (the relay's settings) may only narrow: ``settings(value)`` turns content off,
    ``keep(event)`` leaves events out, and ``audio(event)`` names a reason to leave a sound
    out before its release is even asked. Grants, releases and the decision still govern."""
    settings = settings_for(service)
    if shape is not None:
        settings = shape.settings(settings)
    try:
        timeline = service.session_timeline(key, settings, fresh_owners=fresh)
    except (KeyError, ValueError) as exc:
        raise PublicationError(f"No such session: {key}") from exc
    if shape is not None:
        from . import station_projection

        timeline = station_projection.finalize_timeline(
            dict(timeline, events=[e for e in timeline["events"] if shape.keep(e)])
        )

    records = sorted(
        {e["subject"]["id"] for e in timeline["events"] if e["kind"] == "memory.record_retained"}
    )
    grants = {rid: store.grant(rid, reviewer_group) for rid in records}
    authority_records = []
    for rid in records:
        record = store.get(rid)
        authority_records.append(
            {
                "record_id": rid,
                "record_sha256": digest(record) if record else None,
                **grants[rid],
            }
        )

    refs = {}
    for event in timeline["events"]:
        ref = event.get("content_ref")
        if ref:
            refs[json.dumps(ref, sort_keys=True)] = ref
    content = []
    for ref in refs.values():
        if ref.get("kind") == "record_summary":
            state = (grants.get(ref.get("id")) or store.grant(ref.get("id"), reviewer_group))[
                "state"
            ]
            if state != "granted":
                content.append(
                    {
                        "ref": ref,
                        "state": "not_shared",
                        "reason": f"Akousmata holds no current grant for this record ({state})",
                    }
                )
                continue
        content.append(service.content(ref, settings))

    rows, audio_authority, locations = [], [], {}
    if include_audio:
        session_records = set(records)
        wanted: dict[str, dict] = {}
        left_out: set[str] = set()
        for event in timeline["events"]:
            alias = (event.get("refs") or {}).get("sound")
            facts = event.get("facts") or {}
            if not isinstance(alias, str) or event["kind"] not in {
                "sounding.rendered",
                "sounding.available",
            }:
                continue
            refused = shape.audio(event) if shape is not None else None
            if refused:
                if alias not in wanted and alias not in left_out:
                    left_out.add(alias)
                    rows.append(
                        {
                            "alias": alias,
                            "role": "input",
                            "records": (event.get("refs") or {}).get("records") or [],
                            "state": "not_included",
                            "reason": refused,
                        }
                    )
                continue
            if facts.get("sound_kind") == "research_sample":
                rows.append(
                    {
                        "alias": alias,
                        "role": "input",
                        "records": (event.get("refs") or {}).get("records") or [],
                        "state": "not_included",
                        "reason": "research sample: local only, never published",
                    }
                )
            elif alias not in wanted:
                role = (
                    "output"
                    if event["kind"] == "sounding.rendered" or facts.get("sound_role") == "output"
                    else "input"
                )
                wanted[alias] = {"alias": alias, "role": role}
        releases = AudioReleases.load(service.workspace / "station")
        total = 0
        for alias, row in sorted(wanted.items()):
            try:
                sound = service.audible(alias, settings)
                if "research_sample" in sound:
                    raise PublicationError("research sample")
                location = service.path(sound)
                sha, size = _read_bytes(location)
            except Exception as exc:
                detail = getattr(exc, "detail", None) or str(exc)
                rows.append({**row, "state": "not_included", "reason": str(detail)[:200]})
                continue
            carriers = store.carrying(sha)
            carriers.sort(key=lambda r: (r["akousma_id"] not in session_records, r["akousma_id"]))
            if carriers:
                record = carriers[0]
                subject = {
                    "kind": "record",
                    "asset_id": str((record.get("audio") or {}).get("asset_id")),
                    "record_id": record["akousma_id"],
                    "record_sha256": digest(record),
                }
                grant = grants.get(record["akousma_id"]) or store.grant(
                    record["akousma_id"], reviewer_group
                )
                if grant["state"] != "granted":
                    rows.append(
                        {
                            **row,
                            "state": "not_included",
                            "reason": f"the record these bytes belong to has no current grant ({grant['state']})",
                            "release_subject": subject,
                            "sha256": sha,
                        }
                    )
                    continue
            elif row["role"] == "output":
                subject = _germ_subject(sound)
            else:
                rows.append(
                    {
                        **row,
                        "state": "not_included",
                        "reason": "no record carries these bytes, so no audio release can name them",
                        "sha256": sha,
                    }
                )
                continue
            permitted, reason = releases.permits(
                subject["asset_id"],
                AUDIENCE,
                record_id=subject["record_id"],
                content_sha256=sha,
                record_sha256=subject["record_sha256"],
            )
            if not permitted:
                rows.append(
                    {
                        **row,
                        "state": "not_included",
                        "reason": reason[:300],
                        "release_subject": subject,
                        "sha256": sha,
                    }
                )
                continue
            if total + size > AUDIO_TOTAL_BYTES:
                rows.append(
                    {**row, "state": "not_included", "reason": "over the publication audio limit"}
                )
                continue
            total += size
            release = releases.find(subject["asset_id"], AUDIENCE, subject["record_id"])
            peaks = service.peaks(alias, location)
            linked = sorted(
                session_records & set(sound.get("memory_ids") or [])
                if isinstance(sound, dict)
                else []
            )
            rows.append(
                {
                    **row,
                    **({"records": linked} if linked else {}),
                    "state": "included",
                    "file": f"audio/{sha}{location.suffix.lower()}",
                    "sha256": sha,
                    "bytes": size,
                    "peaks": {
                        k: peaks.get(k)
                        for k in (
                            "state",
                            "bins",
                            "duration_seconds",
                            "analyzed_start_seconds",
                            "analyzed_end_seconds",
                            "partial",
                            "reason",
                        )
                        if k in peaks
                    },
                }
            )
            audio_authority.append(
                {
                    "alias": alias,
                    "subject_kind": subject["kind"],
                    "asset_id": subject["asset_id"],
                    "record_id": subject["record_id"],
                    "release_revision": release.revision if release else None,
                }
            )
            locations[alias] = location

    public = {
        "timeline": timeline,
        "content": content,
        "audio": {"requested": bool(include_audio), "items": rows},
        "authority": {"records": authority_records, "audio": audio_authority},
        "settings": {k: settings[k] for k in ("streams", "content", "audio")},
    }
    return public, locations


def scope_of(key: str, reviewer_group, public: dict) -> dict:
    """What an approval binds: this session and group, these records and bytes, this content."""
    return {
        "session": key,
        "reviewer_group": reviewer_group,
        "records": {r["record_id"]: r["record_sha256"] for r in public["authority"]["records"]},
        "sounds": {
            r["alias"]: r["sha256"] for r in public["audio"]["items"] if r["state"] == "included"
        },
        "content_sha256": digest(
            {k: public[k] for k in ("timeline", "content", "audio", "authority", "settings")}
        ),
    }


def prepare(service, key: str, *, reviewer_group=None, include_audio=True, shape=None) -> dict:
    """The unapproved decision for this exact projection, with what it would and would not carry."""
    with RecordStore(service.workspace) as store:
        public, _ = project(
            service, store, key, reviewer_group=reviewer_group, include_audio=include_audio,
            shape=shape,
        )  # fmt: skip
    items = public["audio"]["items"]
    return {
        "contract": DECISION_CONTRACT,
        "audience": AUDIENCE,
        "state": "unapproved",
        "revision": 1,
        "decision_id": "",
        "authorized_by": "",
        "reviewer": "",
        "basis": "",
        "authorized_at": "",
        "expires_at": "",
        "scope": scope_of(key, reviewer_group, public),
        "review": {
            "note": "Approve by filling decision_id, authorized_by, reviewer, basis, authorized_at and expires_at and setting state to approved. The review block is not part of the approved scope.",
            "events": len(public["timeline"]["events"]),
            "records_without_grant": [
                {"record_id": r["record_id"], "state": r["state"]}
                for r in public["authority"]["records"]
                if r["state"] != "granted"
            ],
            "content_not_shared": sum(1 for c in public["content"] if c["state"] != "shared"),
            "sounds_included": sum(1 for r in items if r["state"] == "included"),
            "sounds_needing_release": [
                {
                    "alias": r["alias"],
                    "role": r["role"],
                    "content_sha256": r["sha256"],
                    **r["release_subject"],
                    "reason": r["reason"],
                }
                for r in items
                if r["state"] != "included" and r.get("release_subject")
            ],
            "sounds_not_publishable": [
                {"alias": r.get("alias"), "role": r.get("role"), "reason": r.get("reason")}
                for r in items
                if r["state"] != "included" and not r.get("release_subject")
            ],
        },
    }


def _write(path: Path, value) -> tuple[str, int]:
    data = (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest(), len(data)


def build(
    service,
    key: str,
    destination: Path,
    *,
    decision: dict,
    reviewer_group=None,
    include_audio=True,
    workspace: dict | None = None,
    producer_value: dict | None = None,
    shape=None,
) -> dict:
    """Write one publication to ``destination``, which must not exist. Returns the manifest."""
    from .export_safety import checked_directory, open_regular, promote_new_directory

    made_by = producer_value or producer()
    destination = Path(destination).absolute()
    checked_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise PublicationError("A publication is written to a new directory; this one exists")
    with RecordStore(service.workspace) as store:
        public, locations = project(
            service, store, key, reviewer_group=reviewer_group, include_audio=include_audio,
            shape=shape,
        )  # fmt: skip
    scope = scope_of(key, reviewer_group, public)
    try:
        receipt = check_editorial_decision_value(decision, scope)
    except DisclosureError as exc:
        raise PublicationError(str(exc)) from exc

    with tempfile.TemporaryDirectory(
        prefix=".station-publication-", dir=destination.parent
    ) as staging_name:
        staging = Path(staging_name) / "publication"
        staging.mkdir(mode=0o700)
        files = {}
        included = [r for r in public["audio"]["items"] if r["state"] == "included"]
        if included:
            (staging / "audio").mkdir()
        for row in included:
            state, copied = hashlib.sha256(), 0
            temporary = staging / "audio" / "copy.tmp"
            with open_regular(locations[row["alias"]]) as source, temporary.open("xb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    copied += len(chunk)
                    if copied > row["bytes"]:
                        raise PublicationError("A sound changed while copying; retry")
                    state.update(chunk)
                    target.write(chunk)
            if copied != row["bytes"] or state.hexdigest() != row["sha256"]:
                raise PublicationError("A sound changed while copying; retry")
            temporary.replace(staging / row["file"])
            files[row["file"]] = (row["sha256"], row["bytes"])
        for name, value in (
            ("timeline.json", public["timeline"]),
            (
                "content.json",
                {
                    "contract": "telar/station-content/v1",
                    "audience": AUDIENCE,
                    "items": public["content"],
                },
            ),
            ("audio.json", public["audio"]),
        ):
            problems = scan(json.dumps(value, ensure_ascii=False))
            if problems:
                raise PublicationError(
                    f"Refusing to write {name}: it contains {', '.join(problems)}"
                )
            files[name] = _write(staging / name, value)
        manifest = {
            "contract": CONTRACT,
            "created_at": datetime.now(UTC).isoformat(),
            "producer": made_by,
            "workspace": workspace,
            "session": public["timeline"]["session"],
            "audience": AUDIENCE,
            "reviewer_group": reviewer_group,
            "decision": receipt,
            "authority": public["authority"],
            "sharing": public["settings"],
            "counts": {
                "events": len(public["timeline"]["events"]),
                "content": len(public["content"]),
                "content_shared": sum(1 for c in public["content"] if c.get("state") == "shared"),
                "audio_included": len(included),
                "audio_bytes": sum(r["bytes"] for r in included),
            },
            "files": [
                {"path": name, "sha256": sha, "bytes": size}
                for name, (sha, size) in sorted(files.items())
            ],
            "cannot_establish": public["timeline"]["cannot_establish"] + CANNOT_ESTABLISH,
        }
        problems = scan(json.dumps(manifest, ensure_ascii=False))
        if problems:
            raise PublicationError(
                f"Refusing to write the manifest: it contains {', '.join(problems)}"
            )
        _write(staging / "manifest.json", manifest)
        verify_publication(staging)
        # Everything again, fresh from the owners, before anything exists at the destination.
        try:
            with service.reads.lock:
                service.reads.cache.clear()
            with RecordStore(service.workspace) as store:
                again, again_locations = project(
                    service,
                    store,
                    key,
                    reviewer_group=reviewer_group,
                    include_audio=include_audio,
                    fresh=True,
                    shape=shape,
                )
            if scope_of(key, reviewer_group, again) != scope:
                raise PublicationError(
                    "The session, a record, a grant, a release or a sound changed during the build; prepare and approve again"
                )
            check_editorial_decision_value(decision, scope)
            for row in included:
                sha, size = _read_bytes(again_locations[row["alias"]])
                if sha != row["sha256"] or size != row["bytes"]:
                    raise PublicationError("A sound changed during the build; retry")
            promote_new_directory(staging, destination)
        except PublicationError:
            raise
        except DisclosureError as exc:
            raise PublicationError(str(exc)) from exc
        except Exception as exc:
            raise PublicationError(
                "Final authorization could not be established; nothing was written"
            ) from exc
    return manifest


def verify_publication(directory: Path) -> dict:
    """Every check a package gets, under this contract and audience, plus the authority."""
    try:
        manifest = verify(directory, contract=CONTRACT, audience=AUDIENCE)
    except PackageError as exc:
        raise PublicationError(str(exc)) from exc
    made_by = manifest.get("producer") or {}
    if (
        not re.fullmatch(r"[0-9a-f]{40}", str(made_by.get("commit")))
        or made_by.get("tree_dirty") is not False
    ):
        raise PublicationError("A publication must name a committed, clean Khipu")
    receipt = manifest.get("decision")
    if (
        not isinstance(receipt, dict)
        or receipt.get("contract") != DECISION_CONTRACT
        or not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("decision_sha256")))
        or type(receipt.get("revision")) is not int
        or not isinstance(receipt.get("scope"), dict)
        or receipt["scope"].get("session") != manifest["session"]["key"]
    ):
        raise PublicationError("A publication must carry the receipt of its approved decision")
    authority = manifest.get("authority")
    if not isinstance(authority, dict) or not isinstance(authority.get("records"), list):
        raise PublicationError("A publication must state the authority it rests on")
    granted = {
        r.get("record_id")
        for r in authority["records"]
        if isinstance(r, dict) and r.get("state") == "granted"
    }
    directory = Path(directory)
    content = json.loads((directory / "content.json").read_text())
    for item in content["items"]:
        if (
            item["state"] == "shared"
            and item["ref"].get("kind") == "record_summary"
            and item["ref"].get("id") not in granted
        ):
            raise PublicationError("A record's text travelled without its grant")
    released = {r.get("alias") for r in authority.get("audio") or [] if isinstance(r, dict)}
    audio = json.loads((directory / "audio.json").read_text())
    for row in audio["items"]:
        if row["state"] == "included" and row.get("alias") not in released:
            raise PublicationError("A sound travelled without its audio release")
        if row["state"] == "included" and "research" in str(row.get("reason", "")):
            raise PublicationError("Research samples are never published")
    if receipt["scope"].get("sounds") != {
        row["alias"]: row["sha256"] for row in audio["items"] if row["state"] == "included"
    }:
        raise PublicationError("The published sounds are not the ones the decision approved")
    return manifest
