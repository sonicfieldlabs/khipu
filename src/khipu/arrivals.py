"""Arrivals: audio delivered to this Khipu, kept at the operator level until it is listened to.

An arrival is bytes with a digest, what Khipu measured of them, and a sheet of what the sending
device declared (`khipu/arrival/v1`, docs/contracts/arrivals). It belongs to no workspace until a
listening names it. Nothing here starts a listening, and no value this module returns carries a
path on disk.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.requests import ClientDisconnect

from . import sqlite_util
from .accounts import note_of as note_of

CONTRACT = "khipu/arrival/v1"
MAX_BYTES = 96 * 1024 * 1024
STORE_BYTES = 2 * 1024 * 1024 * 1024
IDLE_SECONDS = 30.0
RETAIN_SECONDS = 14 * 24 * 3600.0
#: How long the bytes of an arrival are kept: until the owner removes them (the default since
#: 30 November 2026, the pool "remote"), or so many days after its last listening, as before.
RETENTION_CONTRACT = "khipu/arrival-retention/v1"
RETENTION_DEFAULT = {
    "contract": RETENTION_CONTRACT,
    "revision": 0,
    "mode": "until_removed",
    "days": 14,
}
DISMISS_GRACE_SECONDS = 600.0
# How long a queued order may hold an arrival. An order waits a day at most
# (`listening_queue.EXPIRES_SECONDS`), so no hold outlives the order that made it.
HOLD_SECONDS = 24 * 3600.0
# While Oída is asked to keep a note as a human account, the note is not rewritten: the account
# would carry other words than the receipt. Longer than the request may take.
LINKING_SECONDS = 60.0
DECLARED_BYTES = 4096
LISTENINGS_KEPT = 32
DECLARED_BASIS = "declared by the sending device; not measured by Khipu"

KEY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
IDENTIFIER = re.compile(r"^arr_[a-f0-9]{24}$")
SHA256 = re.compile(r"^[a-f0-9]{64}$")
# ffprobe's first format name decides the suffix of the frozen copy an owner decodes.
SUFFIXES = {
    "wav": ".wav", "flac": ".flac", "mp3": ".mp3", "ogg": ".ogg", "aiff": ".aiff",
    "mov": ".m4a", "matroska": ".webm", "caf": ".caf", "aac": ".aac", "w64": ".w64",
}  # fmt: skip
# Only plain audio containers are kept. A playlist or concat list that ffprobe follows to other
# files on this machine is refused, so no later decode reads beyond the bytes delivered.
CONTAINERS = frozenset(SUFFIXES)
# What Oída's file reader (libsndfile) opens as it is. Anything else (MP4/M4A as Safari and Voice
# Memos write it, WebM, raw ADTS AAC, CAF holding a compressed codec) is decoded by Khipu first.
READABLE_BY_OWNER = frozenset({"wav", "w64", "flac", "mp3", "ogg", "aiff"})
# Raw streams with no header that says how long they are: ffprobe estimates their duration from
# the bit rate, which may be off by seconds over a long take. Their packets are counted instead.
ESTIMATED = frozenset({"aac", "mp3"})


class ArrivalError(Exception):
    """A refusal with the HTTP status it answers with. The detail never names a path."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class OriginalFormat(_Strict):
    container: str | None = Field(default=None, min_length=1, max_length=32)
    codec: str | None = Field(default=None, min_length=1, max_length=32)
    sample_rate: int | None = Field(default=None, gt=0, le=768000)
    channels: int | None = Field(default=None, gt=0, le=64)
    bit_depth: int | None = Field(default=None, gt=0, le=64)


class MicrophoneTreatment(_Strict):
    echo_cancellation: bool | None = None
    noise_suppression: bool | None = None
    auto_gain_control: bool | None = None
    sample_rate: int | None = Field(default=None, gt=0, le=768000)
    channel_count: int | None = Field(default=None, gt=0, le=64)


class Microphone(_Strict):
    requested: MicrophoneTreatment | None = None
    granted: MicrophoneTreatment | None = None


class Location(_Strict):
    """The akousma `location` block, attached by the sender to this one delivery."""

    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=1e7)
    altitude_m: float | None = Field(default=None, ge=-1e5, le=1e6)
    label: str | None = Field(default=None, min_length=1, max_length=120)
    source: Literal["gps", "network", "manual"] | None = None
    captured_at: str | None = Field(default=None, max_length=40)

    @field_validator("captured_at")
    @classmethod
    def moment(cls, value):
        return _moment(value)


class Declared(_Strict):
    """What the sending device says of the sound. Kept as sent; never treated as measured."""

    name: str | None = Field(default=None, max_length=240)
    device_label: str | None = Field(default=None, min_length=1, max_length=80)
    captured_at: str | None = Field(default=None, max_length=40)
    # A chosen file says when it was last modified, which is not when its sound was captured.
    file_modified_at: str | None = Field(default=None, max_length=40)
    original_format: OriginalFormat | None = None
    microphone: Microphone | None = None
    note: str | None = Field(default=None, min_length=1, max_length=1000)
    location: Location | None = None

    @field_validator("captured_at", "file_modified_at")
    @classmethod
    def moment(cls, value):
        return _moment(value)

    @field_validator("name")
    @classmethod
    def plain_name(cls, value):
        return _plain_name(value)

    @field_validator("device_label", "note")
    @classmethod
    def printable(cls, value):
        return _printable(value)


class NoteBody(_Strict):
    """The listener's note on an arrival, written or corrected after delivery. `null` withdraws
    it: no account is made of a note that is not there."""

    note: str | None = Field(min_length=1, max_length=1000)

    @field_validator("note")
    @classmethod
    def printable(cls, value):
        return _printable(value)


def _printable(value):
    if value is not None and any(ord(c) < 32 and c not in "\n\t" for c in value):
        raise ValueError("Control characters are not accepted")
    return value


def _moment(value):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Use an ISO 8601 date and time") from exc
    if parsed.tzinfo is None:
        raise ValueError("Say the time zone of this date and time")
    return value


def _plain_name(value):
    """A display name only: the last path component, without control characters."""
    if value is None:
        return None
    name = re.split(r"[\\/]", value)[-1]
    name = "".join(c for c in name if ord(c) >= 32 and c != "\x7f").strip().lstrip(".")
    return name[:120] or None


def parse_declared(header: str | None) -> Declared:
    """The `X-Khipu-Arrival` header: base64url of a UTF-8 JSON object."""
    if not header:
        return Declared()
    try:
        raw = base64.urlsafe_b64decode(header + "=" * (-len(header) % 4))
    except (binascii.Error, ValueError) as exc:
        raise ArrivalError(422, "The declared sheet is not base64url") from exc
    if len(raw) > DECLARED_BYTES:
        raise ArrivalError(413, "The declared sheet exceeds 4096 bytes")
    try:
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError()
        return Declared.model_validate(value)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "sheet"
        raise ArrivalError(422, f"Declared sheet: {where}: {first['msg']}"[:300]) from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise ArrivalError(422, "The declared sheet is not a JSON object") from exc


def readable_by_owner(measured: dict) -> bool:
    """Whether Oída's file reader opens this arrival as it is."""
    container = measured.get("container") or ""
    if container == "caf":
        return str(measured.get("codec") or "").startswith("pcm")
    return container in READABLE_BY_OWNER


def decode_window(source: Path, target: Path, *, start: float, seconds: float) -> None:
    """One window of the first audio stream, decoded to WAV at its own rate and channels."""
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file,pipe",
                "-ss",
                f"{start:.3f}",
                "-t",
                f"{seconds:.3f}",
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-vn",
                "-c:a",
                "pcm_f32le",
                "-f",
                "wav",
                str(target),
            ],  # fmt: skip
            capture_output=True,
            timeout=120,
            check=True,
        )
    except FileNotFoundError as exc:
        raise ArrivalError(503, "ffmpeg is not available to decode this arrival") from exc
    except subprocess.SubprocessError as exc:
        raise ArrivalError(409, "Khipu could not decode this window of the arrival") from exc
    if not target.is_file() or target.stat().st_size <= 44:
        raise ArrivalError(409, "The decoded window of this arrival is empty")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ffprobe(path: Path, entries: str, form: str, timeout: float) -> bytes:
    return subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-select_streams",
            "a:0",
            "-show_entries",
            entries,
            "-of",
            form,
            str(path),
        ],
        capture_output=True,
        timeout=timeout,
        check=True,
    ).stdout


def _span_of_packets(path: Path) -> float:
    """From the first audio packet to the end of the last one. A stream written while it was
    recorded (WebM from a browser's recorder) declares no duration; its packets still say it.
    Time before zero is the codec's own lead-in, which no decoder plays."""
    first, end = None, 0.0
    for line in _ffprobe(path, "packet=pts_time,duration_time", "csv=p=0", 60).splitlines():
        fields = line.split(b",")
        try:
            start = float(fields[0])
        except (ValueError, IndexError):
            continue  # A packet without a time says nothing of the span.
        try:
            length = float(fields[1])
        except (ValueError, IndexError):
            length = 0.0
        first = start if first is None else min(first, start)
        end = max(end, start + max(length, 0.0))
    if first is None:
        raise ValueError("No audio packet carries a time")
    return end - max(first, 0.0)


def measure(path: Path) -> dict:
    """What ffprobe reads of the first audio stream. Refuses what it cannot read as audio.

    `duration_basis` says where the duration came from: the container's own declaration, or the
    span of the audio packets when the container declares none."""
    try:
        value = json.loads(
            _ffprobe(
                path,
                "stream=codec_name,sample_rate,channels:format=duration,format_name",
                "json",
                15,
            )
        )
        stream = value["streams"][0]
        sample_rate = int(stream["sample_rate"])
        channels = int(stream["channels"])
        container = str(value["format"].get("format_name") or "").split(",")[0][:32]
        codec = str(stream.get("codec_name") or "")[:32]
        if container not in CONTAINERS:
            raise ArrivalError(415, "This is not audio Khipu can read")
        try:
            if container in ESTIMATED:
                raise ValueError("The declared duration of a raw stream is an estimate")
            duration, basis = float(value["format"]["duration"]), "container"
        except (KeyError, TypeError, ValueError):
            duration, basis = _span_of_packets(path), "packets"
    except FileNotFoundError as exc:
        raise ArrivalError(503, "ffprobe is not available to measure arrivals") from exc
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise ArrivalError(415, "This is not audio Khipu can read") from exc
    if not 0 < duration <= 86400 or not 0 < sample_rate <= 768000 or not 0 < channels <= 64:
        raise ArrivalError(415, "Unsupported sound duration, sample rate or channel count")
    return dict(
        duration_seconds=round(duration, 3),
        duration_basis=basis,
        sample_rate=sample_rate,
        channels=channels,
        container=container or None,
        codec=codec or None,
    )


class Reception:
    """One delivery being written. `commit` makes it an arrival; `abort` leaves nothing."""

    def __init__(self, store: ArrivalStore, key: str, declared: Declared, expected, ingress, by):
        self.store, self.key, self.declared = store, key, declared
        self.expected, self.ingress, self.by = expected, ingress, by
        self.room = store.limit - store.used()
        self.digest, self.size, self.reserved, self.closed = hashlib.sha256(), 0, 0, False
        self.path = store.incoming / (uuid4().hex + ".part")
        self.file = os.fdopen(
            os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb", buffering=0
        )

    def write(self, chunk: bytes) -> None:
        delta = len(chunk)
        if self.size + delta > MAX_BYTES:
            raise ArrivalError(413, "An arrival holds 96 MiB at most")
        if self.size + delta > self.room:
            raise ArrivalError(507, "The arrival store is full; dismiss arrivals to make room")
        self.store.reserve_bytes(delta)
        self.reserved += delta
        self.size += delta
        self.digest.update(chunk)
        self.file.write(chunk)

    def _release_reserved(self) -> None:
        if self.reserved:
            self.store.release_bytes(self.reserved)
            self.reserved = 0

    def abort(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.file.close()
        self.path.unlink(missing_ok=True)
        self._release_reserved()
        self.store.release(self.key)

    def commit(self) -> tuple[dict, bool]:
        """Measure and index. Returns the receipt and whether a new arrival was made."""
        try:
            if not self.size:
                raise ArrivalError(400, "The delivery carried no audio")
            os.fsync(self.file.fileno())
            self.file.close()
            sha = self.digest.hexdigest()
            if self.expected and self.expected != sha:
                raise ArrivalError(422, "The bytes received do not match the digest sent with them")
            measured = measure(self.path)
            return self.store.admit(self, sha, measured)
        finally:
            self.closed = True
            if not self.file.closed:
                self.file.close()
            self.path.unlink(missing_ok=True)
            self._release_reserved()
            self.store.release(self.key)


class ArrivalStore:
    def __init__(self, root: Path, *, limit: int = STORE_BYTES, clock=time.time):
        self.root = Path(root)
        self.blobs, self.incoming = self.root / "store", self.root / "incoming"
        for directory in (self.root, self.blobs, self.incoming):
            directory.mkdir(parents=True, exist_ok=True)
            os.chmod(directory, 0o700)
        self.limit, self.clock = limit, clock
        self.lock = threading.RLock()
        self.receiving: set[str] = set()
        self.in_flight_bytes = 0
        self.swept = 0.0
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS arrivals "
                "(id TEXT PRIMARY KEY, sha256 TEXT, received REAL, payload TEXT)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS arrivals_sha ON arrivals (sha256)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS deliveries "
                "(key TEXT PRIMARY KEY, arrival_id TEXT, sha256 TEXT, created REAL)"
            )
            # What a count or the store's use needs, beside the receipt, so neither decodes
            # every receipt: the state without its holds, when the last hold ends, and the bytes.
            known = {row[1] for row in db.execute("PRAGMA table_info(arrivals)")}
            added = [c for c in _COLUMNS if c.split()[0] not in known]
            for column in added:
                db.execute(f"ALTER TABLE arrivals ADD COLUMN {column}")
            if added:
                for (raw,) in db.execute("SELECT payload FROM arrivals").fetchall():
                    self._index(db, json.loads(raw))
        os.chmod(self.root / "index.sqlite3", 0o600)
        self.recover()

    @contextmanager
    def db(self, *, write: bool = True):
        """One transaction. A read does not reserve the index for writing, so reads do not
        queue behind one another or behind a delivery being indexed. The journal is WAL
        (sqlite_util): a read sees the last commit and never waits for a writer, and a writer
        waits only for another writer, within the busy timeout. The WAL files take the index's
        own permissions."""
        db = sqlite_util.connect(self.root / "index.sqlite3", timeout=15, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    def reading(self):
        return self.db(write=False)

    # -- retention -----------------------------------------------------------------------

    def retention(self) -> dict:
        """The store's retention: `until_removed`, or `after_last_listening` with its days."""
        try:
            stored = json.loads((self.root / "retention.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
        value = dict(RETENTION_DEFAULT)
        if isinstance(stored, dict) and stored.get("contract") == RETENTION_CONTRACT:
            if stored.get("mode") in {"until_removed", "after_last_listening"}:
                value["mode"] = stored["mode"]
            if type(stored.get("days")) is int and 1 <= stored["days"] <= 365:
                value["days"] = stored["days"]
            if type(stored.get("revision")) is int:
                value["revision"] = stored["revision"]
        return value

    def set_retention(self, changes: dict, expected_revision) -> dict:
        if not isinstance(changes, dict) or set(changes) - {"mode", "days"}:
            raise ArrivalError(422, "Retention takes mode and days")
        with self.lock:
            current = self.retention()
            if type(expected_revision) is not int or expected_revision != current["revision"]:
                raise ArrivalError(409, "Retention changed since it was read; reload it")
            mode = changes.get("mode", current["mode"])
            days = changes.get("days", current["days"])
            if mode not in {"until_removed", "after_last_listening"}:
                raise ArrivalError(422, "mode: until_removed or after_last_listening")
            if type(days) is not int or not 1 <= days <= 365:
                raise ArrivalError(422, "days: a whole number from 1 to 365")
            value = dict(current, mode=mode, days=days, revision=current["revision"] + 1)
            temporary = self.root / "retention.json.tmp"
            temporary.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
            os.chmod(temporary, 0o600)
            temporary.replace(self.root / "retention.json")
        self.sweep(force=True)
        return value

    def _shown(self, value: dict, retention: dict) -> dict:
        """A receipt as it leaves the store, with its retention as the setting says."""
        out = public(value)
        if retention["mode"] == "until_removed":
            out.pop("retain_until", None)
            out["kept"] = "until_removed"
        else:
            last = value["retain_until_epoch"] - RETAIN_SECONDS
            out["retain_until"] = _iso(last + retention["days"] * 86400.0)
        return out

    # -- storage -------------------------------------------------------------------------

    def blob(self, sha: str) -> Path:
        return self.blobs / sha[:2] / sha

    def _current(self, value: dict) -> dict:
        """A receipt as it stands now: a hold past its date no longer counts, whoever failed
        to release it."""
        now = self.clock()
        for name in ("queued", "programs"):
            live = holds(value, now, name)
            if live:
                value[name] = live
            else:
                value.pop(name, None)
        value["state"] = state_of(value, now)
        return value

    def _rows(self, db, where="", args=()):
        return [
            self._current(json.loads(row[0]))
            for row in db.execute(
                f"SELECT payload FROM arrivals {where} ORDER BY received DESC, id DESC", args
            )
        ]

    def _row(self, db, identifier: str) -> dict:
        if not IDENTIFIER.fullmatch(identifier or ""):
            raise ArrivalError(404, "Arrival not found")
        row = db.execute("SELECT payload FROM arrivals WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise ArrivalError(404, "Arrival not found")
        return self._current(json.loads(row[0]))

    def _index(self, db, value: dict) -> None:
        """Write the receipt with the columns the counts read."""
        until = max((h["until_epoch"] for h in holds(value, 0.0)), default=0.0)
        busy = max((h["until_epoch"] for h in holds(value, 0.0, "programs")), default=0.0)
        db.execute(
            "INSERT OR REPLACE INTO arrivals "
            "(id, sha256, received, payload, base, hold_until, present, size, busy_until) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                value["id"],
                value["sha256"],
                value["received"],
                json.dumps(value),
                state_of(dict(value, queued=[], programs=[]), 0.0),
                until,
                int(value["bytes"] == "present"),
                int(value["size_bytes"]),
                busy,
            ),  # fmt: skip
        )

    def _save(self, db, value: dict) -> dict:
        self._current(value)
        value["updated_at"] = _iso(self.clock())
        self._index(db, value)
        return value

    def _held(self, db) -> tuple[int, int]:
        """Bytes on disk and how many sounds hold them, each stored sound counted once."""
        return db.execute(
            "SELECT coalesce(sum(size), 0), count(*) FROM "
            "(SELECT max(size) AS size FROM arrivals WHERE present=1 GROUP BY sha256)"
        ).fetchone()

    def used(self) -> int:
        """Bytes on disk, counted once per stored sound."""
        with self.reading() as db:
            return self._held(db)[0]

    def counts(self) -> dict:
        """How many arrivals are in each state now, without reading a receipt."""
        self.sweep()
        with self.reading() as db:
            return dict(
                db.execute(
                    f"SELECT {_state_sql(self.clock())} AS s, count(*) FROM arrivals GROUP BY s"
                )
            )

    def _drop_bytes(self, db, value: dict, reason: str) -> None:
        """Mark this arrival's bytes removed; delete the file when no other arrival holds it."""
        value.update(bytes="removed", bytes_removed_at=_iso(self.clock()), removal_reason=reason)
        self._save(db, value)
        shared = any(
            row["bytes"] == "present" and row["id"] != value["id"]
            for row in self._rows(db, "WHERE sha256=?", (value["sha256"],))
        )
        if not shared:
            self.blob(value["sha256"]).unlink(missing_ok=True)

    def recover(self) -> None:
        """After a restart: nothing of a half-received delivery remains, and a listening that
        was in progress is recorded as interrupted rather than left open."""
        for leftover in self.incoming.glob("*.part"):
            leftover.unlink(missing_ok=True)
        with self.db() as db:
            for (raw,) in db.execute("SELECT payload FROM arrivals").fetchall():
                value = json.loads(raw)
                # A hold written before holds said their workspace and their date is given one
                # day from here, so it ends like every other.
                old = [h for h in value.get("queued") or [] if isinstance(h, str)]
                if old:
                    until = self.clock() + HOLD_SECONDS
                    value["queued"] = [h for h in value["queued"] if isinstance(h, dict)] + [
                        _hold(item, None, until) for item in old
                    ]
                    self._save(db, value)
                open_ones = [e for e in value["listenings"] if e["status"] == "listening"]
                for entry in open_ones:
                    entry.update(
                        status="interrupted",
                        ended_at=_iso(self.clock()),
                        error="Khipu restarted during this listening; its run says what was retained",
                    )
                if open_ones:
                    self._save(db, value)

    def sweep(self, *, force: bool = False) -> None:
        """Remove the bytes of dismissed arrivals past their grace and of arrivals past retention."""
        now = self.clock()
        if not force and now - self.swept < 60:
            return
        self.swept = now
        retention = self.retention()
        with self.db() as db:
            for value in self._rows(db, "WHERE present=1"):
                if value["state"] in {"listening", "queued"}:
                    continue
                # `retain_until_epoch` is 14 days after the last listening (or the delivery);
                # the setting moves that date, or keeps the bytes until they are removed.
                kept_until = (
                    value["retain_until_epoch"] - RETAIN_SECONDS + retention["days"] * 86400.0
                )
                if value.get("dismissed") and now >= value["purge_after"]:
                    self._drop_bytes(db, value, "dismissed")
                elif (
                    not value.get("dismissed")
                    and retention["mode"] == "after_last_listening"
                    and now >= kept_until
                ):
                    self._drop_bytes(db, value, "retention")

    # -- delivery ------------------------------------------------------------------------

    def by_key(self, key: str) -> dict | None:
        if not KEY.fullmatch(key or ""):
            raise ArrivalError(422, "Idempotency-Key must be 16 to 128 URL-safe characters")
        with self.reading() as db:
            row = db.execute("SELECT arrival_id FROM deliveries WHERE key=?", (key,)).fetchone()
            return public(self._row(db, row[0])) if row else None

    def delivery_sha(self, key: str) -> str | None:
        with self.reading() as db:
            row = db.execute("SELECT sha256 FROM deliveries WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def begin(self, key, declared: Declared, *, expected=None, ingress="loopback", by="operator"):
        if not KEY.fullmatch(key or ""):
            raise ArrivalError(422, "Idempotency-Key must be 16 to 128 URL-safe characters")
        if expected is not None and not SHA256.fullmatch(expected):
            raise ArrivalError(422, "X-Khipu-Arrival-Sha256 must be a lowercase SHA-256")
        self.sweep()
        with self.lock:
            if key in self.receiving:
                raise ArrivalError(409, "This delivery is still being received")
            self.receiving.add(key)
        try:
            return Reception(self, key, declared, expected, ingress, by)
        except BaseException:
            self.release(key)
            raise

    def reserve_bytes(self, delta: int) -> None:
        """Cap concurrent staging bytes in incoming/ without blocking legitimate concurrent
        deduped deliveries whose final quota is decided atomically in admit()."""
        staging_ceiling = max(self.limit * 2, MAX_BYTES * 2)
        with self.lock:
            if self.in_flight_bytes + delta > staging_ceiling:
                raise ArrivalError(507, "Too many concurrent arrivals in flight; try again")
            self.in_flight_bytes += delta

    def release_bytes(self, delta: int) -> None:
        with self.lock:
            self.in_flight_bytes = max(0, self.in_flight_bytes - delta)

    def release(self, key: str) -> None:
        with self.lock:
            self.receiving.discard(key)

    def admit(self, reception: Reception, sha: str, measured: dict) -> tuple[dict, bool]:
        now = self.clock()
        with self.db() as db:
            known = db.execute(
                "SELECT arrival_id, sha256 FROM deliveries WHERE key=?", (reception.key,)
            ).fetchone()
            if known:
                if known[1] != sha:
                    raise ArrivalError(409, "This Idempotency-Key already delivered other audio")
                return public(self._row(db, known[0])), False
            # The same bytes under another key: the arrival that already holds them answers.
            holder = next(
                (
                    row
                    for row in self._rows(db, "WHERE sha256=?", (sha,))
                    if row["bytes"] == "present" and not row.get("dismissed")
                ),
                None,
            )
            if holder is not None:
                db.execute(
                    "INSERT INTO deliveries VALUES (?,?,?,?)",
                    (reception.key, holder["id"], sha, now),
                )
                return public(holder), False
            # Two deliveries may have been written at once: the limit is decided here.
            stored = db.execute(
                "SELECT 1 FROM arrivals WHERE sha256=? AND present=1 LIMIT 1", (sha,)
            ).fetchone()
            if not stored and self._held(db)[0] + reception.size > self.limit:
                raise ArrivalError(507, "The arrival store is full; dismiss arrivals to make room")
            target = self.blob(sha)
            target.parent.mkdir(exist_ok=True)
            os.chmod(target.parent, 0o700)
            # A dismissed arrival may still hold these bytes during its grace.
            placed = not target.exists()
            if placed:
                os.replace(reception.path, target)
            sheet = reception.declared.model_dump(exclude_none=True)
            name = sheet.pop("name", None)
            value = dict(
                contract=CONTRACT,
                id="arr_" + uuid4().hex[:24],
                name=name or "Arrival " + _iso(now),
                sha256=sha,
                size_bytes=reception.size,
                received=now,
                received_at=_iso(now),
                ingress=reception.ingress,
                delivered_by=reception.by,
                measured=measured,
                declared=dict(basis=DECLARED_BASIS, **sheet),
                bytes="present",
                retain_until_epoch=now + RETAIN_SECONDS,
                retain_until=_iso(now + RETAIN_SECONDS),
                listenings=[],
            )
            try:
                self._save(db, value)
                db.execute(
                    "INSERT INTO deliveries VALUES (?,?,?,?)",
                    (reception.key, value["id"], sha, now),
                )
            except BaseException:
                # No row will name these bytes: do not leave them uncounted on disk.
                if placed:
                    target.unlink(missing_ok=True)
                raise
            return public(value), True

    # -- reading and deciding ------------------------------------------------------------

    def get(self, identifier: str) -> dict:
        retention = self.retention()
        with self.reading() as db:
            return self._shown(self._row(db, identifier), retention)

    def list(self, *, limit: int = 100, offset: int = 0, states: set[str] | None = None) -> dict:
        self.sweep()
        retention = self.retention()
        offset = max(0, int(offset))
        where, args = "", [limit + 1, offset]
        if states is not None and not states:
            states = {""}  # No state was named: nothing matches.
        if states is not None:
            where = f"WHERE {_state_sql(self.clock())} IN ({','.join('?' * len(states))})"
            args = [*sorted(states), limit + 1, offset]
        with self.reading() as db:
            rows = [
                self._current(json.loads(row[0]))
                for row in db.execute(
                    f"SELECT payload FROM arrivals {where} ORDER BY received DESC, id DESC LIMIT ? OFFSET ?",
                    args,
                )
            ]
            used, held = self._held(db)
        return dict(
            contract="khipu/arrivals/v1",
            arrivals=[self._shown(r, retention) for r in rows[:limit]],
            has_more=len(rows) > limit,
            store=dict(bytes_used=used, bytes_limit=self.limit, held=held, retention=retention),
        )

    def dismiss(self, identifier: str) -> dict:
        with self.db() as db:
            value = self._row(db, identifier)
            if value["state"] == "queued":
                hold = max(value["queued"], key=lambda h: h["until_epoch"])
                named = hold.get("workspace_name") or hold["workspace_id"]
                where = f" in workspace {named}" if named else ""
                raise ArrivalError(
                    409,
                    f"This arrival is queued{where}; cancel that order there, "
                    f"or it stops waiting at {hold['until']}",
                )
            if value["state"] == "listening":
                raise ArrivalError(409, "This arrival is being listened to; stop that first")
            if not value.get("dismissed"):
                now = self.clock()
                value.update(
                    dismissed=True,
                    dismissed_at=_iso(now),
                    purge_after=now + DISMISS_GRACE_SECONDS,
                    restorable_until=_iso(now + DISMISS_GRACE_SECONDS),
                )
                self._save(db, value)
            return public(value)

    def restore(self, identifier: str) -> dict:
        with self.db() as db:
            value = self._row(db, identifier)
            if not value.get("dismissed"):
                return public(value)
            if value["bytes"] != "present":
                raise ArrivalError(409, "The bytes of this arrival were already removed")
            for name in ("dismissed", "dismissed_at", "purge_after", "restorable_until"):
                value.pop(name, None)
            return public(self._save(db, value))

    def audio(self, identifier: str) -> tuple[Path, dict]:
        """The stored bytes, for the playback route alone."""
        with self.reading() as db:
            value = self._row(db, identifier)
        if value["bytes"] != "present":
            raise ArrivalError(410, "The bytes of this arrival were removed")
        if not self.blob(value["sha256"]).is_file():
            raise ArrivalError(409, "The bytes of this arrival are missing")
        return self.blob(value["sha256"]), public(value)

    def listenable(self, reference: str) -> dict:
        """The receipt of an arrival a listening may name now, or the refusal that says why."""
        with self.reading() as db:
            value = self._row(db, reference.removeprefix("arrival:"))
        if value.get("dismissed"):
            raise ArrivalError(409, "This arrival was dismissed")
        if value["bytes"] != "present":
            raise ArrivalError(409, "The bytes of this arrival were removed; send it again")
        return public(value)

    @contextmanager
    def frozen(self, reference: str, *, start: float = 0.0, seconds: float | None = None):
        """A temporary copy of the bytes, checked against the digest taken on arrival.

        Yields `(path, row, excerpt)`. For a container Oída reads, `path` is the copy and
        `excerpt` is None. For one it does not, `path` is the requested window decoded to WAV
        (32-bit float, the decoder's own samples) from the checked copy, and `excerpt` says so:
        where the window lies in the arrival, the decoder, and the excerpt's own digest. The
        listening is then given the excerpt from its start."""
        row = self.listenable(reference)
        source = self.blob(row["sha256"])
        suffix = SUFFIXES.get(row["measured"].get("container") or "", "")
        with tempfile.TemporaryDirectory(prefix="khipu-arrival-") as temp:
            target = Path(temp) / ("arrival-" + row["id"][4:16] + suffix)
            digest, size = hashlib.sha256(), 0
            try:
                fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
            except OSError as exc:
                raise ArrivalError(409, "The bytes of this arrival are missing") from exc
            with os.fdopen(fd, "rb") as stream, target.open("wb") as copy:
                while block := stream.read(1024 * 1024):
                    size += len(block)
                    if size > MAX_BYTES:
                        raise ArrivalError(409, "The stored arrival exceeds its bound")
                    digest.update(block)
                    copy.write(block)
            if digest.hexdigest() != row["sha256"]:
                raise ArrivalError(409, "The stored arrival changed after it was received")
            measured = row["measured"]
            if readable_by_owner(measured):
                yield str(target), row, None
                return
            duration = float(measured["duration_seconds"])
            length = min(float(seconds or duration), duration - start)
            if length <= 0:
                raise ArrivalError(409, "Requested window starts beyond this sound")
            excerpt = Path(temp) / ("arrival-" + row["id"][4:16] + "-window.wav")
            decode_window(target, excerpt, start=start, seconds=length)
            yield (
                str(excerpt),
                row,
                dict(
                    basis="decoded by Khipu: Oída's reader does not open this container",
                    container=measured.get("container"),
                    codec=measured.get("codec"),
                    decoder="ffmpeg",
                    start_seconds=start,
                    seconds=round(length, 3),
                    sha256=sha256_of(excerpt),
                ),
            )

    # -- listening bookkeeping -----------------------------------------------------------

    def listening_begins(self, identifier, operation_id, *, workspace_id, route_preset, window):
        with self.db() as db:
            value = self._row(db, identifier)
            entries = value["listenings"]
            # Keep the receipt bounded: the oldest settled listening makes room.
            while len(entries) >= LISTENINGS_KEPT:
                oldest = next((e for e in entries if e["status"] != "listening"), None)
                if oldest is None:
                    break
                entries.remove(oldest)
            entries.append(
                dict(
                    operation_id=operation_id,
                    workspace_id=workspace_id,
                    route_preset=route_preset,
                    window=window,
                    status="listening",
                    started_at=_iso(self.clock()),
                )
            )
            self._save(db, value)

    def listening_ends(self, identifier, operation_id, *, record_id=None, error=None, known=True):
        """Settle one listening: `heard` with its record, `failed` when the owner refused or
        failed it, `unsettled` when what happened at the owner is not known."""
        now = self.clock()
        with self.db() as db:
            value = self._row(db, identifier)
            for entry in value["listenings"]:
                if entry["operation_id"] == operation_id and entry["status"] == "listening":
                    entry.update(
                        status="heard" if record_id else "failed" if known else "unsettled",
                        ended_at=_iso(now),
                        **({"record_id": record_id} if record_id else {}),
                        **({"error": str(error)[:300]} if error and not record_id else {}),
                    )
            value.update(
                retain_until_epoch=now + RETAIN_SECONDS, retain_until=_iso(now + RETAIN_SECONDS)
            )
            self._save(db, value)

    def queue(
        self, identifier, item_id, *, workspace_id=None, workspace_name=None, until=None
    ) -> None:
        """A queued listening names this arrival: it is neither dismissed nor expired meanwhile.

        The hold says which workspace's queue holds it and until when. It ends on that date by
        itself, so an order nobody released (the queue of a workspace that is not open, an
        expiry only a read noticed) cannot keep the arrival queued for good."""
        with self.db() as db:
            value = self._row(db, identifier)
            if value.get("dismissed") or value["bytes"] != "present":
                raise ArrivalError(409, "This arrival can no longer be listened to")
            until = self.clock() + HOLD_SECONDS if until is None else float(until)
            kept = [h for h in value.get("queued", []) if h["item"] != item_id]
            value["queued"] = sorted(
                [*kept, _hold(item_id, workspace_id, until, workspace_name)],
                key=lambda h: h["item"],
            )
            self._save(db, value)

    def unqueue(self, identifier, item_id) -> None:
        with self.db() as db:
            value = self._row(db, identifier)
            value["queued"] = [h for h in value.get("queued", []) if h["item"] != item_id]
            self._save(db, value)

    def program_begins(
        self, identifier, program_id, *, workspace_id=None, workspace_name=None, until
    ) -> None:
        """A program whose steps name this arrival is listening to it from its first window to
        its last: between two windows it is neither dismissed nor expired. The hold ends when
        the program ends, and by itself at `until` (the program's own time limit) if a restart
        took the program away."""
        with self.db() as db:
            value = self._row(db, identifier)
            kept = [h for h in value.get("programs", []) if h["item"] != program_id]
            value["programs"] = sorted(
                [*kept, _hold(program_id, workspace_id, float(until), workspace_name)],
                key=lambda h: h["item"],
            )
            self._save(db, value)

    def program_ends(self, identifier, program_id) -> None:
        with self.db() as db:
            value = self._row(db, identifier)
            value["programs"] = [h for h in value.get("programs", []) if h["item"] != program_id]
            self._save(db, value)

    def write_note(self, identifier, text: str | None, *, ingress: str) -> dict:
        """The listener writes, corrects or withdraws the note of an arrival. Until a human
        account carries it, the note is theirs to change; once linked, the account is a record
        and is not rewritten from here. What the device declared on delivery stays as sent."""
        with self.db() as db:
            value = self._row(db, identifier)
            if (value.get("note_account") or {}).get("status") == "linked":
                raise ArrivalError(
                    409,
                    "This note is already a human account linked to a record; it is not rewritten",
                )
            if value.get("note_linking_until", 0.0) > self.clock():
                raise ArrivalError(
                    409, "This note is being linked to a record right now; try again in a moment"
                )
            value["note"] = dict(
                text=text, written_at=_iso(self.clock()), by="operator", ingress=ingress
            )
            # What an earlier attempt said was about the earlier words.
            value.pop("note_account", None)
            return public(self._save(db, value))

    def note_to_link(self, identifier) -> str | None:
        """The listener's note, while no human account carries it yet."""
        with self.reading() as db:
            value = self._row(db, identifier)
        linked = (value.get("note_account") or {}).get("status") == "linked"
        return None if linked else note_of(value)

    def claim_note(self, identifier) -> str | None:
        """The note to hand to Oída now, held as it is until `note_linked` says what became of
        it: a correction arriving meanwhile is refused rather than left out of the account.

        Once at a time: while one link is being asked for, another (a second listening, or the
        listener's own request) gets None, so the same note never becomes two accounts."""
        with self.db() as db:
            value = self._row(db, identifier)
            if (value.get("note_account") or {}).get("status") == "linked":
                return None
            if value.get("note_linking_until", 0.0) > self.clock():
                return None
            note = note_of(value)
            if note:
                value["note_linking_until"] = self.clock() + LINKING_SECONDS
                self._save(db, value)
            return note

    def record_to_link(self, identifier) -> str | None:
        """The record of the latest listening of this arrival that made one."""
        with self.reading() as db:
            value = self._row(db, identifier)
        heard = [e["record_id"] for e in value["listenings"] if e.get("record_id")]
        return heard[-1] if heard else None

    def note_linked(self, identifier, *, record_id, human_akousma_id=None, error=None) -> dict:
        """Say what became of the note: a human account linked to the record of a listening, or
        why it is not linked yet. Only the first record that takes the note keeps it."""
        with self.db() as db:
            value = self._row(db, identifier)
            if (value.get("note_account") or {}).get("status") == "linked":
                return value["note_account"]
            value.pop("note_linking_until", None)
            value["note_account"] = dict(
                status="linked" if human_akousma_id else "failed",
                record_id=record_id,
                at=_iso(self.clock()),
                basis="a human account linked to a machine listening; never a heard claim",
                **({"human_akousma_id": human_akousma_id} if human_akousma_id else {}),
                **({"error": str(error)[:300]} if error and not human_akousma_id else {}),
            )
            self._save(db, value)
            return value["note_account"]

    def link_run(self, identifier, operation_id, run_id) -> None:
        """Name the run a listening belonged to, once the run knows."""
        with self.db() as db:
            value = self._row(db, identifier)
            for entry in value["listenings"]:
                if entry["operation_id"] == operation_id:
                    entry["run_id"] = run_id
            self._save(db, value)


def _hold(item_id: str, workspace_id: str | None, until: float, name: str | None = None) -> dict:
    return dict(
        item=item_id,
        workspace_id=workspace_id,
        **({"workspace_name": str(name)[:80]} if name else {}),
        until_epoch=until,
        until=_iso(until),
    )


def holds(value: dict, now: float, name: str = "queued") -> list[dict]:
    """The queued orders (`queued`) or the running programs (`programs`) that still hold this
    arrival at `now`."""
    return [
        hold
        for hold in value.get(name) or []
        if isinstance(hold, dict) and hold.get("until_epoch", 0.0) > now
    ]


def state_of(value: dict, now: float) -> str:
    if value.get("dismissed"):
        return "dismissed"
    if value["bytes"] != "present":
        return "expired"
    entries = value["listenings"]
    if any(e["status"] == "listening" for e in entries) or holds(value, now, "programs"):
        return "listening"
    if holds(value, now):
        return "queued"
    if any(e["status"] == "heard" for e in entries):
        return "heard"
    return "failed" if entries else "received"


_COLUMNS = (
    "base TEXT NOT NULL DEFAULT 'received'",
    "hold_until REAL NOT NULL DEFAULT 0",
    "present INTEGER NOT NULL DEFAULT 1",
    "size INTEGER NOT NULL DEFAULT 0",
    "busy_until REAL NOT NULL DEFAULT 0",
)


def _state_sql(now: float) -> str:
    """`state_of` over the indexed columns: `base` is the state without holds, `busy_until`
    the last date a running program holds it and `hold_until` the last of a queued order."""
    now = float(now)
    return (
        "CASE WHEN base IN ('dismissed','expired','listening') THEN base "
        f"WHEN busy_until > {now!r} THEN 'listening' "
        f"WHEN hold_until > {now!r} THEN 'queued' ELSE base END"
    )


_INTERNAL = {"received", "retain_until_epoch", "purge_after", "dismissed", "note_linking_until"}


def public(value: dict) -> dict:
    """The receipt as it leaves the store."""
    out = {key: item for key, item in value.items() if key not in _INTERNAL}
    for name in ("queued", "programs"):
        if name in out:
            out[name] = [
                {k: v for k, v in hold.items() if k != "until_epoch"} for hold in out[name]
            ]
    return out


def record_of(result) -> str | None:
    """The record an owner's listening answer names, as Control reads it."""
    raw = result.get("result", {}) if isinstance(result, dict) else {}
    if isinstance(raw, dict) and isinstance(raw.get("result"), dict):
        raw = raw["result"]
    if not isinstance(raw, dict):
        return None
    event = raw.get("listening_event") or raw.get("event") or {}
    memory = raw.get("memory") or (event.get("memory") if isinstance(event, dict) else None) or {}
    for holder, name in (
        (memory, "akousma_id"),
        (memory, "record_id"),
        (raw, "akousma_id"),
        (event, "akousma_id"),
    ):
        if isinstance(holder, dict) and isinstance(holder.get(name), str) and holder[name]:
            return holder[name]
    return None


_stores: dict[Path, ArrivalStore] = {}
_stores_lock = threading.Lock()


def store() -> ArrivalStore:
    """The operator's arrival store, named by the launcher in KHIPU_ARRIVALS_ROOT."""
    configured = os.environ.get("KHIPU_ARRIVALS_ROOT", "")
    if not configured or not Path(configured).is_absolute():
        raise ArrivalError(503, "Arrivals are not configured for this Khipu")
    root = Path(configured).expanduser().resolve()
    with _stores_lock:
        if root not in _stores:
            try:
                limit = int(os.environ.get("KHIPU_ARRIVALS_MAX_BYTES") or STORE_BYTES)
            except ValueError:
                limit = STORE_BYTES
            _stores[root] = ArrivalStore(root, limit=max(limit, MAX_BYTES))
        return _stores[root]


MEDIA_TYPES = {
    "wav": "audio/wav", "flac": "audio/flac", "mp3": "audio/mpeg", "ogg": "audio/ogg",
    "aiff": "audio/aiff", "mov": "audio/mp4", "matroska": "audio/webm", "caf": "audio/x-caf",
    "aac": "audio/aac", "w64": "audio/wav",
}  # fmt: skip


def build_router():
    from .operation_policy import agent_of, ingress

    router = APIRouter(prefix="/api/owner/arrivals")
    # Set by the server once the listening routes exist: the one call that asks Oída to keep a
    # note as a human account (`link(store, arrival_id, record_id)`).
    router.link_note = None

    def refusing(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ArrivalError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    async def chunks(request):
        """The body as it comes. Silence longer than the idle limit ends the delivery."""
        iterator = request.stream().__aiter__()
        while True:
            try:
                async with asyncio.timeout(IDLE_SECONDS):
                    chunk = await iterator.__anext__()
            except StopAsyncIteration:
                return
            if chunk:
                yield chunk

    @router.post("")
    async def deliver(request: Request, response: Response):
        key = request.headers.get("idempotency-key", "")
        reception = None
        try:
            arrivals = store()
            declared = parse_declared(request.headers.get("x-khipu-arrival"))
            by = agent_of(request)
            if by and (declared.note is not None or declared.location is not None):
                # The note and the place are the listener's own. An agent delivers the sound;
                # what it has to say of it belongs in its own listening.
                raise ArrivalError(422, "An agent's delivery carries no note and no place")
            expected = request.headers.get("x-khipu-arrival-sha256")
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > MAX_BYTES:
                raise ArrivalError(413, "An arrival holds 96 MiB at most")
            known = await asyncio.to_thread(arrivals.by_key, key)
            if known is not None:
                # A repeated delivery: read what was sent again, keep none of it, and answer
                # with the first receipt when the bytes are the same.
                digest, size = hashlib.sha256(), 0
                async for chunk in chunks(request):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ArrivalError(413, "An arrival holds 96 MiB at most")
                    digest.update(chunk)
                if digest.hexdigest() != arrivals.delivery_sha(key):
                    raise ArrivalError(409, "This Idempotency-Key already delivered other audio")
                return dict(known, replayed=True)
            reception = await asyncio.to_thread(
                arrivals.begin,
                key,
                declared,
                expected=expected,
                ingress=ingress(request),
                by=by or "operator",
            )
            async for chunk in chunks(request):
                await asyncio.to_thread(reception.write, chunk)
            receipt, created = await asyncio.to_thread(reception.commit)
            response.status_code = 201 if created else 200
            return receipt if created else dict(receipt, already_held=True)
        except ArrivalError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except TimeoutError as exc:
            raise HTTPException(
                408, "The delivery stopped arriving; nothing of it was kept"
            ) from exc
        except ClientDisconnect as exc:
            raise HTTPException(400, "The delivery was cut; nothing of it was kept") from exc
        finally:
            if reception is not None:
                await asyncio.to_thread(reception.abort)

    @router.get("")
    def listing(limit: int = 100, state: str | None = None):
        if not 1 <= limit <= 200:
            raise HTTPException(422, "Invalid arrivals page")
        states = set(state.split(",")) if state else None
        return refusing(lambda: store().list(limit=limit, states=states))

    @router.get("/retention")
    def read_retention():
        return refusing(lambda: store().retention())

    @router.put("/retention")
    async def write_retention(request: Request):
        if agent_of(request):
            raise HTTPException(403, "How long arrivals are kept is the owner's to set")
        raw = await request.body()
        try:
            value = json.loads(raw) if len(raw) <= 4096 else None
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise HTTPException(422, "Expected {changes, expected_revision}")
        return await asyncio.to_thread(
            refusing,
            lambda: store().set_retention(value.get("changes"), value.get("expected_revision")),
        )

    @router.get("/by-key/{key}")
    def by_key(key: str):
        receipt = refusing(lambda: store().by_key(key))
        if receipt is None:
            raise HTTPException(404, "No delivery with this key was received")
        return receipt

    @router.get("/audio/{identifier}")
    def audio(identifier: str):
        path, receipt = refusing(lambda: store().audio(identifier))
        return FileResponse(
            path,
            media_type=MEDIA_TYPES.get(
                receipt["measured"].get("container") or "", "application/octet-stream"
            ),
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/{identifier}")
    def detail(identifier: str):
        return refusing(lambda: store().get(identifier))

    def person(request: Request):
        """The note routes answer a person's pages. An agent has no note to write here."""
        if agent_of(request):
            raise HTTPException(403, "The note of an arrival is the listener's own to write")

    @router.put("/{identifier}/note")
    async def write_note(identifier: str, request: Request):
        person(request)
        raw = bytearray()
        try:
            async with asyncio.timeout(15):
                async for chunk in request.stream():
                    raw.extend(chunk)
                    if len(raw) > 8192:
                        raise HTTPException(413, "The note is too large")
        except TimeoutError as exc:
            raise HTTPException(408, "The note timed out") from exc
        try:
            body = NoteBody.model_validate_json(bytes(raw))
        except ValidationError as exc:
            raise HTTPException(422, f"note: {exc.errors()[0]['msg']}"[:300]) from exc
        return await asyncio.to_thread(
            refusing, lambda: store().write_note(identifier, body.note, ingress=ingress(request))
        )

    @router.post("/{identifier}/{action}")
    def decide(identifier: str, action: str, request: Request):
        if action == "link-note":
            # For an arrival that was heard before its note was written: the note becomes a
            # human account linked to the record of its latest listening, now and once.
            person(request)
            arrivals = refusing(store)
            note = refusing(lambda: arrivals.note_to_link(identifier))
            record = refusing(lambda: arrivals.record_to_link(identifier))
            if not note:
                raise HTTPException(
                    409, "This arrival has no note to link, or it is linked already"
                )
            if not record:
                raise HTTPException(
                    409, "No listening of this arrival has made a record yet; the note is "
                    "linked when one does",
                )  # fmt: skip
            if router.link_note is None:
                raise HTTPException(503, "Oída is not connected to keep this note")
            if router.link_note(arrivals, identifier, record) is None:
                raise HTTPException(
                    409, "This note is being linked by a listening right now; read it again soon"
                )
            return refusing(lambda: arrivals.get(identifier))
        if action not in {"dismiss", "restore"}:
            raise HTTPException(404, "route not available")
        return refusing(lambda: getattr(store(), action)(identifier))

    return router
