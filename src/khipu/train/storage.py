"""Fail-closed encrypted-volume storage; reads never create paths or indexes."""

import contextvars
import fcntl
import hashlib
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException

from ..benchmark.imports import canonical
from .contracts import CONTRACTS, RECORD_MODELS, Record

MAX_SCAN_BYTES = 67108864
MAX_RECORDS = 2000
MAX_RECORD_BYTES = 1048576
# New attempts reserve their remaining ledger writes inside the normal limit.
# A small, fixed overflow permits terminal bookkeeping for pre-reservation stores.
RECOVERY_RECORDS = 8
RECOVERY_BYTES = RECOVERY_RECORDS * MAX_RECORD_BYTES
# Within one operation the volume identity (two subprocesses) is read once at entry and
# again right before each record or object is linked; free space is read on every check.
_CHECKED = contextvars.ContextVar("train_volume_checked", default=None)


VANISHED = "Train volume became unavailable during the write; the record was not committed"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe(root, relative):
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()) or any(
        p.is_symlink() for p in (path, *path.parents)
    ):
        raise HTTPException(409, "Train custody path unavailable")
    return path


class Volume:
    def __init__(self, root=None, *, uuid=None, image=None, floors=None):
        self.root = Path(root) if root else None
        self.uuid, self.image = uuid, Path(image) if image else None
        self.floors = floors

    @classmethod
    def environment(cls):
        keys = (
            "KHIPU_TRAIN_MIN_FREE_BYTES",
            "KHIPU_TRAIN_MIN_BACKING_FREE_BYTES",
            "KHIPU_TRAIN_MIN_OWNER_FREE_BYTES",
        )
        try:
            floors = tuple(int(os.environ[k]) for k in keys)
        except (KeyError, ValueError):
            floors = None
        return cls(
            os.environ.get("KHIPU_TRAIN_ROOT"),
            uuid=os.environ.get("KHIPU_TRAIN_VOLUME_UUID"),
            image=os.environ.get("KHIPU_TRAIN_IMAGE"),
            floors=floors,
        )

    def check(self, owner_root=None):
        if (
            not self.root
            or not self.uuid
            or not self.image
            or not self.floors
            or min(self.floors) < 1048576
        ):
            raise HTTPException(
                503, "Configure the encrypted Train volume identity and numerical disk floors"
            )
        if self.root.name != "train" or not self.root.is_dir() or not self.image.is_dir():
            raise HTTPException(503, "Unlock and qualify the encrypted Train volume")
        safe(self.root, ".")
        safe(self.image, ".")
        try:
            info = plistlib.loads(
                subprocess.check_output(
                    ["diskutil", "info", "-plist", str(self.root.parent)],
                    timeout=3,
                    stderr=subprocess.DEVNULL,
                )
            )
            # `hdiutil isencrypted` cannot open an attached sparsebundle ("Resource
            # temporarily unavailable"), and `diskutil info -plist` has no `Mounted`
            # key. The attached image's own entry carries its encryption state and
            # the device node and mount point it serves.
            images = plistlib.loads(
                subprocess.check_output(
                    ["hdiutil", "info", "-plist"], timeout=3, stderr=subprocess.DEVNULL
                )
            )
            mount, device = str(self.root.parent), info.get("DeviceNode")
            match = [
                i
                for i in images.get("images", [])
                if Path(i.get("image-path", "")).resolve() == self.image.resolve()
                and any(
                    e.get("mount-point") == mount and e.get("dev-entry") == device
                    for e in i.get("system-entities", [])
                )
            ]
            valid = (
                info.get("VolumeUUID") == self.uuid
                and info.get("MountPoint") == mount
                and info.get("FilesystemType") == "apfs"
                and device
                and len(match) == 1
                and match[0].get("image-encrypted") is True
                # A mount point under a directory this process can write (unlike
                # /Volumes) could be recreated as an internal folder after a detach
                # between this check and a write.
                and not os.access(self.root.parent.parent, os.W_OK)
            )
            if not valid:
                raise ValueError()
            paths = (self.root, self.image.parent, owner_root)
            if owner_root is None or any(
                shutil.disk_usage(p).free < floor
                for p, floor in zip(paths, self.floors, strict=True)
            ):
                raise ValueError()
        except (OSError, ValueError, subprocess.SubprocessError, plistlib.InvalidFileException):
            raise HTTPException(
                503, "Train mount identity or resource floor unavailable; no internal fallback"
            ) from None
        return self.root


class Store:
    def __init__(self, volume, owner_root, workspace):
        self.volume, self.owner_root = volume, Path(owner_root) if owner_root else None
        self.workspace = (
            {"id": workspace["id"], "generation": workspace["generation"]} if workspace else None
        )

    def root(self, fresh=False):
        if not self.workspace or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", self.workspace["id"]):
            raise HTTPException(503, "Train needs a verified workspace")
        memo = _CHECKED.get()
        if memo is not None and not fresh and id(self) in memo:
            root = memo[id(self)]
        else:
            root = self.volume.check(self.owner_root)
            if memo is not None:
                memo[id(self)] = root
        return safe(root, "workspaces/" + self.workspace["id"])

    @contextmanager
    def operation(self):
        if _CHECKED.get() is not None:
            yield
            return
        token = _CHECKED.set({})
        try:
            yield
        finally:
            _CHECKED.reset(token)

    def status(self):
        try:
            self.root()
            return dict(state="ready", private_payloads="encrypted_volume", trainable=False)
        except HTTPException as e:
            return dict(state="unavailable", reason=e.detail, trainable=False)

    @contextmanager
    def writer(self):
        with self.operation():
            with self._writer():
                yield

    @contextmanager
    def _writer(self):
        self.root()
        index_root = safe(self.owner_root, "train")
        index_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_path = safe(index_root, "writer.lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise HTTPException(409, "Another Train write is active") from None
            self.root(fresh=True)
            yield
        finally:
            os.close(fd)

    def all(self, kind=None, *, with_size=False):
        root = self.root()
        directory = safe(root, "records")
        if not directory.exists():
            return ([], 0) if with_size else []
        rows, size, scanned = [], 0, 0
        for path in sorted(directory.glob("*/*/*.json")):
            safe(root, path.relative_to(root))
            scanned += 1
            size += path.stat().st_size
            if (
                scanned > MAX_RECORDS + RECOVERY_RECORDS
                or path.stat().st_size > MAX_RECORD_BYTES
                or size > MAX_SCAN_BYTES + RECOVERY_BYTES
            ):
                raise HTTPException(409, "Train record scan exceeds the declared bound")
            try:
                row = json.loads(path.read_bytes())
                Record.model_validate(row)
                content = {k: v for k, v in row.items() if k != "id"}
                if (
                    sha(canonical(content)) != row["id"]
                    or path.stem != row["id"]
                    or row["workspace"]["id"] != self.workspace["id"]
                    or row["contract"] != CONTRACTS.get(row["kind"])
                    or path.parent.parent.name != row["kind"]
                    or path.parent.name != row["created_at"][:7]
                    or set(row["source_bindings"]) != set(row["sources"])
                ):
                    raise ValueError()
                RECORD_MODELS[row["kind"]].model_validate(row["body"])
                if kind is None or row["kind"] == kind:
                    rows.append(row)
            except (ValueError, KeyError, TypeError, RecursionError):
                raise HTTPException(
                    409, "Train record checksum unavailable; reconcile custody before use"
                ) from None
        self.root()
        return (rows, size) if with_size else rows

    def get(self, identifier):
        if not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise HTTPException(404, "Train record unavailable")
        row = next((r for r in self.all() if r["id"] == identifier), None)
        if row is None:
            raise HTTPException(404, "Train record unavailable")
        return row

    def replay_key(self, key, request):
        kh, rh = sha(key.encode()), sha(canonical(request))
        for row in self.all():
            if row.get("key_hash") == kh:
                if row["request_hash"] != rh:
                    raise HTTPException(409, "Idempotency key belongs to another request")
                return row
        return None

    @staticmethod
    def pending_writes(rows):
        """Worst-case remaining ledger writes, derived durably after a restart."""
        settled = {
            parent for row in rows if row["kind"] == "cycle-receipt" for parent in row["parents"]
        }
        reserved = 0
        for attempt in (r for r in rows if r["kind"] == "cycle-attempt" and r["id"] not in settled):
            written = {r["kind"] for r in rows if attempt["id"] in r["parents"]}
            reserved += len({"cycle-dispatch", "cycle-cancel", "tie", "cycle-receipt"} - written)
        return reserved

    @staticmethod
    def is_recovery(row, rows):
        if row["kind"] not in {"cycle-receipt", "cycle-cancel"}:
            return False
        attempts = {r["id"] for r in rows if r["kind"] == "cycle-attempt"}
        targets = attempts.intersection(row["parents"])
        if len(targets) != 1:
            return False
        target = next(iter(targets))
        return not any(
            target in r["parents"] and r["kind"] in {row["kind"], "cycle-receipt"} for r in rows
        )

    def append(self, kind, body, key, request, *, sources=(), parents=()):
        root = self.root()
        if len(set(sources)) > 16 or len(set(parents)) > 200:
            raise HTTPException(413, "Train lineage exceeds its record allowance")
        prior = self.replay_key(key, request)
        if prior:
            return prior
        current, current_bytes = self.all(with_size=True)
        created = datetime.now(UTC).isoformat()
        bindings = {}
        for source_row in sorted(self.all("source"), key=lambda r: (r["created_at"], r["id"])):
            if source_row["body"]["key"] in sources:
                bindings[source_row["body"]["key"]] = sha(canonical(source_row["body"]))
        row = dict(
            source_bindings=bindings,
            contract=f"khipu/train-{kind}/v1",
            kind=kind,
            workspace=self.workspace,
            created_at=created,
            body=body,
            sources=list(sources),
            parents=list(parents),
            key_hash=sha(key.encode()),
            request_hash=sha(canonical(request)),
        )
        RECORD_MODELS[kind].model_validate(body)
        raw = canonical(row)
        if len(raw) > MAX_RECORD_BYTES:
            raise HTTPException(413, "Train record exceeds byte allowance")
        row["id"] = sha(raw)
        committed = canonical(row)
        if len(committed) > MAX_RECORD_BYTES:
            raise HTTPException(413, "Train record exceeds byte allowance")
        reserve = self.pending_writes([*current, row])
        recovery = self.is_recovery(row, current)
        record_limit = MAX_RECORDS + (RECOVERY_RECORDS if recovery else 0)
        byte_limit = MAX_SCAN_BYTES + (RECOVERY_BYTES if recovery else 0)
        if len(current) + 1 + (0 if recovery else reserve) > record_limit:
            raise HTTPException(409, "Train record capacity reached; terminal writes are reserved")
        if (
            current_bytes + len(committed) + (0 if recovery else reserve * MAX_RECORD_BYTES)
            > byte_limit
        ):
            raise HTTPException(409, "Train record byte capacity reached; no further admission")
        directory = safe(root, f"records/{kind}/{created[:7]}")
        scratch = safe(root, "scratch")
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, name = tempfile.mkstemp(dir=scratch)
        except OSError:
            raise HTTPException(503, VANISHED) from None
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(committed)
                stream.flush()
                os.fsync(stream.fileno())
            self.root(fresh=True)
            target = safe(directory, row["id"] + ".json")
            os.link(name, target)
            directory_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            raise HTTPException(503, VANISHED) from None
        finally:
            with suppress(OSError):
                Path(name).unlink(missing_ok=True)
        self.index(row)
        return row

    def index(self, row):
        # No payload, source path, caption, prompt or rights text enters the internal index.
        root = safe(self.owner_root, "train")
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = safe(root, "index.sqlite3")
        for suffix in ("-wal", "-shm", "-journal"):
            safe(root, "index.sqlite3" + suffix)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, kind TEXT, created_at TEXT)"
            )
            db.execute(
                "INSERT OR IGNORE INTO records VALUES(?,?,?)",
                (row["id"], row["kind"], row["created_at"]),
            )
        path.chmod(0o600)

    def rebuild(self):
        rows = self.all()
        root = safe(self.owner_root, "train")
        path = safe(root, "index.sqlite3")
        if path.exists():
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DELETE FROM records")
        for row in rows:
            self.index(row)
        return dict(state="complete", entries=len(rows), content_copied=False)

    def object(self, data):
        root = self.root()
        if len(data) > 16777216:
            raise HTTPException(413, "Train object exceeds byte allowance")
        identifier = sha(data)
        target = safe(root, f"objects/{identifier[:2]}/{identifier}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            raise HTTPException(503, VANISHED) from None
        if target.exists():
            if sha(target.read_bytes()) != identifier:
                raise HTTPException(409, "Train object changed")
            return identifier
        scratch = safe(root, "scratch")
        try:
            scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, name = tempfile.mkstemp(dir=scratch)
        except OSError:
            raise HTTPException(503, VANISHED) from None
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            self.root(fresh=True)
            os.link(name, target)
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            raise HTTPException(503, VANISHED) from None
        finally:
            with suppress(OSError):
                Path(name).unlink(missing_ok=True)
        self.root()
        return identifier
