"""Shared SQLite connection utilities for Khipu's local state databases."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


def readonly_uri(path: Path | str) -> str:
    """RFC-safe SQLite file URI with ``mode=ro`` (handles ``?``, ``#``, spaces)."""
    return Path(path).resolve().as_uri() + "?mode=ro"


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
        db.execute("PRAGMA journal_mode=WAL")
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
