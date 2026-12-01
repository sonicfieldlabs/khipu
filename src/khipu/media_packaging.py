"""Packaging permitted audio into an export (`centaur/media-manifest/v1`).

Finding P0-06. ``media_included`` was computed as ``bool(granted and
include_media)`` — a statement about *permission*, presented as a statement about
*bytes*. The exporter wrote JSON only. So a case with a summary-only metadata
grant and ``--include-media`` reported ``media_included: True`` and
``reached: replayable`` with nothing copied, and a reader was told a sound could
be played again when no sound had travelled at all.

Here the flag is a consequence rather than an assertion. It becomes true only
after the bytes were located, their digest checked against the one the record
states, copied into the bundle, and entered in a manifest with path, size and
digest. Anything that fails on the way leaves an explicit, differentiated reason:
withheld, permission unknown, bytes missing, and digest mismatch are four states
and not one.

Assets are addressed by content. An akousma names its audio by
``content_hash``, not by a path, so resolution is a digest lookup over the
owner's audio root — which means a resolved file is verified by construction: if
its bytes hashed to something else it would not have been found.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .export_safety import checked_directory, open_directory, open_regular

CONTRACT = "centaur/media-manifest/v1"

#: Extensions the owner writes audio under. Anything else is not scanned.
AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aiff", ".aif"})
#: Refuse to index an unbounded tree; a workspace that large needs a real index.
MAX_INDEXED_FILES = 20_000
#: Refuse to copy a single file larger than this without an explicit override.
MAX_ASSET_BYTES = 512 * 1024 * 1024
MAX_SCAN_BYTES = 2 * 1024 * 1024 * 1024
MAX_SCAN_SECONDS = 30.0


class MediaError(RuntimeError):
    """Media could not be packaged as promised, so the promise is not made."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    size = 0
    deadline = time.monotonic() + MAX_SCAN_SECONDS
    with open_regular(path) as handle:
        while chunk := handle.read(1 << 20):
            size += len(chunk)
            if size > MAX_ASSET_BYTES or time.monotonic() >= deadline:
                raise MediaError("digest byte/time budget exceeded")
            digest.update(chunk)
    return digest.hexdigest()


def normalise_hash(value: object) -> str | None:
    """``sha256:abc…`` and ``abc…`` are the same digest written two ways."""
    if not isinstance(value, str) or not value:
        return None
    result = value.split(":", 1)[1] if value.startswith("sha256:") else value
    return result if re.fullmatch(r"[0-9a-f]{64}", result) else None


@dataclass
class MediaResolver:
    """Finds an asset's bytes under the owner's audio root, by digest.

    The index is built once, lazily, and bounded. A miss is reported as a miss:
    an asset whose bytes are not on disk is a real and common state — a
    do-not-preserve listening never had durable bytes — and must not be confused
    with one that was withheld.
    """

    roots: tuple[Path, ...]
    _index: dict[str, Path] | None = None
    scanned: int = 0

    def _build(self) -> dict[str, Path]:
        index: dict[str, Path] = {}
        scanned = 0
        scanned_bytes = 0
        deadline = time.monotonic() + MAX_SCAN_SECONDS

        def walk(root):
            nonlocal scanned
            with open_directory(root) as fd, os.scandir(fd) as entries:
                for entry in entries:
                    scanned += 1
                    if scanned > MAX_INDEXED_FILES or time.monotonic() >= deadline:
                        raise MediaError("media lookup entry/time budget exceeded")
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        yield from walk(root / entry.name)
                    elif entry.is_file(follow_symlinks=False):
                        yield root / entry.name

        for root in self.roots:
            try:
                root = checked_directory(root)
            except ValueError as exc:
                raise MediaError(
                    "audio root missing, not a directory, or contains a symlink"
                ) from exc
            for path in walk(root):
                if path.suffix.lower() not in AUDIO_SUFFIXES:
                    continue
                try:
                    with open_regular(path) as handle:
                        if os.fstat(handle.fileno()).st_size > MAX_ASSET_BYTES:
                            continue
                        digest = hashlib.sha256()
                        size = 0
                        while chunk := handle.read(1 << 20):
                            size += len(chunk)
                            scanned_bytes += len(chunk)
                            if (
                                size > MAX_ASSET_BYTES
                                or scanned_bytes > MAX_SCAN_BYTES
                                or time.monotonic() >= deadline
                            ):
                                raise MediaError("media lookup byte/time budget exceeded")
                            digest.update(chunk)
                        index.setdefault(digest.hexdigest(), path)
                except OSError as exc:
                    raise MediaError("audio lookup changed or became unreadable") from exc
        self.scanned = scanned
        return index

    def resolve(self, content_hash: object) -> Path | None:
        digest = normalise_hash(content_hash)
        if not digest:
            return None
        if self._index is None:
            self._index = self._build()
        return self._index.get(digest)


@dataclass
class PackagedMedia:
    """One asset's bytes, copied and verified, or one honest reason they were not."""

    asset_id: str
    included: bool
    reason: str
    relative_path: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None

    def as_entry(self) -> dict:
        entry = {
            "asset_id": self.asset_id,
            "media_included": self.included,
            "reason": self.reason,
        }
        if self.included:
            entry.update(
                {
                    "path": self.relative_path,
                    "size_bytes": self.size_bytes,
                    "sha256": self.sha256,
                }
            )
        return entry


def package_asset(
    *,
    asset_id: str,
    content_hash: object,
    permitted: bool,
    permission_reason: str,
    resolver: MediaResolver | None,
    media_dir: Path | None,
    dry_run: bool = False,
) -> PackagedMedia:
    """Copy one asset's bytes if everything required actually holds.

    Each failure below is distinct and stays distinct in the bundle. The order
    matters: permission is checked before the filesystem is touched, so a refused
    asset is never read from disk at all.
    """
    if not permitted:
        return PackagedMedia(asset_id, False, permission_reason)
    if resolver is None or (media_dir is None and not dry_run):
        return PackagedMedia(asset_id, False, "media packaging was not requested for this export")

    digest = normalise_hash(content_hash)
    if not digest:
        return PackagedMedia(
            asset_id,
            False,
            "the record states no content hash, so bytes could not be identified "
            "or verified; nothing is copied on a name alone",
        )

    source = resolver.resolve(digest)
    if source is None:
        return PackagedMedia(
            asset_id,
            False,
            "permission was granted, but no file under the owner's audio root "
            f"hashes to {digest[:12]}…. The bytes are not retained here. This is "
            "not a refusal and not a withholding.",
        )

    size = source.stat().st_size
    if size > MAX_ASSET_BYTES:
        return PackagedMedia(
            asset_id,
            False,
            f"the asset is {size} bytes, beyond this exporter's {MAX_ASSET_BYTES} "
            "byte limit; package it deliberately rather than by default",
        )

    # Named by digest, never by any owner-supplied string. Finding P1-19: a
    # filename built from workspace text is an injection surface and a
    # disclosure one. A digest is neither.
    name = f"{digest}{source.suffix.lower()}"
    destination = None
    if not dry_run:
        checked_directory(media_dir.parent)
        media_dir.mkdir(exist_ok=True)
        checked_directory(media_dir)
        destination = media_dir / name
        if destination.exists():
            if destination.is_symlink() or sha256_of(destination) != digest:
                raise MediaError("staged media collision or changed bytes")
            return PackagedMedia(
                asset_id,
                True,
                permission_reason,
                f"media/{name}",
                destination.stat().st_size,
                digest,
            )
    # Verify the same no-follow open file as we copy, bounded even if it grows.
    digest_copy = hashlib.sha256()
    size = 0
    deadline = time.monotonic() + MAX_SCAN_SECONDS
    with open_regular(source) as handle:
        target = None
        try:
            if destination is not None:
                fd = os.open(
                    destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
                )
                target = os.fdopen(fd, "wb")
            while chunk := handle.read(1 << 20):
                size += len(chunk)
                if size > MAX_ASSET_BYTES or time.monotonic() >= deadline:
                    raise MediaError("media copy byte/time budget exceeded")
                digest_copy.update(chunk)
                if target:
                    target.write(chunk)
        finally:
            if target:
                target.close()
    written = digest_copy.hexdigest() if dry_run else sha256_of(destination)
    if written != digest:
        if destination is not None:
            destination.unlink(missing_ok=True)
        return PackagedMedia(
            asset_id,
            False,
            f"the copied bytes hashed to {written[:12]}… but the record states "
            f"{digest[:12]}…. The copy was discarded rather than manifested.",
        )

    return PackagedMedia(
        asset_id=asset_id,
        included=True,
        reason=permission_reason,
        relative_path=f"media/{name}",
        size_bytes=size,
        sha256=written,
    )


def manifest(entries: list[PackagedMedia], *, audience: str) -> dict:
    """What actually travelled, and what did not and why."""
    included = [e for e in entries if e.included]
    return {
        "contract": CONTRACT,
        "audience": audience,
        "assets_total": len(entries),
        "assets_included": len(included),
        "bytes_included": sum(e.size_bytes or 0 for e in included),
        "entries": [e.as_entry() for e in entries],
        "note": (
            "media_included is true only for assets whose bytes were located by "
            "digest, copied, and re-verified after writing. An asset absent here "
            "was refused, unpermitted, unretained or unreadable, and its own "
            "reason says which."
        ),
    }


def reproducibility_scope(entries: list[PackagedMedia]) -> dict:
    """Replayability per asset, never as one verdict over a whole case.

    Finding P0-06 again, in its second half: ``reached: "replayable"`` was set
    when *any* asset carried a flag. "At least one replayable asset" is not "the
    trace is replayable", and a reader following a case needs to know which
    sounds they can actually hear.
    """
    playable = [e.asset_id for e in entries if e.included]
    unplayable = [e.asset_id for e in entries if not e.included]
    return {
        "playable_asset_ids": playable,
        "unplayable_asset_ids": unplayable,
        "scope": (
            "no asset in this case can be played from this bundle"
            if not playable
            else f"{len(playable)} of {len(entries)} assets can be played from this bundle"
        ),
    }
