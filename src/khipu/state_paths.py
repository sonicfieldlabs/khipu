"""Resolve Khipu-owned state without deriving it from another owner's store."""

from __future__ import annotations

import os
from pathlib import Path

from .compatibility import environment_value


def station_root() -> Path | None:
    configured = environment_value("KHIPU_STATION_ROOT")
    if configured and Path(configured).is_absolute():
        return Path(configured).expanduser().resolve()
    legacy = os.getenv("AKOUSMATA_PATH", "")
    return Path(legacy).expanduser().resolve().parent if Path(legacy).is_absolute() else None


def station_path(name: str) -> Path | None:
    root = station_root()
    return root / name if root else None
