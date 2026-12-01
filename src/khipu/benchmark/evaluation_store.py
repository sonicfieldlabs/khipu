"""Bounded immutable evaluator artifacts. Reads never create storage."""

import fcntl
import os
import re
import tempfile
from pathlib import Path

from fastapi import HTTPException

from ..operations import now
from .identity import same_workspace, workspace_id
from .imports import canonical, parse
from .sources import digest

KINDS = {
    "references",
    "evaluations",
    "reviews",
    "comparisons",
    "audio_assets",
    "audio_publications",
    "datasets",
    "observations",
    "studies",
    "study_runs",
    "study_preparations",
    "study_comparisons",
    "owner_operations",
    "provisions",
}


class EvaluationStore:
    def __init__(self, root, workspace):
        self.root = Path(root) if root else None
        self.workspace = workspace

    def path(self, kind, identifier=None):
        if self.root is None:
            raise HTTPException(409, "Workspace storage is not configured")
        if kind not in KINDS or (identifier and not re.fullmatch(r"[a-f0-9]{32}", identifier)):
            raise HTTPException(404, "Evaluator artifact not found")
        path = self.root / "benchmark" / "evaluation" / kind
        if identifier:
            path /= identifier + ".json"
        cursor = self.root
        for part in path.relative_to(self.root).parts:
            cursor /= part
            if cursor.is_symlink():
                raise HTTPException(409, "Evaluator paths cannot alias another directory")
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise HTTPException(409, "Evaluator path escapes workspace")
        return path

    def read(self, kind, identifier):
        p = self.path(kind, identifier)
        if not p.is_file():
            raise HTTPException(404, "Evaluator artifact not found")
        if p.stat().st_size > 2 * 1024 * 1024:
            raise HTTPException(409, "Evaluator artifact exceeds bound")
        try:
            v = parse(p.read_bytes())
            sha = v.pop("sha256")
            if digest(canonical(v)) != sha or v["id"] != identifier:
                raise ValueError()
            if not same_workspace(v["workspace"], self.workspace):
                raise ValueError()
            return dict(v, sha256=sha)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise HTTPException(409, "Evaluator artifact integrity or workspace mismatch") from None

    def list(self, kind):
        rows, failures = self.scan(kind)
        return rows, len(failures)

    def scan(self, kind):
        if self.root is None or not self.path(kind).exists():
            return [], []
        paths = sorted(self.path(kind).glob("*.json"))
        if len(paths) > 2000:
            raise HTTPException(409, "Evaluator store exceeds bound")
        rows, failures, size = [], [], 0
        for index, p in enumerate(paths):
            try:
                size += p.stat().st_size
                if size > 32 * 1024 * 1024:
                    failures.extend(
                        {
                            "id": q.stem if re.fullmatch(r"[a-f0-9]{32}", q.stem) else None,
                            "reason": "Collection read limit reached; remaining artifacts were not verified.",
                        }
                        for q in paths[index:]
                    )
                    break
                rows.append(self.read(kind, p.stem))
            except (HTTPException, OSError):
                failures.append(
                    {
                        "id": p.stem if re.fullmatch(r"[a-f0-9]{32}", p.stem) else None,
                        "reason": "Artifact missing, unreadable, or failed integrity/workspace validation.",
                    }
                )
        return rows, failures

    def save(self, kind, body, key):
        identifier = digest(canonical([workspace_id(self.workspace), kind, key]))[:32]
        parent = self.path(kind)
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lockpath = parent / "writer.lock"
        if lockpath.is_symlink():
            raise HTTPException(409, "Evaluator lock cannot be a symlink")
        with lockpath.open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            legacy_id = digest(canonical([self.workspace, kind, key]))[:32]
            if self.path(kind, legacy_id).exists():
                prior = self.read(kind, legacy_id)
                if prior["body"] != body:
                    raise HTTPException(409, "Idempotency key belongs to another artifact")
                return prior
            dest = self.path(kind, identifier)
            if dest.exists():
                prior = self.read(kind, identifier)
                if prior["body"] != body:
                    raise HTTPException(409, "Idempotency key belongs to another artifact")
                return prior
            if len(list(parent.glob("*.json"))) >= 2000:
                raise HTTPException(409, "Evaluator artifact limit reached")
            value = dict(id=identifier, workspace=self.workspace, created_at=now(), body=body)
            value["sha256"] = digest(canonical(value))
            raw = canonical(value)
            if len(raw) > 2 * 1024 * 1024:
                raise HTTPException(413, "Evaluator artifact exceeds bound")
            fd, name = tempfile.mkstemp(dir=parent, prefix=".pending-")
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, dest)
                directory = os.open(parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            return value
