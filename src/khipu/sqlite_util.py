"""Shared SQLite connection utilities for Khipu's local state databases."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path


def readonly_uri(path: Path | str) -> str:
    """RFC-safe SQLite file URI with ``mode=ro`` (handles ``?``, ``#``, spaces)."""
    return Path(path).resolve().as_uri() + "?mode=ro"


def _use_wal(db: sqlite3.Connection, timeout: float) -> None:
    """Put the database in WAL mode, waiting out a writer on another connection.

    WAL persists in the file, so only the first opening of a new store switches it. That switch
    needs the database to itself, and SQLite may refuse it at once ("database is locked") instead
    of calling the busy handler while another connection writes; it is tried again until the
    timeout, and a database already in WAL is not switched at all.
    """
    deadline = time.monotonic() + max(float(timeout), 0.0)
    delay = 0.005
    while True:
        try:
            if str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal":
                return
            db.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as error:
            text = str(error).lower()
            if ("locked" not in text and "busy" not in text) or time.monotonic() >= deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 0.1)


def connect(
    path: Path | str,
    *,
    timeout: float = 15.0,
    readonly: bool = False,
    wal: bool = True,
    isolation_level: str | None = None,
) -> sqlite3.Connection:
    target = Path(path)
    busy_ms = max(1000, int(float(timeout) * 1000))
    if readonly:
        db = sqlite3.connect(
            readonly_uri(target),
            uri=True,
            timeout=timeout,
            isolation_level=isolation_level,
        )
        db.execute(f"PRAGMA busy_timeout={busy_ms}")
        return db
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=timeout, isolation_level=isolation_level)
    db.execute(f"PRAGMA busy_timeout={busy_ms}")
    if wal:
        _use_wal(db, timeout)
        db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA foreign_keys=ON")
    return db


@contextmanager
def transaction(
    path: Path | str,
    *,
    timeout: float = 15.0,
    wal: bool = True,
    immediate: bool = True,
):
    with closing(connect(path, timeout=timeout, wal=wal, isolation_level=None)) as db:
        if immediate:
            db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        if db.in_transaction:
            db.execute("COMMIT")


@contextmanager
def readonly(path: Path | str, *, timeout: float = 5.0):
    with closing(connect(path, timeout=timeout, readonly=True, isolation_level=None)) as db:
        yield db


def revision(path):
    """Cheap invalidation for local SQLite readers, including uncheckpointed writes."""
    parts = []
    for suffix in ("", "-wal", "-journal"):
        try:
            s = Path(str(path) + suffix).stat()
        except FileNotFoundError:
            parts.append(None)
        except OSError:
            return None
        else:
            # Read-only WAL opening can create an empty sidecar without a commit.
            parts.append(
                None
                if suffix and not s.st_size
                else (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            )
    return tuple(parts) if parts[0] else None
