"""Pools: named sets of folders Khipu may listen to, kept per workspace (``khipu/pool/v1``).

A pool names folders inside the roots Khipu allows. Reading a folder is the folder index's own
scan, with its limits; the pool keeps what the last read found (its files, their seconds, what was
skipped) and the membership of that read, so a file that left the folder leaves the pool while the
index keeps its content-addressed entry for plans that named it. The pool ``remote`` is in every
workspace and lists the operator's arrivals. When a file of a pool is heard, this workspace counts
it, so a page can say when each was last heard and how often.

A folder's path is local: it is shown on the owner's pages and never leaves the computer.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

CONTRACT = "khipu/pool/v1"
REMOTE = "remote"
POOL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,46}[a-z0-9]$")
FILE_REF = re.compile(r"^(?:folder:[a-f0-9]{64}|arrival:[A-Za-z0-9_-]{1,64})$")
MAX_POOLS = 64
MAX_FOLDERS = 32
LOG_AUDIO = ("audio", "accounts_only", "nothing")
_lock = threading.RLock()


class PoolError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class FolderChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1024)
    enabled: bool = True
    log_audio: Literal["audio", "accounts_only", "nothing"] = "accounts_only"


class PoolChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    folders: list[FolderChange] | None = Field(default=None, max_length=MAX_FOLDERS)


class PoolBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: PoolChanges
    expected_revision: int = Field(ge=0)


def _path() -> Path:
    from .state_paths import station_path

    path = station_path("pools.sqlite3")
    if path is None:
        raise PoolError(503, "Configure local storage for pools")
    return path


@contextmanager
def _db():
    from .sqlite_util import transaction

    path = _path()
    with transaction(path, timeout=10) as db:
        db.execute("CREATE TABLE IF NOT EXISTS pools (id TEXT PRIMARY KEY, payload TEXT)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS members "
            "(folder TEXT, position INTEGER, file TEXT, PRIMARY KEY (folder, position))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS heard "
            "(ref TEXT PRIMARY KEY, times INTEGER, last_at TEXT, last_record TEXT)"
        )
        yield db
    try:
        path.chmod(0o600)
    except OSError:
        pass


def folder_id(path: Path) -> str:
    """The folder index's own identity for a directory."""
    import hashlib

    return hashlib.sha256(str(path).encode()).hexdigest()


def _checked_directory(raw: str) -> Path:
    from .folders import checked

    try:
        path = checked(raw)
    except (ValueError, OSError) as exc:
        raise PoolError(422, f"{raw}: {exc}"[:300]) from exc
    if not path.is_dir():
        raise PoolError(422, f"{raw}: choose a sound directory"[:300])
    return path


def _rows(db) -> list[dict]:
    return [json.loads(raw) for (raw,) in db.execute("SELECT payload FROM pools ORDER BY id")]


def _get(db, identifier: str) -> dict | None:
    row = db.execute("SELECT payload FROM pools WHERE id=?", (identifier,)).fetchone()
    return json.loads(row[0]) if row else None


def remote_pool() -> dict:
    """The pool ``remote``: the operator's arrivals, with the store's meter and retention."""
    from .arrivals import ArrivalError, store

    try:
        arrivals = store()
    except ArrivalError as exc:
        return dict(contract=CONTRACT, id=REMOTE, name="Remote", revision=0, folders=[],
                    builtin=True, available=False, reason=exc.detail)  # fmt: skip
    counts = arrivals.counts()
    return dict(
        contract=CONTRACT, id=REMOTE, name="Remote", revision=0, folders=[], builtin=True,
        available=True,
        files=sum(n for state, n in counts.items() if state not in {"dismissed", "expired"}),
        store=dict(bytes_used=arrivals.used(), bytes_limit=arrivals.limit),
        retention=arrivals.retention(),
    )  # fmt: skip


def list_pools() -> dict:
    with _lock, _db() as db:
        pools = _rows(db)
    return dict(contract=CONTRACT, pools=[remote_pool(), *pools])


def get_pool(identifier: str) -> dict:
    if identifier == REMOTE:
        return remote_pool()
    with _lock, _db() as db:
        value = _get(db, identifier)
    if value is None:
        raise PoolError(404, "No pool has that id")
    return value


def save_pool(identifier: str, changes: PoolChanges, expected_revision: int) -> dict:
    if identifier == REMOTE:
        raise PoolError(409, "The pool remote is built in; its sounds are the arrivals")
    if not POOL_ID.fullmatch(identifier):
        raise PoolError(422, "A pool id is 2 to 48 lowercase letters, digits or hyphens")
    folders = None
    if changes.folders is not None:
        folders = []
        for change in changes.folders:
            path = _checked_directory(change.path)
            folders.append((folder_id(path), path, change))
        if len({f[0] for f in folders}) != len(folders):
            raise PoolError(422, "A folder is named twice")
    with _lock, _db() as db:
        current = _get(db, identifier)
        revision = current["revision"] if current else 0
        if expected_revision != revision:
            raise PoolError(409, "The pool changed since it was read; reload it")
        if current is None:
            if db.execute("SELECT count(*) FROM pools").fetchone()[0] >= MAX_POOLS:
                raise PoolError(409, f"A workspace holds {MAX_POOLS} pools at most")
            current = dict(contract=CONTRACT, id=identifier, name=changes.name or identifier,
                           revision=0, folders=[])  # fmt: skip
        value = deepcopy(current)
        if changes.name is not None:
            value["name"] = changes.name
        if folders is not None:
            known = {f["id"]: f for f in current["folders"]}
            value["folders"] = [
                {
                    **(known.get(ident) or dict(read_at=None, files=0, seconds=0.0, skipped=0)),
                    "id": ident,
                    "path": str(path),
                    "enabled": change.enabled,
                    "log_audio": change.log_audio,
                }
                for ident, path, change in folders
            ]
        value["revision"] = revision + 1
        db.execute("INSERT OR REPLACE INTO pools VALUES (?, ?)", (identifier, json.dumps(value)))
    return value


def delete_pool(identifier: str) -> dict:
    if identifier == REMOTE:
        raise PoolError(409, "The pool remote is built in and cannot be removed")
    with _lock, _db() as db:
        if _get(db, identifier) is None:
            raise PoolError(404, "No pool has that id")
        db.execute("DELETE FROM pools WHERE id=?", (identifier,))
        used = {f["id"] for pool in _rows(db) for f in pool["folders"]}
        for (folder,) in db.execute("SELECT DISTINCT folder FROM members").fetchall():
            if folder not in used:
                db.execute("DELETE FROM members WHERE folder=?", (folder,))
    return dict(removed=identifier)


def read_folder(identifier: str, folder: str) -> dict:
    """Read one folder of a pool again with the folder index's scan, and keep what it found."""
    from .folders import refresh

    pool = get_pool(identifier)
    entry = next((f for f in pool.get("folders") or [] if f["id"] == folder), None)
    if entry is None:
        raise PoolError(404, "That folder is not in this pool")
    try:
        scanned = refresh(entry["path"])
    except HTTPException:
        raise
    except (ValueError, OSError) as exc:
        raise PoolError(422, str(exc)[:300]) from exc
    found = dict(
        read_at=now(),
        files=len(scanned["files"]),
        seconds=round(sum(float(f["duration"]) for f in scanned["files"]), 3),
        skipped=int(scanned["skipped"]),
    )
    with _lock, _db() as db:
        db.execute("DELETE FROM members WHERE folder=?", (folder,))
        db.executemany(
            "INSERT INTO members VALUES (?, ?, ?)",
            [(folder, i, file) for i, file in enumerate(scanned["membership"])],
        )
        # Every pool that names this folder sees the same read.
        for value in _rows(db):
            changed = False
            for item in value["folders"]:
                if item["id"] == folder:
                    item.update(found)
                    changed = True
            if changed:
                db.execute(
                    "UPDATE pools SET payload=? WHERE id=?", (json.dumps(value), value["id"])
                )
    return dict(pool=identifier, folder=folder, **found)


def _heard(db, refs: list[str]) -> dict[str, dict]:
    if not refs:
        return {}
    marks = ",".join("?" * len(refs))
    return {
        ref: dict(times=times, last_at=last_at)
        for ref, times, last_at in db.execute(
            f"SELECT ref, times, last_at FROM heard WHERE ref IN ({marks})", refs
        )
    }


def files(identifier: str, *, folder: str | None = None, limit: int = 100, cursor: int = 0) -> dict:
    """The files of a pool (or of one folder of it), with when each was last heard here."""
    if identifier == REMOTE:
        return _remote_files(limit=limit, cursor=cursor)
    from .folders import entry

    pool = get_pool(identifier)
    folders = [f for f in pool["folders"] if folder in (None, f["id"])]
    if folder is not None and not folders:
        raise PoolError(404, "That folder is not in this pool")
    with _lock, _db() as db:
        members = []
        for item in folders:
            members.extend(
                (item, file)
                for (file,) in db.execute(
                    "SELECT file FROM members WHERE folder=? ORDER BY position", (item["id"],)
                )
            )
        page = members[cursor : cursor + limit]
        heard = _heard(db, ["folder:" + file for _item, file in page])
    rows = []
    for item, file in page:
        try:
            indexed = entry(file)
        except ValueError:
            continue
        ref = "folder:" + file
        rows.append(
            dict(
                ref=ref, name=indexed["name"], folder=item["id"], enabled=item["enabled"],
                duration=indexed["duration"], sample_rate=indexed["sample_rate"],
                bytes=indexed["size"], sha256=indexed["sha256"],
                heard=heard.get(ref, dict(times=0, last_at=None)),
            )
        )  # fmt: skip
    following = cursor + limit if cursor + limit < len(members) else None
    return dict(pool=identifier, files=rows, total=len(members), next_cursor=following)


_ACTIVE_ARRIVAL_STATES = frozenset({"received", "queued", "listening", "heard", "failed"})


def _remote_files(*, limit: int, cursor: int) -> dict:
    from .arrivals import ArrivalError, store

    limit = max(1, min(200, int(limit)))
    cursor = max(0, int(cursor))
    try:
        listing = store().list(limit=limit, offset=cursor, states=set(_ACTIVE_ARRIVAL_STATES))
    except ArrivalError as exc:
        raise PoolError(exc.status, exc.detail) from exc
    page = [a for a in listing["arrivals"] if a.get("state") not in {"dismissed", "expired"}]
    with _lock, _db() as db:
        heard = _heard(db, ["arrival:" + a["id"] for a in page])
    rows = [
        dict(
            ref="arrival:" + a["id"], name=a.get("name"), state=a.get("state"),
            duration=(a.get("measured") or {}).get("duration_seconds"), bytes=a.get("size_bytes"),
            sha256=a.get("sha256"), received_at=a.get("received_at"),
            heard=heard.get("arrival:" + a["id"], dict(times=0, last_at=None)),
        )
        for a in page
    ]  # fmt: skip
    more = bool(listing.get("has_more")) and bool(rows)
    total = None if more else cursor + len(rows)
    return dict(
        pool=REMOTE,
        files=rows,
        total=total,
        next_cursor=cursor + len(rows) if more else None,
    )


LOG_AUDIO_ORDER = ("nothing", "accounts_only", "audio")


def folder_rule(ref: str) -> str:
    """What a pool's folder lets travel of one of its files (``log_audio``). A file in several
    folders takes the narrowest rule; a file in none, or an unreadable store, is ``nothing``."""
    if not isinstance(ref, str) or not ref.startswith("folder:") or not FILE_REF.fullmatch(ref):
        return "nothing"
    try:
        with _lock, _db() as db:
            folders = {
                f for (f,) in db.execute("SELECT folder FROM members WHERE file=?", (ref[7:],))
            }
            rules = [
                item.get("log_audio", "accounts_only")
                for pool in _rows(db)
                for item in pool.get("folders") or []
                if item.get("id") in folders
            ]
    except (OSError, sqlite3.Error, ValueError):
        return "nothing"
    rules = [r for r in rules if r in LOG_AUDIO_ORDER]
    return min(rules, key=LOG_AUDIO_ORDER.index) if rules else "nothing"


def note_heard(ref: str, record_id: str | None) -> None:
    """Count one listening of a pool's file in this workspace. Never fails a listening."""
    if not isinstance(ref, str) or not FILE_REF.fullmatch(ref):
        return
    try:
        with _lock, _db() as db:
            db.execute(
                "INSERT INTO heard VALUES (?, 1, ?, ?) ON CONFLICT(ref) DO UPDATE SET "
                "times=times+1, last_at=excluded.last_at, last_record=excluded.last_record",
                (ref, now(), record_id),
            )
    except (PoolError, sqlite3.Error, OSError):
        pass


def build_router() -> APIRouter:
    from .operation_policy import agent_of

    router = APIRouter(prefix="/api/owner/pools")

    def refusing(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except PoolError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    def owner_only(request: Request):
        if agent_of(request):
            raise HTTPException(403, "Pools are the owner's to change; an agent may read them")

    @router.get("")
    def listing():
        return refusing(list_pools)

    @router.get("/{identifier}/files")
    def pool_files(
        identifier: str,
        folder: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
        limit: int = Query(100, ge=1, le=200),
        cursor: int = Query(0, ge=0, le=100000),
    ):
        return refusing(files, identifier, folder=folder, limit=limit, cursor=cursor)

    @router.put("/{identifier}")
    async def save(identifier: str, request: Request):
        import asyncio

        owner_only(request)
        raw = await request.body()
        if len(raw) > 64 * 1024:
            raise HTTPException(413, "A pool change holds 64 KiB at most")
        try:
            body = PoolBody.model_validate_json(raw)
        except ValidationError as exc:
            error = exc.errors()[0]
            where = ".".join(str(p) for p in error["loc"])
            raise HTTPException(422, f"{where}: {error['msg']}"[:300]) from exc
        return await asyncio.to_thread(
            refusing, save_pool, identifier, body.changes, body.expected_revision
        )

    @router.post("/{identifier}/folders/{folder}/read")
    def read(identifier: str, folder: str, request: Request):
        owner_only(request)
        if not re.fullmatch(r"[a-f0-9]{64}", folder):
            raise HTTPException(422, "A folder id is the folder index's digest")
        return refusing(read_folder, identifier, folder)

    @router.delete("/{identifier}")
    def remove(identifier: str, request: Request):
        owner_only(request)
        return refusing(delete_pool, identifier)

    return router
