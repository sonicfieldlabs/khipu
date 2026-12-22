"""Private workspace manifests, leases and bounded read-only summaries."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .compatibility import environment_value

CONTRACT = "centaur/workspace/v1"
STATE_CONTRACT = "centaur/workspace-state/v1"
KINDS = {"testing", "manual", "project"}
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,47}")
WORKSPACE_ID = re.compile(r"ws_[0-9a-f]{24}")
RELATIVE_PATHS = {
    "akousmata": "akousmata",
    "oida": "oida",
    "oida_audio": "oida-audio",
    "oida_capture": "oida/capture-sources.json",
    "germ": "germ",
    "station": "station",
    "station_control": "station/control",
    "station_situated": "station/situated",
    "station_history": "station/history",
    "station_monitoring": "station/monitoring",
    "station_discovery": "station/discovery",
    "station_signals": "station/signals.sqlite3",
    "legacy": "legacy",
    "runtime": "runtime",
}


def workspace_roots() -> tuple[Path, tuple[Path, ...]]:
    """Return the Khipu root and the former roots, newest former name first."""
    if sys.platform == "darwin":
        support = Path.home() / "Library/Application Support"
        return (support / "Khipu").resolve(), (
            (support / "Telar").resolve(),
            (support / "Centaur Listening Central").resolve(),
            (support / "Centaur Listening Station").resolve(),
        )
    base = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")).expanduser()
    return (base / "khipu").resolve(), (
        (base / "telar").resolve(),
        (base / "centaur-listening-central").resolve(),
        (base / "centaur-listening-station").resolve(),
    )


def default_root() -> Path:
    """Where workspaces live, preferring Khipu without stranding former roots.

    The system was called the Centaur Listening Station until 14 September 2026.
    Workspaces created under that name keep working: if the former directory
    exists and the current one does not, the former one is used as it stands.
    Nothing is moved, copied or renamed on disk, so a downgrade finds what it
    left. ``/api/workspaces`` reports which of the two answered.
    """
    configured = environment_value("KHIPU_WORKSPACES")
    if configured:
        return Path(configured).expanduser().resolve()
    current, former = workspace_roots()
    if current.exists():
        return current
    return next((root for root in former if root.is_dir()), current)


def workspace_migration_plan(configured: Path | None = None) -> dict[str, Any]:
    """Describe a safe migration without writing, copying or renaming anything."""
    canonical, former = workspace_roots()
    selected = configured.expanduser().resolve() if configured else default_root()
    existing = [root for root in former if root.is_dir()]
    if configured:
        state = "configured"
    elif canonical.is_dir() and existing:
        state = "conflict"
    elif canonical.is_dir():
        state = "canonical"
    elif existing:
        state = "legacy_available"
    else:
        state = "new_install"
    return {
        "contract": "telar/workspace-migration-plan/v1",
        "dry_run": True,
        "writes": False,
        "state": state,
        "canonical_root": str(canonical),
        "selected_root": str(selected),
        "legacy_roots": [{"path": str(root), "exists": root.is_dir()} for root in former],
        "proposed_operation": "copy_verify_then_switch" if state == "legacy_available" else None,
        "requirements": [
            "exclusive shutdown",
            "byte inventory and manifest verification",
            "atomic configuration switch",
            "retained rollback source",
        ],
    }


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)


def _read_json(path: Path, *, limit: int = 256 * 1024) -> Any:
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{path.name} exceeds its size limit")
    return json.loads(raw)


def _safe_relative(value: Any) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise ValueError("workspace paths must be non-empty relative strings")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise ValueError("workspace paths must be contained relative paths")
    return path


@dataclass(frozen=True)
class WorkspaceContext:
    root: Path
    id: str
    slug: str
    name: str
    kind: str
    generation: str
    paths: dict[str, Path]
    trial_root: Path

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "kind": self.kind,
            "generation": self.generation,
        }


class WorkspaceLease:
    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def acquire(self, *, blocking: bool = False) -> WorkspaceLease:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(self.handle.fileno(), flags)
        except BlockingIOError:
            self.handle.close()
            self.handle = None
            raise RuntimeError("workspace is already write-leased") from None
        return self

    def close(self) -> None:
        if self.handle:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None

    def transfer_to_children(self) -> None:
        """Close this process's descriptor while inherited copies retain the flock."""
        if self.handle:
            self.handle.close()
            self.handle = None

    def __enter__(self) -> WorkspaceLease:
        return self.acquire()

    def __exit__(self, *_args: Any) -> None:
        self.close()


class WorkspaceRegistry:
    def __init__(self, root: Path | None = None, trial_root: Path | None = None):
        self.root = (root or default_root()).expanduser().resolve()
        self.workspaces = self.root / "workspaces"
        self.trial_root = (trial_root or self.root / "trial").expanduser().resolve()

    @property
    def active_path(self) -> Path:
        return self.workspaces / "active.json"

    @property
    def pending_path(self) -> Path:
        return self.workspaces / "pending.json"

    def switch_lease(self) -> WorkspaceLease:
        return WorkspaceLease(self.workspaces / "switch.lock")

    def writer_lease(self, slug: str) -> WorkspaceLease:
        return WorkspaceLease(self.workspaces / slug / "runtime/writer.lock")

    def ensure_defaults(self) -> list[dict[str, Any]]:
        self.workspaces.mkdir(parents=True, exist_ok=True)
        made = []
        for slug, name, kind in (
            ("testing", "Testing", "testing"),
            ("manual", "Manual", "manual"),
        ):
            path = self.workspaces / slug / "workspace.json"
            if not path.exists():
                made.append(self.create(slug=slug, name=name, kind=kind))
        return made

    def create(
        self,
        *,
        slug: str,
        name: str,
        kind: str,
        description: str = "",
        eval_preset: dict | None = None,
    ) -> dict[str, Any]:
        if not SLUG.fullmatch(slug):
            raise ValueError(
                "workspace slug must contain 2-48 lowercase letters, digits or hyphens"
            )
        if kind not in KINDS:
            raise ValueError("unknown workspace kind")
        name = str(name).strip()
        description = str(description).strip()
        if not name or len(name) > 120 or len(description) > 1000:
            raise ValueError("workspace name or description has an invalid length")
        directory = self.workspaces / slug
        if directory.exists():
            raise FileExistsError("workspace slug already exists")
        now = datetime.now(UTC).isoformat()
        manifest = {
            "contract": CONTRACT,
            "id": "ws_" + uuid.uuid4().hex[:24],
            "slug": slug,
            "name": name,
            "kind": kind,
            "description": description,
            "created_at": now,
            "created_with_station_version": "0.2.1+p4",
            "archived": False,
            "paths": dict(RELATIVE_PATHS),
            "external_roots": [],
            "adoption_receipt": None,
        }
        if eval_preset is not None:
            from .benchmark.presets import resolve_saved

            resolve_saved(eval_preset)
            manifest["eval_preset"] = dict(eval_preset)
        directory.mkdir(parents=True)
        for value in RELATIVE_PATHS.values():
            relative = Path(value)
            target = directory / relative
            (target if not relative.suffix else target.parent).mkdir(parents=True, exist_ok=True)
        _atomic_json(directory / "workspace.json", manifest)
        return manifest

    def _validate(self, manifest: Any, directory: Path) -> dict[str, Any]:
        if directory.is_symlink():
            raise ValueError("workspace directory may not be a symlink")
        if not isinstance(manifest, dict) or manifest.get("contract") != CONTRACT:
            raise ValueError("unsupported workspace manifest")
        if not WORKSPACE_ID.fullmatch(str(manifest.get("id", ""))):
            raise ValueError("invalid workspace id")
        slug = str(manifest.get("slug", ""))
        if not SLUG.fullmatch(slug) or directory.name != slug:
            raise ValueError("workspace slug does not match its directory")
        if manifest.get("kind") not in KINDS or not isinstance(manifest.get("archived"), bool):
            raise ValueError("invalid workspace kind or archive state")
        if not isinstance(manifest.get("name"), str) or not manifest["name"].strip():
            raise ValueError("invalid workspace name")
        raw_paths = manifest.get("paths")
        if not isinstance(raw_paths, dict) or set(raw_paths) != set(RELATIVE_PATHS):
            raise ValueError("workspace path layout is incomplete")
        resolved: set[Path] = set()
        for value in raw_paths.values():
            relative = _safe_relative(value)
            cursor = directory
            for part in relative.parts:
                cursor /= part
                if cursor.is_symlink():
                    raise ValueError("workspace paths may not traverse symlinks")
            target = (directory / Path(relative)).resolve(strict=False)
            if not target.is_relative_to(directory.resolve()) or target in resolved:
                raise ValueError("workspace path aliases or escapes its root")
            resolved.add(target)
        externals = manifest.get("external_roots")
        if not isinstance(externals, list):
            raise ValueError("external_roots must be a list")
        external_paths: set[Path] = set()
        for item in externals:
            if not isinstance(item, dict) or set(item) != {"role", "path", "access"}:
                raise ValueError("invalid external root declaration")
            if item["access"] not in {"read_only", "exclusive_write"}:
                raise ValueError("invalid external root access")
            path = Path(str(item["path"])).expanduser()
            if not path.is_absolute():
                raise ValueError("external roots must be absolute")
            canonical = path.resolve(strict=False)
            if canonical in external_paths or canonical.is_relative_to(directory.resolve()):
                raise ValueError("duplicate or aliased external root")
            external_paths.add(canonical)
        return manifest

    def load(self, slug: str) -> dict[str, Any]:
        if not SLUG.fullmatch(slug):
            raise ValueError("invalid workspace slug")
        directory = self.workspaces / slug
        return self._validate(_read_json(directory / "workspace.json"), directory)

    def list(self) -> list[dict[str, Any]]:
        if not self.workspaces.exists():
            return []
        result = []
        paths = sorted(self.workspaces.glob("*/workspace.json"))
        for path in paths[:1000]:
            try:
                result.append(self._validate(_read_json(path), path.parent))
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                result.append(
                    {"slug": path.parent.name, "state": "invalid", "detail": str(exc)[:200]}
                )
        if len(paths) > 1000:
            result.append(
                {
                    "slug": "overflow",
                    "state": "invalid",
                    "detail": "workspace registry exceeds 1000 manifests",
                }
            )
        return result

    def _state(self, path: Path) -> dict[str, Any] | None:
        try:
            value = _read_json(path, limit=16 * 1024)
        except FileNotFoundError:
            return None
        if not isinstance(value, dict) or value.get("contract") != STATE_CONTRACT:
            raise ValueError(f"invalid {path.name}")
        return value

    def active(self) -> dict[str, Any] | None:
        return self._state(self.active_path)

    def pending(self) -> dict[str, Any] | None:
        return self._state(self.pending_path)

    def context(self, slug: str | None = None) -> WorkspaceContext:
        active = self.active()
        if slug is None:
            if not active:
                raise RuntimeError("no verified active workspace")
            slug = str(active.get("slug", ""))
        manifest = self.load(slug)
        self.validate_writable_roots()
        if manifest["archived"]:
            raise RuntimeError("archived workspace cannot become active")
        directory = self.workspaces / slug
        generation = (
            str(active.get("generation"))
            if active and active.get("id") == manifest["id"]
            else "pending"
        )
        paths = {
            name: (directory / value).resolve(strict=False)
            for name, value in manifest["paths"].items()
        }
        return WorkspaceContext(
            directory,
            manifest["id"],
            slug,
            manifest["name"],
            manifest["kind"],
            generation,
            paths,
            self.trial_root,
        )

    def validate_writable_roots(self) -> None:
        roots: list[tuple[str, Path]] = []
        for manifest in self.list():
            if manifest.get("state") == "invalid":
                raise ValueError(
                    f"invalid workspace manifest for {manifest.get('slug', 'unknown')}"
                )
            if manifest.get("archived"):
                continue
            directory = self.workspaces / manifest["slug"]
            candidates = [directory.resolve()]
            candidates.extend(
                Path(item["path"]).expanduser().resolve(strict=False)
                for item in manifest["external_roots"]
                if item["access"] == "exclusive_write"
            )
            for candidate in candidates:
                for other_slug, other in roots:
                    if (
                        candidate == other
                        or candidate.is_relative_to(other)
                        or other.is_relative_to(candidate)
                    ):
                        raise ValueError(
                            f"writable roots overlap between {manifest['slug']} and {other_slug}"
                        )
                roots.append((manifest["slug"], candidate))

    def publish_active(self, slug: str, *, generation: str | None = None) -> WorkspaceContext:
        manifest = self.load(slug)
        generation = generation or uuid.uuid4().hex
        _atomic_json(
            self.active_path,
            {
                "contract": STATE_CONTRACT,
                "id": manifest["id"],
                "slug": slug,
                "generation": generation,
                "verified_at": datetime.now(UTC).isoformat(),
            },
        )
        with contextlib.suppress(FileNotFoundError):
            self.pending_path.unlink()
        return self.context(slug)

    def request_switch(self, slug: str) -> dict[str, Any]:
        manifest = self.load(slug)
        if manifest["archived"]:
            raise ValueError("archived workspace cannot be opened")
        active = self.active()
        if active and active.get("id") == manifest["id"]:
            return {"status": "already_active", "workspace_id": manifest["id"]}
        value = {
            "contract": STATE_CONTRACT,
            "id": manifest["id"],
            "slug": slug,
            "requested_at": datetime.now(UTC).isoformat(),
            "status": "pending_restart",
        }
        _atomic_json(self.pending_path, value)
        return {"status": "pending_restart", "workspace_id": manifest["id"]}

    def rename(self, slug: str, name: str, description: str | None = None) -> dict[str, Any]:
        manifest = self.load(slug)
        name = str(name).strip()
        if not name or len(name) > 120:
            raise ValueError("invalid workspace name")
        manifest["name"] = name
        if description is not None:
            value = str(description).strip()
            if len(value) > 1000:
                raise ValueError("description is too long")
            manifest["description"] = value
        _atomic_json(self.workspaces / slug / "workspace.json", manifest)
        return manifest

    def archive(self, slug: str, archived: bool = True) -> dict[str, Any]:
        with self.switch_lease(), self.writer_lease(slug):
            manifest = self.load(slug)
            if archived:
                for state in (self.active(), self.pending()):
                    if state and state.get("id") == manifest["id"]:
                        raise RuntimeError("active or pending workspace cannot be archived")
            manifest["archived"] = archived
            _atomic_json(self.workspaces / slug / "workspace.json", manifest)
            return manifest

    def summary(self, manifest: dict[str, Any]) -> dict[str, Any]:
        if manifest.get("state") == "invalid":
            return manifest
        directory = self.workspaces / manifest["slug"]
        counts: dict[str, int | None] = {"records": None, "runs": None, "programs": None}
        states: dict[str, str] = {}
        candidates = {
            "records": directory / manifest["paths"]["akousmata"] / "index.sqlite",
            "runs": directory / manifest["paths"]["station_control"] / "control.sqlite3",
            "programs": directory / manifest["paths"]["station_control"] / "programs.sqlite3",
        }
        for label, path in candidates.items():
            if not path.exists():
                states[label] = "missing"
                continue
            # Immutable reads omit committed WAL frames. Preserve the source
            # sidecars and explicitly withhold a potentially stale count.
            wal = Path(f"{path}-wal")
            try:
                if wal.exists() and wal.stat().st_size:
                    states[label] = "wal_pending"
                    continue
                db = sqlite3.connect(
                    path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0.2
                )
                try:
                    tables = [
                        r[0]
                        for r in db.execute(
                            "select name from sqlite_master where type='table' limit 64"
                        )
                    ]
                    table = next(
                        (
                            t
                            for t in tables
                            if t in ({"akousmata", "records"} if label == "records" else {label})
                        ),
                        None,
                    )
                    if table:
                        counts[label] = min(
                            int(db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]),
                            1_000_000,
                        )
                        states[label] = "available"
                    else:
                        states[label] = "unsupported_schema"
                finally:
                    db.close()
            except sqlite3.OperationalError as exc:
                states[label] = "locked" if "locked" in str(exc).lower() else "unavailable"
            except sqlite3.DatabaseError:
                states[label] = "corrupt"
        return {
            "id": manifest["id"],
            "slug": manifest["slug"],
            "name": manifest["name"],
            "kind": manifest["kind"],
            "description": manifest.get("description", ""),
            "archived": manifest["archived"],
            "counts": counts,
            "summary_states": states,
            # For the Workspaces inspector (U6). External roots can be absolute local paths, so
            # only their number is shown.
            "created_at": manifest.get("created_at"),
            "created_with": manifest.get("created_with_station_version"),
            "adoption_receipt": manifest.get("adoption_receipt"),
            "eval_preset": manifest.get("eval_preset"),
            "external_roots": len(manifest.get("external_roots") or []),
        }


def build_router(registry: WorkspaceRegistry, context: WorkspaceContext | None) -> APIRouter:
    router = APIRouter(prefix="/api/owner/workspaces")

    def restart_available() -> bool:
        config = environment_value("KHIPU_CONFIG")
        launcher = environment_value("KHIPU_LAUNCHER")
        return bool(
            config
            and launcher
            and Path(config).expanduser().is_file()
            and Path(launcher).expanduser().is_file()
        )

    def restart_marker() -> Path:
        return registry.root / "runtime/restart-request.json"

    def restart_in_progress() -> bool:
        marker = restart_marker()
        try:
            value = _read_json(marker, limit=16 * 1024)
            pid = int(value.get("pid", 0)) if isinstance(value, dict) else 0
            if pid <= 1:
                return False
            os.kill(pid, 0)
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            with contextlib.suppress(FileNotFoundError):
                marker.unlink()
            return False
        return True

    def launch_restart(slug: str) -> dict[str, Any] | None:
        config = environment_value("KHIPU_CONFIG")
        launcher = environment_value("KHIPU_LAUNCHER")
        if not config or not launcher:
            return None
        config_path = Path(config).expanduser().resolve()
        launcher_path = Path(launcher).expanduser().resolve()
        if not config_path.is_file() or not launcher_path.is_file():
            raise RuntimeError("the supervised launcher is not available")
        manifest = registry.load(slug)
        if manifest["archived"]:
            raise RuntimeError("archived workspace cannot be opened")
        marker = restart_marker()
        request_lease = WorkspaceLease(registry.root / "runtime/restart-request.lock")
        with request_lease:
            if restart_in_progress():
                raise RuntimeError("a workspace restart is already in progress")
            with contextlib.suppress(FileNotFoundError):
                marker.unlink()
            log_path = registry.workspaces / slug / "runtime/restart.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("ab", buffering=0) as log:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        str(launcher_path),
                        "--config",
                        str(config_path),
                        "switch",
                        slug,
                    ],
                    cwd=str(launcher_path.parent.parent),
                    env=os.environ.copy(),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
            _atomic_json(
                marker,
                {
                    "contract": "centaur/workspace-restart/v1",
                    "pid": process.pid,
                    "slug": slug,
                    "workspace_id": manifest["id"],
                    "requested_at": datetime.now(UTC).isoformat(),
                },
            )
        wait = os.environ.get("KHIPU_RESTART_WAIT_SECONDS", "")
        return {
            "status": "restart_requested",
            "wait_seconds": int(wait)
            if re.fullmatch(r"[0-9]{2,3}", wait) and 90 <= int(wait) <= 365
            else 90,
            "workspace_id": manifest["id"],
            "slug": slug,
        }

    def request_switch(slug: str) -> dict[str, Any]:
        with registry.switch_lease():
            result = registry.request_switch(slug)
        if result.get("status") == "already_active":
            return result
        launched = launch_restart(slug)
        if launched is not None:
            result.update(launched)
        return result

    def same_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Workspace changes require the same origin")

    @router.get("")
    def list_workspaces():
        active, pending = registry.active(), registry.pending()
        return {
            "contract": "centaur/workspaces/v1",
            "workspaces": [registry.summary(v) for v in registry.list()],
            "active_id": active.get("id") if active else None,
            "pending_id": pending.get("id") if pending else None,
            "restart_available": restart_available(),
            "restart_in_progress": restart_in_progress(),
        }

    @router.get("/current")
    def current():
        return {
            "contract": "centaur/workspace-runtime/v1",
            "workspace": context.public() if context else None,
            "mode": "workspace" if context else "legacy",
            "pending": registry.pending(),
        }

    @router.post("")
    async def create_workspace(request: Request):
        same_origin(request)
        body = await request.json()
        try:
            value = registry.create(
                slug=body["slug"],
                name=body["name"],
                kind=body.get("kind", "project"),
                description=body.get("description", ""),
            )
        except (KeyError, TypeError, ValueError, FileExistsError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"status": "created", "workspace": registry.summary(value)}

    @router.put("/{slug}")
    async def rename_workspace(slug: str, request: Request):
        same_origin(request)
        body = await request.json()
        try:
            value = registry.rename(slug, body["name"], body.get("description"))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"status": "renamed", "workspace": registry.summary(value)}

    @router.post("/{slug}/archive")
    def archive_workspace(slug: str, request: Request):
        same_origin(request)
        try:
            value = registry.archive(slug, True)
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"status": "archived", "workspace": registry.summary(value)}

    @router.post("/{slug}/unarchive")
    def unarchive_workspace(slug: str, request: Request):
        same_origin(request)
        try:
            value = registry.archive(slug, False)
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"status": "unarchived", "workspace": registry.summary(value)}

    @router.post("/{slug}/open")
    def open_workspace(slug: str, request: Request):
        same_origin(request)
        try:
            return request_switch(slug)
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/{slug}/restart")
    def restart_workspace(slug: str, request: Request):
        same_origin(request)
        try:
            with registry.switch_lease():
                registry.load(slug)
            launched = launch_restart(slug)
            if launched is None:
                raise RuntimeError("the supervised launcher is unavailable")
            return launched
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc

    return router


def workspace_fingerprint(owner: str, workspace_id: str, generation: str, roots: list[str]) -> str:
    payload = json.dumps([owner, workspace_id, generation, sorted(roots)], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()
