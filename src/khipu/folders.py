"""Private, bounded folder inventory. Indexed bytes are rechecked before listening."""

import hashlib
import json
import os
import random
import re
import stat
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .compatibility import environment_value
from .discovery_sources import AUDIO_EXTENSIONS

MAX_BYTES = 96 * 1024 * 1024
SCAN_BYTES = 1024 * 1024 * 1024


def roots():
    configured = environment_value("KHIPU_FOLDER_ROOTS")
    germ_output = Path(
        os.environ.get("GERM_OUTPUT_DIR", str(Path(__file__).resolve().parents[3] / "germ/output"))
    )
    defaults = [(Path.home() / "Music/Centaur").resolve(), germ_output.expanduser().resolve()]
    return (
        [Path(p).expanduser().resolve() for p in configured.split(os.pathsep) if p.strip()]
        if configured
        else defaults
    )


def checked(path):
    path = Path(path).expanduser().resolve(strict=True)
    if not any(path == root or root in path.parents for root in roots()):
        raise ValueError("Choose a directory inside an allowed sound root")
    return path


@contextmanager
def database():
    from .sqlite_util import connect
    from .state_paths import station_path

    path = station_path("signals.sqlite3")
    if path is None:
        raise HTTPException(503, "Configure local storage for folder indexing")
    db = connect(path, timeout=10, isolation_level="")
    db.execute("CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, folder TEXT, payload TEXT)")
    try:
        with db:
            yield db
    finally:
        db.close()


@contextmanager
def open_checked(path):
    path = checked(path)
    parent = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Choose a regular sound file")
            yield stream
    finally:
        os.close(parent)


def inspect(path, deadline, budget):
    path = checked(path)
    with open_checked(path) as stream:
        info = os.fstat(stream.fileno())
        if not 0 < info.st_size <= min(MAX_BYTES, budget[0]):
            raise ValueError("Sound must be no larger than 96 MiB")
        identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        digest = hashlib.sha256()
        size = 0
        while chunk := stream.read(min(1024 * 1024, max(1, budget[0] + 1))):
            budget[0] -= len(chunk)
            size += len(chunk)
            if time.monotonic() > deadline or size > MAX_BYTES or budget[0] < 0:
                raise ValueError("Folder scan exceeded its byte or time limit")
            digest.update(chunk)
        after = os.fstat(stream.fileno())
        if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != identity:
            raise ValueError("Sound changed during folder scan")
        # Probe directly without copying up to 96 MiB to a temporary file; re-verify
        # path identity after ffprobe so a concurrent swap cannot attach stale metadata.
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=sample_rate:format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=max(0.1, min(5, deadline - time.monotonic())),
            check=True,
        )
        post = os.stat(path, follow_symlinks=False)
        if (post.st_dev, post.st_ino, post.st_size, post.st_mtime_ns) != identity:
            raise ValueError("Sound changed during folder scan")
        metadata = json.loads(result.stdout)
    duration = float(metadata["format"]["duration"])
    sample_rate = int(metadata["streams"][0]["sample_rate"])
    if not 0 < duration <= 86400 or not 0 < sample_rate <= 768000:
        raise ValueError("Unsupported sound duration or sample rate")
    sha = digest.hexdigest()
    return dict(
        id=hashlib.sha256((str(path) + sha).encode()).hexdigest(),
        path=str(path),
        name=path.name,
        size=size,
        sha256=sha,
        duration=duration,
        sample_rate=sample_rate,
    )


def _refresh(directory):
    directory = checked(directory)
    if not directory.is_dir():
        raise ValueError("Choose a sound directory")
    deadline = time.monotonic() + 60
    rows, skipped, visited = [], 0, 0
    budget = [SCAN_BYTES]
    pending = [directory]
    while pending:
        base = pending.pop()
        names = []
        with os.scandir(base) as entries:
            for item in entries:
                visited += 1
                if visited > 10000 or time.monotonic() > deadline:
                    raise ValueError("Folder exceeds the 10,000-entry or 60-second scan limit")
                if item.name.startswith("."):
                    continue
                if item.is_dir(follow_symlinks=False):
                    pending.append(Path(item.path))
                else:
                    names.append(item.name)
        pending.sort(reverse=True)
        for name in sorted(names):
            path = Path(base) / name
            if name.startswith(".") or path.suffix.lower() not in AUDIO_EXTENSIONS:
                continue
            try:
                row = inspect(path, deadline, budget)
                rows.append(row)
            except (ValueError, OSError, KeyError, IndexError, subprocess.SubprocessError):
                skipped += 1
            if budget[0] < 0:
                raise ValueError("Folder scan exceeds 1 GiB")
    rows.sort(key=lambda row: row["path"])
    folder = hashlib.sha256(str(directory).encode()).hexdigest()
    with database() as db:
        count = db.execute("SELECT count(*) FROM files").fetchone()[0]
        added = sum(
            not db.execute("SELECT 1 FROM files WHERE id=?", (row["id"],)).fetchone()
            for row in rows
        )
        if count + added > 10000:
            raise ValueError("Private inventory reached its 10,000-file limit")
        # Keep content-addressed historical entries: admitted plans retain their membership.
        for row in rows:
            db.execute(
                "INSERT OR REPLACE INTO files VALUES (?, ?, ?)",
                (row["id"], folder, json.dumps(row)),
            )
    return dict(folder=folder, files=rows, skipped=skipped, membership=[r["id"] for r in rows])


def entry(identity):
    with database() as db:
        value = db.execute("SELECT payload FROM files WHERE id=?", (identity,)).fetchone()
    if value is None:
        raise ValueError("Folder sound is no longer indexed; refresh the folder")
    return json.loads(value[0])


@contextmanager
def frozen(reference):
    row = entry(reference.removeprefix("folder:"))
    path = checked(row["path"])
    with tempfile.TemporaryDirectory(prefix="centaur-folder-") as temp:
        target = Path(temp) / path.name
        digest = hashlib.sha256()
        deadline = time.monotonic() + 10
        with open_checked(path) as source, target.open("wb") as dest:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError("Indexed sound is no longer a regular file")
            size = 0
            while block := source.read(1024 * 1024):
                size += len(block)
                if size > MAX_BYTES or time.monotonic() > deadline:
                    raise ValueError("Sound exceeds capture bounds")
                digest.update(block)
                dest.write(block)
        if digest.hexdigest() != row["sha256"]:
            raise ValueError("Indexed sound changed; refresh and select it again")
        yield str(target), row


def sweep_selection(sweep, index, seconds):
    members = sweep["membership"]
    rng = random.Random(f"{sweep['seed']}:{index}")
    identity = (
        rng.choice(members) if sweep["mode"] == "random_file" else members[index % len(members)]
    )
    row = entry(identity)
    start = (
        rng.uniform(0, max(0, row["duration"] - seconds)) if sweep["mode"] == "random_window" else 0
    )
    return dict(kind="file", ref="folder:" + identity, label=row["name"], start_seconds=start)


class FolderSweep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["next_file", "random_file", "random_window"] = "next_file"
    membership: list[str] = Field(min_length=1, max_length=10000)
    seed: int = Field(default=0, ge=0, le=2147483647)

    @model_validator(mode="after")
    def valid(self):
        if any(not re.fullmatch(r"[a-f0-9]{64}", key) for key in self.membership):
            raise ValueError("Folder membership must name indexed sounds")
        if self.mode == "random_window" and len(self.membership) != 1:
            raise ValueError("Random window selects one sound")
        return self


_scan_slot = threading.BoundedSemaphore(1)


def refresh(directory):
    if not _scan_slot.acquire(blocking=False):
        raise HTTPException(429, "A folder scan is already running")
    try:
        return _refresh(directory)
    finally:
        _scan_slot.release()
