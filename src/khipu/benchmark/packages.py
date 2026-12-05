"""Private portable copies and a disposable, content-free archive index."""

import base64
import fcntl
import os
import re
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

from fastapi import HTTPException

from .imports import MAX_BODY, canonical, parse
from .portable import ExportSelection, assemble, replay
from .sources import digest, read_only


class Packages:
    def __init__(self, evaluations):
        self.evaluations = evaluations
        self.root = evaluations.campaigns.store.root
        workspace = evaluations.campaigns.workspace
        self.workspace = {"id": workspace["id"]} if workspace else None

    def path(self, name=None):
        if self.root is None:
            raise HTTPException(409, "Workspace storage is not configured")
        path = Path(self.root) / "benchmark" / "packages"
        if name:
            path /= name
        cursor = Path(self.root)
        for part in path.relative_to(self.root).parts:
            cursor /= part
            if cursor.is_symlink():
                raise HTTPException(409, "Package paths cannot traverse symlinks")
        if not path.resolve().is_relative_to(Path(self.root).resolve()):
            raise HTTPException(409, "Package path escapes workspace")
        return path

    def file(self, identifier):
        if not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise HTTPException(404, "Package not found")
        return self.path(identifier + ".json")

    @contextmanager
    def lock(self):
        self.path().mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.path("writer.lock").open("ab") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def preview_export(self, selection):
        _, report = assemble(self.evaluations, selection)
        return report

    def export(self, request):
        selection = ExportSelection.model_validate(request.model_dump(exclude={"expected"}))
        raw, report = assemble(self.evaluations, selection)
        if report["sha256"] != request.expected:
            raise HTTPException(409, "Export sources changed; preview again")
        return self.save(raw, "local_export", report)

    def preview_import(self, raw):
        report = replay(raw)["report"]
        return dict(report, expected=digest(raw))

    def import_copy(self, raw, expected):
        if digest(raw) != expected:
            raise HTTPException(409, "Import bytes changed; preview again")
        return self.save(raw, "imported_copy", replay(raw)["report"])

    def save(self, raw, origin, report):
        identifier = digest(raw)
        with self.lock():
            dest = self.file(identifier)
            if dest.exists():
                current = self.read(identifier)
                if current["raw"] != raw:
                    raise HTTPException(409, "Package identity conflict")
                return self.summary(current)
            paths = list(self.path().glob("*.json"))
            if (
                len(paths) >= 100
                or sum(p.stat().st_size for p in paths) + len(raw) * 4 // 3 > 512 * 1024 * 1024
            ):
                raise HTTPException(409, "Archive limit reached; remove an existing local copy")
            value = {
                "contract": "khipu/eval-archive/v1",
                "id": identifier,
                "workspace": self.workspace,
                "origin": origin,
                "package_sha256": report["sha256"],
                "counts": report["counts"],
                "campaigns": report["campaigns"],
                "raw_base64": base64.b64encode(raw).decode(),
            }
            value["sha256"] = digest(canonical(value))
            fd, pending = tempfile.mkstemp(dir=self.path(), prefix=".pending-")
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(canonical(value))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(pending, dest)
                directory = os.open(self.path(), os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.exists(pending):
                    os.unlink(pending)
        return self.summary(self.read(identifier))

    def read(self, identifier):
        path = self.file(identifier)
        if not path.is_file():
            raise HTTPException(404, "Package not found")
        try:
            if path.stat().st_size > MAX_BODY * 4 // 3 + 65536:
                raise ValueError()
            value = parse(path.read_bytes())
            sha = value.pop("sha256")
            if (
                value["id"] != identifier
                or value["workspace"] != self.workspace
                or value["contract"] != "khipu/eval-archive/v1"
                or value["origin"] not in {"local_export", "imported_copy"}
                or digest(canonical(value)) != sha
            ):
                raise ValueError()
            raw = base64.b64decode(value.pop("raw_base64"), validate=True)
            if len(raw) > MAX_BODY or digest(raw) != identifier:
                raise ValueError()
            return dict(value, raw=raw)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise HTTPException(409, "Archive integrity or workspace check failed") from None

    @staticmethod
    def summary(value):
        return {k: value[k] for k in ("id", "origin", "package_sha256", "counts", "campaigns")}

    def listing(self):
        if self.root is None or not self.path().exists():
            return {"packages": [], "unavailable": 0}
        paths = sorted(self.path().glob("*.json"))
        if len(paths) > 100 or sum(p.stat().st_size for p in paths) > 512 * 1024 * 1024:
            raise HTTPException(409, "Archive listing exceeds bound")
        rows, unavailable = [], 0
        for p in paths:
            try:
                rows.append(self.summary(self.read(p.stem)))
            except (HTTPException, OSError):
                unavailable += 1
        return {"packages": rows, "unavailable": unavailable}

    def verified(self, identifier):
        value = self.read(identifier)
        result = replay(value["raw"])
        if value["origin"] == "local_export":
            # Revoked/removed or edited native evidence invalidates retained exports too.
            current, _ = assemble(
                self.evaluations,
                ExportSelection.model_validate(result["package"]["selection"]),
                origin=result["package"],
            )
            if current != value["raw"]:
                raise HTTPException(409, "Local source changed; retained export is unavailable")
        return value, result

    def detail(self, identifier):
        value, result = self.verified(identifier)
        return {
            **self.summary(value),
            **result["report"],
            "archived": True,
            "runnable": False,
            "source_rechecked": value["origin"] == "local_export",
            "files": [
                {"name": a["name"], "sha256": a["sha256"]} for a in result["package"]["artifacts"]
            ],
        }

    def artifact(self, identifier, name):
        _, result = self.verified(identifier)
        artifact = next((a for a in result["package"]["artifacts"] if a["name"] == name), None)
        if artifact is None:
            raise HTTPException(404, "Package artifact not found")
        raw = base64.b64decode(artifact["content_base64"], validate=True)
        return {
            "name": name,
            "sha256": artifact["sha256"],
            "bytes": len(raw),
            "text": raw.decode("utf-8") if not name.endswith(".wav") else None,
            "audio_note": "Audio bytes retained in the package; no automatic playback"
            if name.endswith(".wav")
            else None,
        }

    def download(self, identifier):
        return self.verified(identifier)[0]["raw"]

    def forget(self, identifier):
        # Verify identity/path but permit removal of corrupt copies as well.
        path = self.file(identifier)
        with self.lock():
            path.unlink(missing_ok=True)
            self.path("index.sqlite3").unlink(missing_ok=True)
        return {"status": "removed", "id": identifier, "external_copies_erased": False}

    def rebuild(self):
        with self.lock():
            listing = self.listing()
            rows = listing["packages"]
            sha = digest(canonical(rows))
            fd, pending = tempfile.mkstemp(dir=self.path(), prefix=".index-")
            os.close(fd)
            try:
                with closing(sqlite3.connect(pending)) as db, db:
                    db.execute("CREATE TABLE entries(id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                    db.executemany(
                        "INSERT INTO entries VALUES (?,?)",
                        [(r["id"], canonical(r).decode()) for r in rows],
                    )
                    db.commit()
                os.replace(pending, self.path("index.sqlite3"))
            finally:
                if os.path.exists(pending):
                    os.unlink(pending)
            return {
                "entries": len(rows),
                "unavailable": listing["unavailable"],
                "sha256": sha,
                "scope": "Locators only; scores are recomputed from source packages on open",
            }

    def index_status(self):
        # Browsing must not scan archive payloads or trust cached permissions.
        if self.root is None or not self.path("index.sqlite3").exists():
            return {"state": "missing"}
        return {
            "state": "unchecked",
            "scope": "Index not verified during paging; rebuild explicitly",
        }

    def index(self):
        if self.root is None or not self.path("index.sqlite3").is_file():
            return {"state": "missing"}
        try:
            db = read_only(self.path("index.sqlite3"))
            try:
                rows = [
                    parse(r[0])
                    for r in db.execute("SELECT payload FROM entries ORDER BY id LIMIT 101")
                ]
            finally:
                db.close()
            current = self.listing()["packages"]
            return {
                "state": "current" if rows == current else "stale",
                "entries": len(rows),
                "sha256": digest(canonical(rows)),
            }
        except (ValueError, sqlite3.Error, OSError):
            return {"state": "unavailable"}
