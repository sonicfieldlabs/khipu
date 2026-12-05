"""Consistent read snapshots of live owner stores (`centaur/store-snapshot/v1`).

Finding P0-05. Both exporters opened live workspace databases with
``mode=ro&immutable=1``. That flag is a *promise by the caller* that the file
will not change, and SQLite takes it at its word: an immutable connection skips
locking and change detection entirely. Against a live WAL store the promise is
false, and the documented consequence is that the read may be wrong. A
disposable fixture reproduced it — a committed row that a normal read-only
connection returned and an immutable connection did not.

The repair is not to drop ``immutable=1``; a plain read-only connection is
consistent only per statement, and an export is many statements against several
stores. The repair is to make the promise *true* by copying the store into a
staging artifact with SQLite's online backup mechanism, which is designed to run
against a live writer, and then reading that genuinely frozen file immutably.

What this module deliberately does not do:

* It does not checkpoint, ``VACUUM``, or otherwise touch the source. A reader
  that repairs the thing it is reading is not a reader.
* It does not copy the main database file on its own. The ``-wal`` beside it may
  hold committed transactions that the main file does not, which is exactly how
  the original defect produced a missing row.
* It does not claim that snapshotting several stores together makes them one
  transaction. They were copied at different instants and each carries its own
  watermark, so a join across them is checkable rather than assumed.

References: https://www.sqlite.org/uri.html#uriimmutable and
https://www.sqlite.org/backup.html
"""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

CONTRACT = "centaur/store-snapshot/v1"

#: How long a single backup step waits for the source's write lock.
DEFAULT_TIMEOUT_SECONDS = 15.0
#: How many times a backup restarted by a concurrent writer is re-attempted.
DEFAULT_ATTEMPTS = 4
#: Pages per backup step. Small enough to yield to a live writer between steps.
BACKUP_PAGES = 256


class SnapshotError(RuntimeError):
    """A consistent snapshot could not be taken, so nothing may be exported."""


@dataclass(frozen=True)
class Watermark:
    """What one store held at the instant it was frozen.

    Row counts and maximum rowids are not a global clock. They are the cheapest
    honest answer to "was this the same store the other one was joined against",
    and two exports that disagree here were taken at different instants.
    """

    tables: dict[str, dict[str, int | None]]

    def as_dict(self) -> dict:
        return {"tables": self.tables}


@dataclass(frozen=True)
class Snapshot:
    """A frozen copy of one owner store, safe to read immutably."""

    source: Path
    path: Path
    sha256: str
    size_bytes: int
    taken_at: str
    attempts: int
    watermark: Watermark
    #: Whether a ``-wal`` sidecar was beside the source *at the instant the
    #: snapshot began*. This is an observation, not a property of the store.
    #: SQLite removes the sidecar when the last connection closes cleanly, so a
    #: live workspace store flickers between having one and not: the same
    #: Akousmata store was observed both ways within a minute. That is precisely
    #: why "is this file safe to read immutably?" cannot be answered by looking
    #: at it, and why the snapshot is taken unconditionally.
    source_wal_observed: bool
    extras: dict = field(default_factory=dict)

    def connect(self) -> sqlite3.Connection:
        """Open the frozen copy. Here ``immutable=1`` is a true statement."""
        conn = sqlite3.connect(f"{self.path.as_uri()}?mode=ro&immutable=1", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        return conn

    def receipt(self) -> dict:
        """What the bundle records about this store's extraction."""
        return {
            "contract": CONTRACT,
            "store": self.source.name,
            "snapshot_sha256": self.sha256,
            "snapshot_size_bytes": self.size_bytes,
            "taken_at": self.taken_at,
            "attempts": self.attempts,
            "source_wal_observed_at_start": self.source_wal_observed,
            "watermark": self.watermark.as_dict(),
            "method": "sqlite-online-backup",
            **self.extras,
        }


def _watermark(conn: sqlite3.Connection) -> Watermark:
    tables: dict[str, dict[str, int | None]] = {}
    names = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    for name in names:
        quoted = '"' + name.replace('"', '""') + '"'
        count = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
        try:
            top = conn.execute(f"SELECT MAX(rowid) FROM {quoted}").fetchone()[0]
        except sqlite3.OperationalError:
            top = None  # WITHOUT ROWID table; the count still says something.
        tables[name] = {"rows": int(count), "max_rowid": top}
    return Watermark(tables=tables)


def _digest(path: Path, check_deadline=lambda: None) -> tuple[str, int]:
    sha = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            check_deadline()
            sha.update(chunk)
            size += len(chunk)
    return sha.hexdigest(), size


def take_snapshot(
    source: Path,
    staging_dir: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    attempts: int = DEFAULT_ATTEMPTS,
) -> Snapshot:
    staging_dir = Path(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    owned = Path(tempfile.mkdtemp(prefix="owner-", dir=staging_dir))
    try:
        return _take_snapshot(source, owned, timeout=timeout, attempts=attempts)
    except sqlite3.Error as exc:
        shutil.rmtree(owned)
        raise SnapshotError("snapshot failed or was interrupted; nothing exported") from exc
    except BaseException:
        shutil.rmtree(owned)
        raise


def _take_snapshot(
    source: Path,
    staging_dir: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    attempts: int = DEFAULT_ATTEMPTS,
) -> Snapshot:
    """Copy one live SQLite store into ``staging_dir`` and freeze it.

    Raises :class:`SnapshotError` when a consistent copy could not be taken
    within ``attempts``. Refusing is the correct outcome: a partial or restarted
    copy that is exported anyway is the defect this module exists to remove.
    """
    source = Path(source).resolve()
    if not source.is_file():
        raise SnapshotError(f"No store at {source}")

    staging_dir = Path(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    if not math.isfinite(timeout) or timeout <= 0 or attempts < 1:
        raise SnapshotError("snapshot timeout and attempts must be positive")
    fd, filename = tempfile.mkstemp(prefix="store-", suffix=".sqlite", dir=staging_dir)
    os.close(fd)
    destination = Path(filename)
    started_at = datetime.now(UTC).isoformat()
    deadline = time.monotonic() + timeout

    def check_deadline(*_args):
        if time.monotonic() >= deadline:
            raise SnapshotError("snapshot deadline exceeded; nothing exported")

    wal_observed = source.with_name(source.name + "-wal").exists()

    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        if destination.exists():
            destination.unlink()
        try:
            check_deadline()
            # mode=ro, *not* immutable: the whole point is that this connection
            # must see the WAL and cooperate with whoever is writing it.
            src = sqlite3.connect(
                f"{source.as_uri()}?mode=ro", uri=True, timeout=min(0.05, timeout)
            )
            try:
                src.execute("PRAGMA query_only=ON")
                dst = sqlite3.connect(destination)
                try:
                    # The online backup API restarts itself if the source is
                    # written mid-copy, so the finished file is one consistent
                    # point in time rather than a smear across several.
                    src.backup(
                        dst, pages=BACKUP_PAGES, sleep=min(0.05, timeout), progress=check_deadline
                    )
                    dst.commit()
                finally:
                    dst.close()
            finally:
                src.close()
        except sqlite3.OperationalError as exc:  # locked, busy, interrupted
            last_error = exc
            time.sleep(max(0, min(0.25 * attempt, deadline - time.monotonic())))
            continue
        except BaseException:
            destination.unlink(missing_ok=True)
            raise

        taken_at = datetime.now(UTC).isoformat()
        with closing(sqlite3.connect(f"{destination.as_uri()}?mode=ro", uri=True)) as check:
            check.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                last_error = SnapshotError(
                    f"snapshot of {source.name} failed integrity: {integrity}"
                )
                continue
            mark = _watermark(check)

        sha, size = _digest(destination, check_deadline)
        check_deadline()
        return Snapshot(
            source=source,
            path=destination,
            sha256=sha,
            size_bytes=size,
            taken_at=taken_at,
            attempts=attempt,
            watermark=mark,
            source_wal_observed=wal_observed,
            extras={
                "started_at": started_at,
                "completed_at": datetime.now(UTC).isoformat(),
                "deadline_seconds": timeout,
            },
        )

    destination.unlink(missing_ok=True)
    raise SnapshotError(
        f"Could not take a consistent snapshot of {source} in {attempts} attempts: {last_error}. "
        "Nothing was exported. Retry when the store is quieter; do not fall back to an "
        "immutable read of the live file."
    )


class SnapshotSet:
    """Several owner stores frozen for one export, each with its own watermark.

    Copying them together does not make them atomic, and this class does not
    pretend otherwise: it records the spread between the first and last snapshot
    so a consumer can judge whether a join across them is safe, and
    :meth:`require_join_window` refuses when it is not.
    """

    def __init__(self, staging_dir: Path | None = None) -> None:
        self._owned = staging_dir is None
        self.staging_dir = (
            Path(staging_dir) if staging_dir else Path(tempfile.mkdtemp(prefix="centaur-snapshot-"))
        )
        self.snapshots: dict[str, Snapshot] = {}

    def add(self, name: str, source: Path, **kwargs) -> Snapshot:
        if name in self.snapshots:
            raise SnapshotError(f"duplicate snapshot owner: {name}")
        snap = take_snapshot(source, self.staging_dir, **kwargs)
        self.snapshots[name] = snap
        return snap

    @property
    def spread_seconds(self) -> float:
        """Wall-clock seconds between the earliest and latest snapshot."""
        if len(self.snapshots) < 2:
            return 0.0
        times = [
            datetime.fromisoformat(s.extras.get(key, s.taken_at))
            for s in self.snapshots.values()
            for key in ("started_at", "completed_at")
        ]
        return (max(times) - min(times)).total_seconds()

    def require_join_window(self, seconds: float) -> None:
        """Refuse a join across stores frozen too far apart to be one moment."""
        spread = self.spread_seconds
        if spread > seconds:
            raise SnapshotError(
                f"Stores were frozen {spread:.1f}s apart, beyond the {seconds:.1f}s join "
                "window. A record written between them would appear in one store and not "
                "the other. Re-take the snapshot set."
            )

    def receipt(self) -> dict:
        """The extraction receipt. Deliberately separate from the bundle's own
        identity: a second export of identical content should not have to invent
        a new semantic release just because it was taken at a later instant."""
        self.require_join_window(60.0)
        return {
            "contract": CONTRACT,
            "stores": {name: snap.receipt() for name, snap in self.snapshots.items()},
            "spread_seconds": round(self.spread_seconds, 3),
            "atomic_across_stores": False,
            "join_window_limit_seconds": 60.0,
            "note": (
                "Each store was frozen independently with SQLite's online backup "
                "mechanism. They were not read in one transaction and this receipt "
                "does not claim they were; compare the watermarks before trusting a "
                "join across them."
            ),
        }

    def close(self) -> None:
        if self._owned and self.staging_dir.exists():
            shutil.rmtree(self.staging_dir, ignore_errors=True)

    def __enter__(self) -> SnapshotSet:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
