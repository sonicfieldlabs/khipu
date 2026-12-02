"""Offline Listening Station packages (`telar/station-package/v1`).

A package is one execution's timeline, frozen with what the Station would have
been shown at export time, so the Station can replay it with Khipu stopped:

* ``timeline.json``: the session as `/api/station/v1/sessions/.../timeline` serves it:
  the enabled streams only, workspace record numbers, and routing-dependent events
  withheld when Oída does not disclose them.
* ``content.json``: every content reference in that timeline, resolved under the
  sharing settings and current visibility, in the state Khipu gave it (shared,
  withheld, not shared, missing). Nothing withheld is resolved into the package.
* ``audio/<sha256>.<ext>`` and ``audio.json``: only when asked for, and only sounds the
  audio settings admit, named by the digest of their bytes, with their peaks.
* ``manifest.json``: producer, workspace, session, audience, the settings in force,
  and the SHA-256 and size of every other file.

Rules the exporters already keep: the destination is a new directory, staged
privately and promoted with an atomic no-replace rename; every JSON file is scanned for
home paths, Tailnet hosts, private addresses and credentials before promotion; an
existing directory is never replaced. A package is local and private. It is not
publication: its audience is ``local``, and a later withholding cannot recall a copy
already written.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import station_projection as sp

CONTRACT = "telar/station-package/v1"
AUDIO_FILE_BYTES = 64 * 1024 * 1024
AUDIO_TOTAL_BYTES = 512 * 1024 * 1024

SCAN = [
    (re.compile(r"(?:/(?:Users|home)/|[A-Za-z]:\\\\)"), "an absolute home path"),
    (re.compile(r"\b[A-Za-z0-9-]+\.ts\.net\b"), "a Tailnet hostname"),
    (
        re.compile(r"\b(?:100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|192\.168)\.\d{1,3}\.\d{1,3}\b"),
        "a private address",
    ),
    (
        re.compile(r"(?i)\b(?:api[_-]?key|bearer|authorization|password|secret)\b\s*[:=]"),
        "a credential",
    ),
]

CANNOT_ESTABLISH = [
    "Content was resolved when this package was written; a record withheld later is not recalled from this copy.",
    "Audio is present only where the sharing settings admitted it at export time.",
    "Research samples (radio input kept by Oída for local research) are never written into a package.",
]


class PackageError(ValueError):
    pass


def scan(text: str) -> list[str]:
    return sorted({why for pattern, why in SCAN if pattern.search(text)})


def _write(path: Path, value) -> tuple[str, int]:
    data = (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest(), len(data)


def slug(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", key).strip("-")[:80] or "session"


def build(
    service,
    key: str,
    destination: Path,
    *,
    include_audio: bool,
    workspace: dict | None = None,
    producer: dict | None = None,
) -> dict:
    """Write one package to ``destination``, which must not exist. Returns the manifest."""
    from .export_safety import checked_directory, open_regular, promote_new_directory

    settings = service.settings.read()
    destination = Path(destination).absolute()
    checked_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise PackageError("A package is written to a new directory; this one exists")
    try:
        timeline = service.session_timeline(key, settings)
    except (KeyError, ValueError) as exc:
        raise PackageError(f"No such session: {key}") from exc

    refs = {}
    for item in timeline["events"]:
        ref = item.get("content_ref")
        if ref:
            refs[json.dumps(ref, sort_keys=True)] = ref
    content = [service.content(ref, settings) for ref in refs.values()]

    audio_rows = []
    wanted: dict[str, dict] = {}
    if include_audio:
        records = {
            e["subject"]["id"] for e in timeline["events"] if e["kind"] == "memory.record_retained"
        }
        for item in timeline["events"]:
            alias = (item.get("refs") or {}).get("sound")
            facts = item.get("facts") or {}
            if not isinstance(alias, str) or item["kind"] not in {
                "sounding.rendered",
                "sounding.available",
            }:
                continue
            if facts.get("sound_kind") == "research_sample":
                audio_rows.append(
                    {
                        "alias": alias,
                        "role": "input",
                        "records": (item.get("refs") or {}).get("records") or [],
                        "state": "not_included",
                        "reason": "research sample: local only, never exported",
                    }
                )
            elif item["kind"] == "sounding.rendered" or facts.get("sound_role") == "output":
                wanted[alias] = {"alias": alias, "role": "output"}
        try:
            for sound in service.reads.library():
                alias = sp.sound_alias(sound["sound_id"])
                if sp.sound_role(sound.get("kind")) == "input" and records & set(
                    sound.get("memory_ids") or []
                ):
                    wanted.setdefault(
                        alias,
                        {
                            "alias": alias,
                            "role": "input",
                            "records": sorted(records & set(sound.get("memory_ids") or [])),
                        },
                    )
        except Exception as exc:  # the library being unreachable means no inputs, said so below
            audio_rows.append(
                {"state": "unavailable", "reason": f"GERM library unreadable: {type(exc).__name__}"}
            )

    with tempfile.TemporaryDirectory(
        prefix=".station-package-", dir=destination.parent
    ) as staging_name:
        staging = Path(staging_name) / "package"
        staging.mkdir(mode=0o700)
        total = 0
        if wanted:
            (staging / "audio").mkdir()
        for alias, row in sorted(wanted.items()):
            try:
                location = service.path(service.audible(alias, settings))
            except Exception as exc:
                detail = getattr(exc, "detail", None) or str(exc)
                audio_rows.append({**row, "state": "not_included", "reason": str(detail)[:200]})
                continue
            size = location.stat().st_size
            if size > AUDIO_FILE_BYTES or total + size > AUDIO_TOTAL_BYTES:
                audio_rows.append(
                    {**row, "state": "not_included", "reason": "over the package audio limit"}
                )
                continue
            # Hold a no-follow descriptor and bound reads even if the source grows.
            digest_state = hashlib.sha256()
            copied = 0
            temporary = staging / "audio" / "copy.tmp"
            with open_regular(location) as source, temporary.open("xb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    copied += len(chunk)
                    if copied > AUDIO_FILE_BYTES or total + copied > AUDIO_TOTAL_BYTES:
                        raise PackageError("Audio grew beyond the package limit")
                    digest_state.update(chunk)
                    target.write(chunk)
            if copied != size:
                raise PackageError("Audio changed while copying; retry the export")
            digest = digest_state.hexdigest()
            name = f"audio/{digest}{location.suffix.lower()}"
            temporary.replace(staging / name)
            total += size
            peaks = service.peaks(alias, location)
            audio_rows.append(
                {
                    **row,
                    "state": "included",
                    "file": name,
                    "sha256": digest,
                    "bytes": size,
                    "peaks": {
                        k: peaks.get(k) for k in ("state", "bins", "duration_seconds", "reason")
                    },
                }
            )

        files = {}
        for name, value in (
            ("timeline.json", timeline),
            (
                "content.json",
                {"contract": "telar/station-content/v1", "audience": "local", "items": content},
            ),
            ("audio.json", {"requested": include_audio, "items": audio_rows}),
        ):
            text = json.dumps(value, ensure_ascii=False)
            problems = scan(text)
            if problems:
                raise PackageError(f"Refusing to write {name}: it contains {', '.join(problems)}")
            files[name] = _write(staging / name, value)
        for row in audio_rows:
            if row.get("state") == "included":
                files[row["file"]] = (row["sha256"], row["bytes"])
        manifest = {
            "contract": CONTRACT,
            "created_at": datetime.now(UTC).isoformat(),
            "producer": producer or {"system": "Khipu"},
            "workspace": workspace,
            "session": timeline["session"],
            "audience": "local",
            "authorization": {
                "protocol": "revalidate-before-promotion/v1",
                "settings_revision": settings["revision"],
                "timeline_sha256": files["timeline.json"][0],
                "content_sha256": files["content.json"][0],
                "audio": [
                    {"alias": row["alias"], "sha256": row["sha256"]}
                    for row in audio_rows
                    if row.get("state") == "included"
                ],
            },
            "sharing": {k: settings[k] for k in ("streams", "content", "audio")},
            "counts": {
                "events": len(timeline["events"]),
                "content": len(content),
                "content_shared": sum(1 for c in content if c.get("state") == "shared"),
                "audio_included": sum(1 for r in audio_rows if r.get("state") == "included"),
                "audio_bytes": total,
            },
            "files": [
                {"path": name, "sha256": digest, "bytes": size}
                for name, (digest, size) in sorted(files.items())
            ],
            "cannot_establish": timeline["cannot_establish"] + CANNOT_ESTABLISH,
        }
        problems = scan(json.dumps(manifest, ensure_ascii=False))
        if problems:
            raise PackageError(f"Refusing to write the manifest: it contains {', '.join(problems)}")
        _write(staging / "manifest.json", manifest)
        # Validate the staged artifact before the final authorization pass. No
        # destination exists until all dependency checks succeed.
        verify(staging)
        try:
            current = service.settings.read()
            if current != settings:
                raise PackageError("Sharing settings changed during export; retry")
            with service.reads.lock:
                service.reads.cache.clear()
            if service.session_timeline(key, current, fresh_owners=True) != timeline:
                raise PackageError("Timeline or disclosure changed during export; retry")
            for previous in content:
                if service.content(previous["ref"], current) != previous:
                    raise PackageError("Content or its permission changed during export; retry")
            for row in audio_rows:
                if row.get("state") != "included":
                    continue
                sound = service.audible(row["alias"], current)
                if "research_sample" in sound:
                    raise PackageError("Research samples cannot be exported")
                location = service.path(sound)
                digest_state = hashlib.sha256()
                size = 0
                with open_regular(location) as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        size += len(chunk)
                        if size > AUDIO_FILE_BYTES:
                            raise PackageError("Audio changed during export")
                        digest_state.update(chunk)
                if size != row["bytes"] or digest_state.hexdigest() != row["sha256"]:
                    raise PackageError("Audio changed during export; retry")
            with service.settings.lock:
                if service.settings.read() != settings:
                    raise PackageError("Sharing settings changed during final validation; retry")
                promote_new_directory(staging, destination)
        except PackageError:
            raise
        except Exception as exc:
            raise PackageError(
                "Final export authorization could not be established; retry"
            ) from exc
    return manifest


def validate_manifest(value, *, contract: str = CONTRACT, audience: str = "local") -> dict:
    """The bounded package envelope shared by the exporter and verifier.

    An editorial publication (`station_publication`) is the same envelope under its own
    contract and the ``editorial`` audience; everything else is checked alike."""
    if not isinstance(value, dict) or value.get("contract") != contract:
        raise PackageError("Not a Station package")
    session = value.get("session")
    if (
        not isinstance(session, dict)
        or session.get("kind") not in sp.SESSION_KINDS
        or not isinstance(session.get("id"), str)
        or not session["id"]
        or session.get("key") != f"{session['kind']}:{session['id']}"
    ):
        raise PackageError("Invalid package session")
    if not isinstance(value.get("producer"), dict) or not isinstance(
        value["producer"].get("system"), str
    ):
        raise PackageError("Invalid package producer")
    if value.get("workspace") is not None and not isinstance(value["workspace"], dict):
        raise PackageError("Invalid package workspace")
    for container, fields in (
        (session, ("key", "id", "status", "started_at", "ended_at")),
        (value["producer"], ("system", "version", "source_sha256")),
        (value.get("workspace") or {}, ("name", "slug", "kind", "id")),
    ):
        if any(
            k in container and (not isinstance(container[k], str) or len(container[k]) > 400)
            for k in fields
        ):
            raise PackageError("Invalid package display field")
    try:
        datetime.fromisoformat(value["created_at"])
    except (KeyError, TypeError, ValueError):
        raise PackageError("Invalid package timestamp") from None
    if value.get("audience") != audience:
        raise PackageError(f"This envelope must have the {audience} audience")
    sharing = value.get("sharing")
    if not isinstance(sharing, dict) or any(
        not isinstance(v, dict) or any(type(flag) is not bool for flag in v.values())
        for v in sharing.values()
    ):
        raise PackageError("Invalid package sharing")
    counts = value.get("counts")
    if not isinstance(counts, dict) or any(type(n) is not int or n < 0 for n in counts.values()):
        raise PackageError("Invalid package counts")
    if not isinstance(value.get("cannot_establish"), list) or any(
        not isinstance(s, str) for s in value["cannot_establish"]
    ):
        raise PackageError("Invalid package limitations")
    files = value.get("files")
    if not isinstance(files, list) or not 3 <= len(files) <= 10000:
        raise PackageError("Invalid package file list")
    seen, total = set(), 0
    for row in files:
        if not isinstance(row, dict):
            raise PackageError("Invalid package file entry")
        name, digest, size = row.get("path"), row.get("sha256"), row.get("bytes")
        if not isinstance(name, str) or not re.fullmatch(
            r"(?:timeline|content|audio)\.json|audio/[0-9a-f]{64}\.(?:wav|flac|mp3|ogg|oga|m4a|opus|aiff|aif|webm|aac|caf)",
            name,
        ):
            raise PackageError("Unsafe package path")
        if name in seen or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PackageError("Duplicate path or invalid digest")
        limit = 32 * 1024 * 1024 if name.endswith(".json") else AUDIO_FILE_BYTES
        if type(size) is not int or not 0 <= size <= limit:
            raise PackageError("Invalid package file size")
        if name.startswith("audio/") and name.split("/")[1].split(".")[0] != digest:
            raise PackageError("Audio filename disagrees with digest")
        seen.add(name)
        total += size
    if (
        not {"timeline.json", "content.json", "audio.json"} <= seen
        or total > AUDIO_TOTAL_BYTES + 96 * 1024 * 1024
    ):
        raise PackageError("Missing indexes or excessive package size")
    return value


PACKAGE_NAME = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9._-]{1,160}")
PACKAGE_FILE = re.compile(r"(?:[a-z_]+\.json|audio/[0-9a-f]{64}\.[a-z0-9]{2,5})")
FILE_TYPES = {
    ".json": "application/json",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".m4a": "audio/mp4",
    ".opus": "audio/opus",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".webm": "audio/webm",
    ".aac": "audio/aac",
    ".caf": "audio/x-caf",
}


def file_limit(file: str) -> int:
    if file == "manifest.json":
        return 1024 * 1024
    return 32 * 1024 * 1024 if file.endswith(".json") else 128 * 1024 * 1024


def _open_held(root: Path, name: str, file: str):
    """A read handle on one package file, with no symlink at any component.

    Directories are walked with no-follow descriptors and the file is opened with
    O_NOFOLLOW; the open descriptor is then checked against the path it came from
    (device, inode, real path) and against the size limit for its kind of file."""
    import os
    import stat

    from .export_safety import open_directory

    if not PACKAGE_NAME.fullmatch(name) or not PACKAGE_FILE.fullmatch(file):
        raise PackageError("Unsafe package path")
    path = Path(os.path.abspath(root)) / name / file
    with open_directory(path.parent) as directory:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            held = os.fstat(fd)
            current = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            if (
                not stat.S_ISREG(held.st_mode)
                or held.st_size > file_limit(file)
                or (current.st_dev, current.st_ino) != (held.st_dev, held.st_ino)
                or os.path.realpath(path) != str(path)
            ):
                raise PackageError("Unsafe package file")
            return os.fdopen(fd, "rb"), held.st_size
        except BaseException:
            os.close(fd)
            raise


def open_package_file(root: Path, name: str, file: str):
    """``(handle, size, media type)`` for a package's manifest or a file it lists.

    Serves the Station page's Packages mode, which verifies every file's size and
    digest against the manifest before it uses it. Nothing here is an integrity claim."""
    handle, size = _open_held(root, name, "manifest.json")
    with handle:
        raw = handle.read(file_limit("manifest.json") + 1)
    if len(raw) > file_limit("manifest.json"):
        raise PackageError("Unsafe package manifest")
    try:
        manifest = validate_manifest(json.loads(raw))
    except (ValueError, TypeError, KeyError) as exc:
        raise PackageError("Unreadable or malformed package manifest") from exc
    if file != "manifest.json" and file not in {row["path"] for row in manifest["files"]}:
        raise PackageError("Not a file of this package")
    handle, size = _open_held(root, name, file)
    return handle, size, FILE_TYPES.get(Path(file).suffix, "application/octet-stream")


def read_manifest(directory: Path) -> dict:
    """Cheap listing: bounded manifest envelope only, no audio reads or integrity claim."""
    from .export_safety import open_regular

    try:
        with open_regular(Path(directory) / "manifest.json") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise PackageError("Unsafe package manifest")
        return validate_manifest(json.loads(raw))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise PackageError("Unreadable or malformed package manifest") from exc


def verify(directory: Path, *, contract: str = CONTRACT, audience: str = "local") -> dict:
    """Verify a bounded, well-formed package, including all listed audio bytes."""
    from .export_safety import checked_directory, open_regular

    directory = Path(directory).absolute()
    try:
        checked_directory(directory)
        with open_regular(directory / "manifest.json") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise PackageError("Unsafe package manifest")
        for path in directory.rglob("*"):
            if path.is_symlink():
                raise PackageError("Package symlinks are not allowed")
        manifest = validate_manifest(json.loads(raw), contract=contract, audience=audience)
        listed = {row["path"] for row in manifest["files"]}
        present = {
            p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()
        } - {"manifest.json"}
        if listed != present:
            raise PackageError("Package files differ from the manifest")
        indexes = {}
        for row in manifest["files"]:
            digest = hashlib.sha256()
            size = 0
            chunks = []
            with open_regular(directory / row["path"]) as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    size += len(chunk)
                    if size > row["bytes"]:
                        raise PackageError("Package file exceeds its declared size")
                    digest.update(chunk)
                    if row["path"].endswith(".json"):
                        chunks.append(chunk)
            if size != row["bytes"] or digest.hexdigest() != row["sha256"]:
                raise PackageError(f"{row['path']} does not match the manifest")
            if row["path"].endswith(".json"):
                indexes[row["path"]] = json.loads(b"".join(chunks))
        timeline, content, audio = (
            indexes[n] for n in ("timeline.json", "content.json", "audio.json")
        )
        if (
            not isinstance(timeline, dict)
            or timeline.get("contract") != sp.CONTRACT_TIMELINE
            or timeline.get("session") != manifest["session"]
            or not isinstance(timeline.get("events"), list)
        ):
            raise PackageError("Invalid package timeline")
        if (
            not isinstance(content, dict)
            or content.get("contract") != "telar/station-content/v1"
            or content.get("audience") != audience
            or not isinstance(content.get("items"), list)
        ):
            raise PackageError("Invalid package content index")
        if len(timeline["events"]) > 200000:
            raise PackageError("Too many timeline events")
        event_ids = set()
        for event in timeline["events"]:
            if (
                not isinstance(event, dict)
                or event.get("contract") != sp.CONTRACT_EVENT
                or not isinstance(event.get("id"), str)
                or not re.fullmatch(r"ev_[0-9a-f]{24}", event["id"])
                or event["id"] in event_ids
                or event.get("family") not in sp.FAMILIES
                or not isinstance(event.get("kind"), str)
            ):
                raise PackageError("Invalid timeline event")
            for name, keys in (
                ("subject", ("owner", "kind", "id")),
                ("evidence", ("store", "locator")),
            ):
                obj = event.get(name)
                if not isinstance(obj, dict) or any(not isinstance(obj.get(k), str) for k in keys):
                    raise PackageError("Invalid timeline event envelope")
            event_ids.add(event["id"])
        refs = set()
        for item in content["items"]:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("ref"), dict)
                or item.get("state")
                not in {"shared", "withheld", "not_shared", "missing", "unavailable", "invalid"}
            ):
                raise PackageError("Invalid content answer")
            ref = item["ref"]
            if not all(isinstance(ref.get(k), str) and ref[k] for k in ("kind", "id")):
                raise PackageError("Invalid content reference")
            key = json.dumps(ref, sort_keys=True)
            if key in refs or (item["state"] != "shared" and ("text" in item or "tags" in item)):
                raise PackageError("Duplicate or undisclosed content")
            refs.add(key)
            if "text" in item and not isinstance(item["text"], str):
                raise PackageError("Invalid content text")
            if "tags" in item and (
                not isinstance(item["tags"], list)
                or any(not isinstance(t, str) for t in item["tags"])
            ):
                raise PackageError("Invalid content tags")
        if (
            not isinstance(audio, dict)
            or type(audio.get("requested")) is not bool
            or not isinstance(audio.get("items"), list)
        ):
            raise PackageError("Invalid audio index")
        files = {row["path"]: row for row in manifest["files"]}
        aliases, used = set(), set()
        for row in audio["items"]:
            if not isinstance(row, dict) or row.get("state") not in {
                "included",
                "not_included",
                "unavailable",
            }:
                raise PackageError("Invalid audio entry")
            alias = row.get("alias")
            if alias is not None:
                if (
                    not isinstance(alias, str)
                    or not re.fullmatch(r"snd_[0-9a-f]{20}", alias)
                    or alias in aliases
                ):
                    raise PackageError("Invalid or duplicate audio alias")
                aliases.add(alias)
            if row["state"] != "included":
                continue
            listed = files.get(row.get("file")) if isinstance(row.get("file"), str) else None
            if (
                alias is None
                or row.get("role") not in {"input", "output"}
                or listed is None
                or not listed["path"].startswith("audio/")
                or any(row.get(k) != listed[k] for k in ("sha256", "bytes"))
            ):
                raise PackageError("Audio entry disagrees with manifest")
            used.add(row["file"])
        if used != {name for name in files if name.startswith("audio/")}:
            raise PackageError("Unreferenced package audio")
        actual_counts = {
            "events": len(timeline["events"]),
            "content": len(content["items"]),
            "content_shared": sum(item["state"] == "shared" for item in content["items"]),
            "audio_included": sum(row["state"] == "included" for row in audio["items"]),
            "audio_bytes": sum(
                row["bytes"] for row in audio["items"] if row["state"] == "included"
            ),
        }
        if any(manifest["counts"].get(k, n) != n for k, n in actual_counts.items()):
            raise PackageError("Package counts disagree with its indexes")
        return manifest
    except PackageError:
        raise
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise PackageError("Unreadable or malformed Station package") from exc
