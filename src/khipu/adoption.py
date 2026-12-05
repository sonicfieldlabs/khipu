"""Read-only inventory and source-preserving staged workspace adoption."""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .workspace import WorkspaceRegistry, _atomic_json, _read_json

INVENTORY_CONTRACT = "centaur/adoption-inventory/v1"
RECEIPT_CONTRACT = "centaur/adoption-receipt/v1"
ROLES = {
    "akousmata",
    "oida",
    "oida_audio",
    "oida_capture",
    "germ",
    "station",
    "station_control",
    "station_situated",
    "station_history",
    "station_monitoring",
    "station_discovery",
    "station_signals",
    "legacy",
}


def _files(root: Path, limit: int = 200_000):
    if root.is_file():
        if root.is_symlink():
            raise ValueError(f"symlink is not adoptable: {root.name}")
        yield root
        return
    count = 0
    for base, dirs, names in os.walk(root, followlinks=False):
        symlinked = [d for d in dirs if (Path(base) / d).is_symlink()]
        if symlinked:
            raise ValueError(f"symlink is not adoptable: {sorted(symlinked)[0]}")
        dirs[:] = sorted(dirs)
        for name in sorted(names):
            path = Path(base) / name
            if path.is_symlink():
                raise ValueError(f"symlink is not adoptable: {path.name}")
            count += 1
            if count > limit:
                raise ValueError("source inventory exceeds 200000 files")
            yield path


def tree_digest(root: Path) -> tuple[str, int, int]:
    digest = hashlib.sha256()
    files = bytes_total = 0
    if not root.exists():
        return digest.hexdigest(), 0, 0
    for path in _files(root):
        relative = path.relative_to(root).as_posix().encode()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
                bytes_total += len(chunk)
        files += 1
    return digest.hexdigest(), files, bytes_total


def _sqlite_snapshot(source: Path, destination: Path | None = None) -> None:
    """Read a SQLite database, including a committed WAL, without opening the source."""
    with tempfile.TemporaryDirectory(prefix="centaur-sqlite-") as temporary:
        local = Path(temporary) / source.name
        shutil.copyfile(source, local)
        wal = Path(f"{source}-wal")
        if wal.exists():
            shutil.copyfile(wal, Path(f"{local}-wal"))
        local.chmod(0o600)
        staged = sqlite3.connect(local, timeout=5)
        try:
            if staged.execute("pragma integrity_check(1)").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("SQLite snapshot failed integrity check")
            if destination is not None:
                destination.parent.mkdir(parents=True, exist_ok=True)
                output = sqlite3.connect(destination)
                try:
                    staged.backup(output)
                finally:
                    output.close()
        finally:
            staged.close()


def inspect_inventory(path: Path) -> dict[str, Any]:
    value = _read_json(path)
    if not isinstance(value, dict) or value.get("contract") != INVENTORY_CONTRACT:
        raise ValueError("unsupported adoption inventory")
    sources = value.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("inventory must contain sources")
    report = []
    seen: set[Path] = set()
    for source in sources:
        if not isinstance(source, dict) or source.get("role") not in ROLES:
            raise ValueError("invalid inventory source role")
        root = Path(str(source.get("path", ""))).expanduser()
        if not root.is_absolute() or not root.exists():
            raise ValueError("inventory sources must be existing absolute paths")
        if root.is_symlink():
            raise ValueError("inventory source may not be a symlink")
        root = root.resolve()
        if any(
            root == other or root.is_relative_to(other) or other.is_relative_to(root)
            for other in seen
        ):
            raise ValueError("duplicate or overlapping inventory source")
        seen.add(root)
        before, file_count, byte_count = tree_digest(root)
        sqlite_files, sqlite_states, uri_refs = [], {}, 0
        for candidate in _files(root):
            relative_name = (
                candidate.name if root.is_file() else candidate.relative_to(root).as_posix()
            )
            if candidate.suffix in {".sqlite", ".sqlite3", ".db"}:
                sqlite_files.append(relative_name)
                try:
                    _sqlite_snapshot(candidate)
                    sqlite_states[relative_name] = "ok"
                except sqlite3.Error:
                    sqlite_states[relative_name] = "unavailable"
            if (
                candidate.suffix.lower() in {".json", ".jsonl", ".md"}
                and candidate.stat().st_size <= 4 * 1024 * 1024
            ):
                try:
                    text = candidate.read_text(encoding="utf-8")
                    uri_refs += text.count("file://")
                except (OSError, UnicodeError):
                    pass
        report.append(
            {
                "role": source["role"],
                "path": str(root),
                "digest": before,
                "files": file_count,
                "bytes": byte_count,
                "sqlite_files": sqlite_files,
                "sqlite_states": sqlite_states,
                "file_uri_references": uri_refs,
                "strategy": "canonical_copy"
                if source.get("admit") is True and source["role"] != "legacy"
                else "legacy_archive",
                "authority": source.get("authority", "preserve_source"),
            }
        )
    return {
        "contract": RECEIPT_CONTRACT,
        "created_at": datetime.now(UTC).isoformat(),
        "inventory": str(path.resolve()),
        "sources": report,
    }


def _copy_consistent(source: Path, destination: Path, *, logical_sqlite: bool) -> None:
    if source.is_file():
        if logical_sqlite and source.suffix in {".sqlite", ".sqlite3", ".db"}:
            _sqlite_snapshot(source, destination)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        return
    destination.mkdir(parents=True, exist_ok=False)
    paths = list(_files(source))
    sqlite_mains = {path for path in paths if path.suffix in {".sqlite", ".sqlite3", ".db"}}
    sidecars = {Path(f"{main}{suffix}") for main in sqlite_mains for suffix in ("-wal", "-shm")}
    for path in paths:
        if logical_sqlite and path in sidecars:
            continue
        relative = path.relative_to(source)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if logical_sqlite and path in sqlite_mains:
            _sqlite_snapshot(path, target)
        else:
            shutil.copy2(path, target)


def _validate_copy(source: Path, destination: Path, *, logical_sqlite: bool) -> None:
    if source.is_file():
        if logical_sqlite and source.suffix in {".sqlite", ".sqlite3", ".db"}:
            try:
                db = sqlite3.connect(
                    destination.resolve().as_uri() + "?mode=ro&immutable=1", uri=True
                )
                valid = db.execute("pragma integrity_check(1)").fetchone()[0] == "ok"
                db.close()
            except sqlite3.Error as exc:
                raise RuntimeError("staged SQLite snapshot is unreadable") from exc
            if not valid:
                raise RuntimeError("staged SQLite snapshot failed integrity check")
            return
        if (
            not destination.is_file()
            or hashlib.sha256(source.read_bytes()).digest()
            != hashlib.sha256(destination.read_bytes()).digest()
        ):
            raise RuntimeError("staged copy did not preserve source bytes")
        return
    for path in _files(source):
        relative = path.relative_to(source)
        target = destination / relative
        if logical_sqlite and path.name.endswith(("-wal", "-shm")):
            main = Path(str(path).rsplit("-", 1)[0])
            if main.suffix in {".sqlite", ".sqlite3", ".db"}:
                continue
        if not target.is_file():
            raise RuntimeError("staged copy is incomplete")
        if logical_sqlite and path.suffix in {".sqlite", ".sqlite3", ".db"}:
            try:
                db = sqlite3.connect(target.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
                valid = db.execute("pragma integrity_check(1)").fetchone()[0] == "ok"
                db.close()
            except sqlite3.Error as exc:
                raise RuntimeError("staged SQLite snapshot is unreadable") from exc
            if not valid:
                raise RuntimeError("staged SQLite snapshot failed integrity check")
        elif (
            hashlib.sha256(path.read_bytes()).digest()
            != hashlib.sha256(target.read_bytes()).digest()
        ):
            raise RuntimeError("staged copy did not preserve source bytes")


def adopt(
    registry: WorkspaceRegistry, slug: str, inventory: Path, *, apply: bool
) -> dict[str, Any]:
    report = inspect_inventory(inventory)
    report["mode"] = "apply" if apply else "dry_run"
    if not apply:
        return report
    with registry.switch_lease(), registry.writer_lease(slug):
        manifest = registry.load(slug)
        if manifest["archived"]:
            raise RuntimeError("cannot adopt into an archived workspace")
        active = registry.active()
        if active and active.get("id") == manifest["id"]:
            raise RuntimeError("cannot adopt into the active workspace")
        workspace = registry.workspaces / slug
        staging = Path(tempfile.mkdtemp(prefix=f".adoption-{slug}-", dir=registry.workspaces))
        backup = registry.workspaces / f".adoption-backup-{slug}"
        try:
            if manifest.get("adoption_receipt") is not None:
                raise RuntimeError("workspace already has an adoption receipt")
            for relative in manifest["paths"].values():
                target = workspace / relative
                if target.exists() and (
                    target.is_file()
                    or (
                        target.is_dir()
                        and any(
                            item.is_file() and item.name != "writer.lock"
                            for item in target.rglob("*")
                        )
                    )
                ):
                    raise RuntimeError(f"adoption target is not empty: {relative}")
            canonical_targets: list[Path] = []
            for source in report["sources"]:
                if source["strategy"] != "canonical_copy":
                    continue
                target = Path(manifest["paths"][source["role"]])
                if any(
                    target == other or target.is_relative_to(other) or other.is_relative_to(target)
                    for other in canonical_targets
                ):
                    raise RuntimeError("canonical adoption roles have overlapping targets")
                canonical_targets.append(target)
            for relative in manifest["paths"].values():
                path = staging / relative
                (path if not Path(relative).suffix else path.parent).mkdir(
                    parents=True, exist_ok=True
                )
            for number, source in enumerate(report["sources"]):
                src = Path(source["path"])
                if source["strategy"] == "canonical_copy":
                    relative = manifest["paths"][source["role"]]
                else:
                    relative = f"legacy/{number:02d}-{source['role']}"
                staged = staging / relative
                if staged.exists() and staged.is_dir() and not any(staged.iterdir()):
                    staged.rmdir()
                logical_sqlite = source["strategy"] == "canonical_copy"
                _copy_consistent(src, staged, logical_sqlite=logical_sqlite)
                after, _, _ = tree_digest(src)
                if after != source["digest"]:
                    raise RuntimeError("source changed during adoption; staged copy was discarded")
                _validate_copy(src, staged, logical_sqlite=logical_sqlite)
            receipt_path = (
                staging
                / "runtime"
                / f"adoption-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
            )
            report["published"] = sorted(path.name for path in staging.iterdir())
            _atomic_json(receipt_path, report)
            manifest["adoption_receipt"] = {
                "contract": RECEIPT_CONTRACT,
                "receipt": receipt_path.relative_to(staging).as_posix(),
                "created_at": report["created_at"],
                "source_digests": [source["digest"] for source in report["sources"]],
            }
            _atomic_json(staging / "workspace.json", manifest)
            if backup.exists():
                raise RuntimeError("an earlier adoption backup needs operator review")
            os.replace(workspace, backup)
            try:
                os.replace(staging, workspace)
            except Exception:
                os.replace(backup, workspace)
                raise
            shutil.rmtree(backup)
            return report
        finally:
            shutil.rmtree(staging, ignore_errors=True)
