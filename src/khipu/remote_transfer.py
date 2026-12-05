"""Explicit read-only remote transfer, separate from every loopback owner route.

No server, job proxy or background synchronization is mounted by Khipu. The
operator supplies a named HTTPS peer, mTLS credentials and exact artifact grants
to this local callable. Bytes are verified staging copies, never owner memory.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import sqlite3
import ssl
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_BYTES = 32 * 1024**2


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Artifact(Strict):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=1, le=MAX_BYTES)
    permission_ref: str = Field(min_length=1, max_length=256)
    audience: Literal["private-local-copy"]


class Snapshot(Strict):
    contract: Literal["khipu/remote-transfer/v1"]
    producer_id: str = Field(pattern=r"^[A-Za-z0-9:_-]{1,128}$")
    workspace_id: str = Field(pattern=r"^[A-Za-z0-9:_-]{1,128}$")
    generation: int = Field(ge=1, le=2**63 - 1)
    sequence: int = Field(ge=0, le=2**63 - 1)
    expires_at: float = Field(gt=0)
    artifacts: list[Artifact] = Field(max_length=8)


class Peer(Strict):
    origin: str = Field(max_length=2048)
    producer_id: str = Field(pattern=r"^[A-Za-z0-9:_-]{1,128}$")
    workspace_id: str = Field(pattern=r"^[A-Za-z0-9:_-]{1,128}$")
    generation: int = Field(ge=1)
    grants: list[Artifact] = Field(max_length=8)

    @model_validator(mode="after")
    def approved(self):
        p = urlsplit(self.origin)
        if (
            p.scheme != "https"
            or not p.hostname
            or p.username
            or p.password
            or p.path not in {"", "/"}
            or p.query
            or p.fragment
            or any(ord(c) < 33 for c in self.origin)
            or "\\" in self.origin
        ):
            raise ValueError("Remote peer requires an explicit HTTPS origin without credentials")
        if p.port is not None and not 1 <= p.port <= 65535:
            raise ValueError("Remote peer port is invalid")
        if (
            len({a.sha256 for a in self.grants}) != len(self.grants)
            or sum(a.bytes for a in self.grants) > MAX_BYTES
        ):
            raise ValueError("Remote grants are duplicate or exceed the aggregate byte budget")
        return self


class MutualTLS:
    def __init__(self, peer: Peer, *, ca: Path, certificate: Path, key: Path):
        self.peer = peer
        self.context = ssl.create_default_context(cafile=str(ca))
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(str(certificate), str(key))
        # CERT_REQUIRED and hostname verification stay enabled.

    def read(self, path: str, limit: int, cancel: threading.Event):
        if path != "/bridge/v1/snapshot" and not (
            path.startswith("/bridge/v1/artifacts/")
            and len(path) == len("/bridge/v1/artifacts/") + 64
            and all(c in "0123456789abcdef" for c in path.rsplit("/", 1)[1])
        ):
            raise ValueError("Remote operation is not allowlisted")
        if cancel.is_set():
            raise InterruptedError("Remote transfer cancelled")
        p = urlsplit(self.peer.origin)
        connection = http.client.HTTPSConnection(
            p.hostname, p.port or 443, context=self.context, timeout=5
        )
        started = time.monotonic()
        try:
            connection.request("GET", path, headers={"Accept-Encoding": "identity"})
            response = connection.getresponse()
            if (
                response.status != 200
                or response.getheader("Content-Encoding", "identity") != "identity"
            ):
                raise ValueError("Remote response refused; redirects are never followed")
            declared = response.getheader("Content-Length")
            if declared is not None and int(declared) > limit:
                raise ValueError("Remote response exceeds byte budget")
            chunks, size = [], 0
            while True:
                if cancel.is_set():
                    raise InterruptedError("Remote transfer cancelled")
                if time.monotonic() - started > 15:
                    raise TimeoutError("Remote transfer timed out")
                chunk = response.read(min(65536, limit - size + 1))
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError("Remote response exceeds byte budget")
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            connection.close()


def transfer(
    peer: Peer, transport: MutualTLS, directory: Path, cancel: threading.Event, *, now=None
):
    """Replay-safe metadata admission and content-addressed, resumable local copies."""
    current = time.time() if now is None else now
    if transport.peer != peer:
        raise ValueError("Transport peer differs from the approved binding")
    raw = transport.read("/bridge/v1/snapshot", 64 * 1024, cancel)
    if len(raw) > 64 * 1024:
        raise ValueError("Remote snapshot exceeds bounds")
    snapshot = Snapshot.model_validate_json(raw)
    if (snapshot.producer_id, snapshot.workspace_id, snapshot.generation) != (
        peer.producer_id,
        peer.workspace_id,
        peer.generation,
    ):
        raise ValueError("Remote owner identity changed")
    if not current < snapshot.expires_at <= current + 60:
        raise ValueError("Remote snapshot expired or exceeds the lease")
    grants = {a.sha256: a for a in peer.grants}
    if len({a.sha256 for a in snapshot.artifacts}) != len(snapshot.artifacts) or any(
        grants.get(a.sha256) != a for a in snapshot.artifacts
    ):
        raise ValueError("Remote transfer lacks an exact local grant")
    directory = Path(directory).absolute()
    from .export_safety import checked_directory, open_regular

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    checked_directory(directory)
    if directory.stat().st_mode & 0o077:
        raise ValueError("Private remote copies require an owner-only directory")
    if any(p.is_symlink() for p in directory.iterdir()):
        raise ValueError("Remote copy directory cannot contain symlinks")
    retained = [
        p
        for p in directory.iterdir()
        if len(p.name) == 64 and all(c in "0123456789abcdef" for c in p.name)
    ]
    new = [a for a in snapshot.artifacts if not (directory / a.sha256).exists()]
    if (
        len(retained) + len(new) > 64
        or sum(p.stat().st_size for p in retained) + sum(a.bytes for a in new) > 128 * 1024**2
    ):
        raise ValueError("Remote copy storage capacity exceeded")
    digest = hashlib.sha256(raw).hexdigest()
    binding = hashlib.sha256(
        json.dumps([peer.origin, peer.producer_id, peer.workspace_id, peer.generation]).encode()
    ).hexdigest()
    import fcntl

    lock_fd = os.open(directory / ".transfer.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ledger = directory / "transfers.sqlite3"
        if ledger.is_symlink():
            raise ValueError("Transfer ledger cannot be a symlink")
        ledger_fd = os.open(ledger, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(ledger_fd)
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS peers (binding TEXT PRIMARY KEY, sequence INTEGER, digest TEXT, state TEXT)"
            )
            previous = db.execute(
                "SELECT sequence,digest,state FROM peers WHERE binding=?", (binding,)
            ).fetchone()
            if previous and (
                snapshot.sequence < previous[0]
                or (snapshot.sequence == previous[0] and digest != previous[1])
            ):
                raise ValueError("Remote replay rollback or equivocation")
            if not previous and db.execute("SELECT count(*) FROM peers").fetchone()[0] >= 64:
                raise ValueError("Remote peer ledger capacity exceeded")
            db.execute(
                "INSERT OR REPLACE INTO peers VALUES (?,?,?,?)",
                (binding, snapshot.sequence, digest, "pending"),
            )
            db.commit()
            copied = []
            for artifact in snapshot.artifacts:
                if cancel.is_set() or time.time() >= snapshot.expires_at and now is None:
                    raise InterruptedError("Remote transfer cancelled or lease expired")
                destination = directory / artifact.sha256
                if destination.exists() or destination.is_symlink():
                    with open_regular(destination) as stream:
                        data = stream.read(artifact.bytes + 1)
                else:
                    data = transport.read(
                        "/bridge/v1/artifacts/" + artifact.sha256, artifact.bytes, cancel
                    )
                if (
                    len(data) != artifact.bytes
                    or hashlib.sha256(data).hexdigest() != artifact.sha256
                ):
                    raise ValueError("Remote artifact bytes differ from the grant")
                if cancel.is_set() or (now is None and time.time() >= snapshot.expires_at):
                    raise InterruptedError("Remote transfer cancelled")
                with tempfile.NamedTemporaryFile(
                    dir=directory, prefix=".pending-", delete=False
                ) as staged:
                    staging = Path(staged.name)
                    staged.write(data)
                    staged.flush()
                    os.fsync(staged.fileno())
                try:
                    if not destination.exists():
                        os.link(staging, destination)
                finally:
                    staging.unlink(missing_ok=True)
                copied.append(artifact.sha256)
            db.execute("UPDATE peers SET state='complete' WHERE binding=?", (binding,))
            db.commit()
            return dict(
                contract="khipu/remote-transfer-receipt/v1",
                sequence=snapshot.sequence,
                artifacts=copied,
                state="complete",
                canonical_import=False,
                execution_authority=False,
                replay=previous is not None and previous[0] == snapshot.sequence,
            )
    finally:
        os.close(lock_fd)
