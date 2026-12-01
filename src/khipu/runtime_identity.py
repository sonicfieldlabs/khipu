"""Privacy-safe, app-construction-time source identity, not runtime qualification."""

from __future__ import annotations

import hashlib
import json
import platform
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def snapshot() -> dict:
    from . import __version__
    from .package_identity import snapshot as package_snapshot

    root = Path(__file__).parent
    rows = []
    for path in sorted(root.rglob("*.py")):
        rows.append(
            [path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()]
        )
    dependencies = {}
    for name in (
        "sonicfield-khipu",
        "akousma",
        "akousmata",
        "akouo-contract",
        "fastapi",
        "uvicorn",
        "numpy",
    ):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            dependencies[name] = None
    return {
        "contract": "centaur/runtime-identity/v1",
        "service": "khipu",
        "source_version": __version__,
        "python_version": platform.python_version(),
        "source_sha256": hashlib.sha256(
            json.dumps(rows, separators=(",", ":")).encode()
        ).hexdigest(),
        "source_files": len(rows),
        "distribution_versions": dependencies,
        "local_packages": package_snapshot(),
        "scope": "Python source files on disk at app construction; not in-memory code, static assets or runtime qualification; local_packages separately compares declared dependency payload files on disk",
    }
