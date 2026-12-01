"""Append-only, hash-chained campaign source journal. No write-on-read stores."""

import copy
import fcntl
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from ..operations import now
from .imports import canonical, parse
from .sources import digest

TERMINAL = {"completed", "failed", "cancelled", "unknown", "skipped"}
STAGING = re.compile(r"\.pending-campaign-[a-f0-9]{32}-[a-z0-9_]{8}\Z")


class CampaignStore:
    def __init__(self, root):
        self.root = Path(root) if root else None

    def path(self, identifier=None, name=None):
        if self.root is None:
            raise HTTPException(409, "Workspace storage is not configured")
        path = self.root / "benchmark" / "campaigns"
        if identifier is not None:
            if not re.fullmatch(r"[a-f0-9]{32}", identifier):
                raise HTTPException(404, "Campaign not found")
            path /= identifier
        if name:
            path /= name
        if not path.resolve().is_relative_to(self.root.resolve()) or path.is_symlink():
            raise HTTPException(409, "Campaign path escapes this workspace")
        cursor = self.root
        for part in path.relative_to(self.root).parts:
            cursor /= part
            if cursor.is_symlink():
                raise HTTPException(409, "Campaign paths cannot alias another directory")
        return path

    def _read(self, path):
        if not path.exists():
            raise HTTPException(404, "Campaign not found")
        if path.stat().st_size > 32 * 1024 * 1024:
            raise HTTPException(409, "Campaign journal exceeds its bound")
        raw = path.read_bytes()
        previous = "0" * 64
        state = None
        events = []
        try:
            if not raw.endswith(b"\n"):
                raise ValueError("Incomplete journal tail")
            for sequence, line in enumerate(raw.splitlines()):
                event = parse(line)
                sha = event.pop("sha256")
                if (
                    event["sequence"] != sequence
                    or event["previous"] != previous
                    or digest(canonical(event)) != sha
                ):
                    raise ValueError("Journal chain mismatch")
                previous = sha
                if sequence == 0:
                    state = copy.deepcopy(event["payload"])
                else:
                    payload = copy.deepcopy(event["payload"])
                    state.update(payload.get("campaign", {}))
                    if "trial" in payload:
                        state["trials"][payload["trial"]["id"]] = payload["trial"]
                events.append(dict(event, sha256=sha))
            if not state:
                raise ValueError("Empty journal")
            return state, events
        except (ValueError, KeyError, TypeError, RecursionError):
            raise HTTPException(
                409, "Campaign journal integrity failed; dispatch is disabled"
            ) from None

    def read(self, identifier):
        path = self.path(identifier, "events.jsonl")
        if not path.exists():
            raise HTTPException(404, "Campaign not found")
        with path.open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_SH)
            return self._read(path)

    @contextmanager
    def edit(self, identifier):
        path = self.path(identifier, "events.jsonl")
        if not path.exists():
            raise HTTPException(404, "Campaign not found")
        with path.open("ab") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            state, events = self._read(path)

            def append(kind, payload):
                event = dict(
                    sequence=len(events),
                    previous=events[-1]["sha256"],
                    at=now(),
                    kind=kind,
                    payload=payload,
                )
                event["sha256"] = digest(canonical(event))
                line = canonical(event) + b"\n"
                if stream.tell() + len(line) > 32 * 1024 * 1024:
                    raise HTTPException(409, "Campaign journal exceeds its bound")
                stream.write(line)
                stream.flush()
                os.fsync(stream.fileno())
                events.append(event)
                state.update(payload.get("campaign", {}))
                if "trial" in payload:
                    state["trials"][payload["trial"]["id"]] = payload["trial"]

            yield state, append

    @staticmethod
    def _sync_directory(path):
        directory = os.open(path, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _clean_staging(self, parent):
        # Only our reserved, unpublished directories are disposable. Unknown final
        # paths and retained journals are never repaired or removed by freeze.
        stages = [p for p in parent.iterdir() if STAGING.fullmatch(p.name)]
        if len(stages) > 500:
            raise HTTPException(409, "Campaign staging exceeds its bound")
        for stage in stages:
            if stage.is_symlink() or not stage.is_dir():
                raise HTTPException(409, "Campaign staging cannot alias another path")
            entries = list(stage.iterdir())
            if any(p.name != "events.jsonl" or p.is_symlink() or not p.is_file() for p in entries):
                raise HTTPException(409, "Campaign staging contains unrecognized evidence")
            shutil.rmtree(stage)
        if stages:
            self._sync_directory(parent)

    def freeze(self, plan, key):
        identifier = digest(canonical([plan["workspace"], key]))[:32]
        parent = self.path()
        parent.mkdir(parents=True, exist_ok=True)
        self._sync_directory(parent.parent)
        self._sync_directory(parent.parent.parent)
        # Separate writer lock makes atomic freeze/idempotency safe across processes.
        with self.path(name="freeze.lock").open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self._clean_staging(parent)
            path = self.path(identifier)
            if path.exists():
                current, _ = self.read(identifier)
                if current["plan"] != plan:
                    raise HTTPException(409, "Idempotency key is already bound to a different plan")
                self._sync_directory(parent)
                return current
            if sum(p.is_dir() for p in parent.iterdir()) >= 500:
                raise HTTPException(409, "Campaign limit reached")
            trials = {}
            for spec in plan["trials"]:
                trial_id = digest(canonical([identifier, spec]))[:32]
                trials[trial_id] = dict(
                    id=trial_id, spec=spec, status="planned", attempts=[], passes=[]
                )
            state = dict(
                id=identifier,
                contract="khipu/benchmark-campaign/v1",
                plan=plan,
                status="frozen",
                created_at=now(),
                trials=trials,
            )
            event = dict(sequence=0, previous="0" * 64, at=now(), kind="frozen", payload=state)
            event["sha256"] = digest(canonical(event))
            raw = canonical(event) + b"\n"
            if len(raw) > 32 * 1024 * 1024:
                raise HTTPException(409, "Campaign journal exceeds its bound")
            stage = Path(
                tempfile.mkdtemp(dir=parent, prefix=".pending-campaign-" + identifier + "-")
            )
            try:
                with (stage / "events.jsonl").open("xb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                self._sync_directory(stage)
                os.rename(stage, path)
                self._sync_directory(parent)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
            return state

    def list(self, project, failures=None):
        if self.root is None or not self.path().exists():
            return [], 0
        rows, unavailable = [], 0
        paths = sorted(
            p for p in self.path().iterdir() if p.is_dir() and not STAGING.fullmatch(p.name)
        )
        if len(paths) > 500:
            raise HTTPException(409, "Campaign directory exceeds its bound")
        for path in paths:
            try:
                rows.append(project(self.read(path.name)[0]))
            except (HTTPException, OSError):
                unavailable += 1
                if failures is not None:
                    failures.append(
                        {
                            "id": path.name if re.fullmatch(r"[a-f0-9]{32}", path.name) else None,
                            "reason": "Campaign journal missing, unreadable, or failed integrity/workspace validation. Restore its original journal; do not retry uncertain work automatically.",
                        }
                    )
        return rows, unavailable

    def lease(self):
        parent = self.path()
        parent.mkdir(parents=True, exist_ok=True)
        stream = self.path(name="execution.lock").open("ab")
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            stream.close()
            raise HTTPException(409, "A campaign process is still active") from None
        return stream
