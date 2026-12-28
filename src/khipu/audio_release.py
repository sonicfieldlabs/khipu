"""Exact operator authorization for audio to travel (`centaur/audio-release/v2`).

Finding P0-06, the part that survived the first repair.

Phase 1 stopped `media_included` from being asserted without bytes. It still let
an Akousmata grant stand as permission for those bytes — and Akousmata's grant is
not that. `publication.grant` takes a **field list**, calls
`exports.sanitize(record, include_audio=False, ...)`, and records which metadata
fields may be published. It says nothing about audio, deliberately, and the plan
says so in §3.5: its public publication grant "explicitly does not grant audio
export."

So a metadata grant read as audio permission is the same conflation one level in.
Audio needs its own authorization, and this is it: per asset, per audience, with
the person who authorised it, when, and on what basis.

Two things this deliberately does **not** do.

It does not decide rights. A release records that the operator authorised a
disclosure and what they said it rests on. Where third-party terms apply, the
basis names them and names the operator's attestation — it does not pretend a
licence was read and understood by this software.

It does not grant metadata. Akousmata still owns that, and both are required:
audio travels only where the record may be disclosed *and* its bytes were
separately released.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

CONTRACT = "centaur/audio-release/v2"
LEGACY_CONTRACT = "centaur/audio-release/v1"


def timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed
    except (AttributeError, TypeError, ValueError) as exc:
        raise AudioReleaseError("authorization timestamps must include a timezone") from exc


#: Audiences an audio release may name, matching the disclosure projections.
AUDIENCES = ("local", "editorial", "public")


class AudioReleaseError(ValueError):
    """The release is not usable, so no bytes travel under it."""


@dataclass(frozen=True)
class AudioRelease:
    """One operator authorization for one asset to reach one audience."""

    asset_id: str
    record_id: str
    audience: str
    authorized_by: str
    authorized_at: str
    basis: str
    source_terms: str | None = None
    revoked: bool = False
    content_sha256: str | None = None
    record_sha256: str | None = None
    revision: int | None = None
    expires_at: str | None = None

    def as_dict(self) -> dict:
        return {
            "contract": CONTRACT if self.revision is not None else LEGACY_CONTRACT,
            "asset_id": self.asset_id,
            "record_id": self.record_id,
            "audience": self.audience,
            "authorized_by": self.authorized_by,
            "authorized_at": self.authorized_at,
            "basis": self.basis,
            "source_terms": self.source_terms,
            "revoked": self.revoked,
            "content_sha256": self.content_sha256,
            "record_sha256": self.record_sha256,
            "revision": self.revision,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> AudioRelease:
        if not isinstance(raw, dict):
            raise AudioReleaseError("release must be an object")
        missing = [
            key
            for key in (
                "asset_id",
                "record_id",
                "audience",
                "authorized_by",
                "authorized_at",
                "basis",
            )
            if not isinstance(raw.get(key), str) or not raw[key].strip()
        ]
        if missing:
            raise AudioReleaseError(
                f"an audio release is missing {', '.join(missing)}. A disclosure "
                "without an author, a date and a stated basis is not a release."
            )
        if raw["audience"] not in AUDIENCES:
            raise AudioReleaseError(
                f"unknown audience {raw['audience']!r}; known audiences are {', '.join(AUDIENCES)}"
            )
        if type(raw.get("revoked", False)) is not bool:
            raise AudioReleaseError("revoked must be a boolean")
        timestamp(raw["authorized_at"])
        if raw.get("contract", LEGACY_CONTRACT) not in (CONTRACT, LEGACY_CONTRACT):
            raise AudioReleaseError("unknown audio release contract")
        bound = raw.get("revision") is not None
        if raw.get("contract") == CONTRACT and not bound:
            raise AudioReleaseError("v2 requires a revision and exact hashes")
        if bound:
            if type(raw["revision"]) is not int or raw["revision"] < 1:
                raise AudioReleaseError("revision must be a positive integer")
            for key in ("content_sha256", "record_sha256"):
                if not isinstance(raw.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", raw[key]):
                    raise AudioReleaseError(f"{key} must be an exact SHA-256")
            if not raw.get("expires_at") or timestamp(raw["expires_at"]) <= timestamp(
                raw["authorized_at"]
            ):
                raise AudioReleaseError("v2 requires expiry later than authorization")
        return cls(
            asset_id=str(raw["asset_id"]),
            record_id=str(raw["record_id"]),
            audience=str(raw["audience"]),
            authorized_by=str(raw["authorized_by"]),
            authorized_at=str(raw["authorized_at"]),
            basis=str(raw["basis"]),
            source_terms=raw.get("source_terms"),
            revoked=raw.get("revoked", False),
            content_sha256=raw.get("content_sha256"),
            record_sha256=raw.get("record_sha256"),
            revision=raw.get("revision"),
            expires_at=raw.get("expires_at"),
        )


class AudioReleases:
    """The releases recorded for one workspace."""

    FILENAME = "audio-releases.json"

    def __init__(self, releases: list[AudioRelease]):
        self.releases = [AudioRelease.from_dict(r.as_dict()) for r in releases]
        self._raw_entries = [r.as_dict() for r in releases]
        seen = set()
        for release in self.releases:
            key = (release.asset_id, release.record_id, release.audience, release.revision)
            if release.revision is not None and key in seen:
                raise AudioReleaseError("ambiguous duplicate authorization revision")
            seen.add(key)

    @classmethod
    def load(cls, station_root: Path | None) -> AudioReleases:
        """Read the workspace's releases. Absent means none, which is the default.

        A malformed file is an error, never an empty list: silently reading zero
        releases from a corrupt file would fail *open* for anyone expecting audio
        to be withheld, and closed for anyone expecting it to travel. Neither is
        a state to guess at.
        """
        if station_root is None:
            return cls([])
        path = Path(station_root) / cls.FILENAME
        from .export_safety import open_regular

        try:
            with open_regular(path) as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return cls([])
        except (OSError, ValueError) as exc:
            raise AudioReleaseError(
                f"{path} could not be read as audio releases: {exc}. Refusing to "
                "treat an unreadable release file as 'no releases'."
            ) from exc
        entries = raw.get("releases") if isinstance(raw, dict) else raw
        if isinstance(raw, dict) and raw.get("contract", LEGACY_CONTRACT) not in (
            CONTRACT,
            LEGACY_CONTRACT,
        ):
            raise AudioReleaseError("unknown audio release registry contract")
        if not isinstance(entries, list):
            raise AudioReleaseError(f"{path} does not contain a list of releases")
        result = cls([AudioRelease.from_dict(entry) for entry in entries])
        result._raw_entries = entries  # preserve historical decision objects verbatim
        return result

    def find(
        self, asset_id: str, audience: str, record_id: str | None = None
    ) -> AudioRelease | None:
        matches = [
            r
            for r in self.releases
            if r.asset_id == asset_id
            and r.audience == audience
            and (record_id is None or r.record_id == record_id)
        ]
        if len({r.record_id for r in matches}) > 1:
            raise AudioReleaseError("record identity required for ambiguous asset")
        return max(matches, key=lambda r: r.revision or 0) if matches else None

    def permits(
        self,
        asset_id: str,
        audience: str,
        *,
        record_id: str | None = None,
        content_sha256: str | None = None,
        record_sha256: str | None = None,
    ) -> tuple[bool, str]:
        """May this asset's bytes reach this audience? With the reason either way."""
        release = self.find(asset_id, audience, record_id)
        if release is None:
            return False, (
                f"no audio release records permission for {asset_id} to reach the "
                f"{audience} audience. An Akousmata grant covers metadata fields "
                "and explicitly not audio, so it cannot stand in for one."
            )
        if release.revoked:
            return False, (
                f"the audio release for {asset_id} ({audience}) was revoked on "
                f"{release.authorized_at}. Withdrawal prevents new hosting and "
                "export; it cannot retract copies already downloaded."
            )
        if (
            release.revision is None
            or not record_id
            or not content_sha256
            or not record_sha256
            or release.record_id != record_id
            or release.content_sha256 != content_sha256
            or release.record_sha256 != record_sha256
        ):
            return (
                False,
                "audio release lacks matching record, bytes and revision; explicit reauthorization required",
            )
        if (
            not timestamp(release.authorized_at)
            <= datetime.now(UTC)
            < timestamp(release.expires_at)
        ):
            return False, "audio release is expired or not yet current"
        return True, (
            f"audio release authorised by {release.authorized_by} on "
            f"{release.authorized_at}: {release.basis}"
        )

    def as_dict(self) -> dict:
        return {
            "contract": CONTRACT,
            "releases": self._raw_entries,
            "note": (
                "An audio release is an operator authorization, not a rights "
                "determination. Where third-party terms apply, the basis names "
                "them and names the operator's attestation."
            ),
        }

    def write(self, station_root: Path) -> Path:
        path = Path(station_root) / self.FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".audio-release-", dir=path.parent)
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(json.dumps(self.as_dict(), indent=2, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return path


@contextmanager
def release_lock(station_root: Path):
    """Serialize supported authorization writers; fail on contention, not forever."""
    station_root.mkdir(parents=True, exist_ok=True)
    with (station_root / ".audio-releases.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AudioReleaseError("audio authorization is busy; retry") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def record_release(
    station_root: Path,
    *,
    asset_id: str,
    record_id: str,
    audience: str,
    authorized_by: str,
    basis: str,
    source_terms: str | None = None,
    content_sha256: str | None = None,
    record_sha256: str | None = None,
    expires_at: str | None = None,
    revoked: bool = False,
) -> AudioRelease:
    """Append an exact scoped decision; revocation supersedes only this record/asset/audience."""
    if audience not in AUDIENCES:
        raise AudioReleaseError(f"unknown audience {audience!r}")
    if not authorized_by.strip() or not basis.strip():
        raise AudioReleaseError(
            "an audio release needs the person who authorised it and the basis "
            "they authorised it on; neither may be blank"
        )

    with release_lock(station_root):
        existing = AudioReleases.load(station_root)
        prior = existing.find(asset_id, audience, record_id)
        if revoked and prior is None:
            raise AudioReleaseError("no matching record authorization to revoke")
        release = AudioRelease(
            asset_id=asset_id,
            record_id=record_id,
            audience=audience,
            authorized_by=authorized_by,
            authorized_at=datetime.now(UTC).isoformat(),
            basis=basis,
            source_terms=source_terms,
            content_sha256=content_sha256,
            record_sha256=record_sha256,
            revision=(prior.revision or 0) + 1 if prior else 1,
            expires_at=expires_at,
            revoked=revoked,
        )
        updated = AudioReleases(existing.releases + [release])
        updated._raw_entries = existing._raw_entries + [release.as_dict()]
        updated.write(station_root)
    return release
