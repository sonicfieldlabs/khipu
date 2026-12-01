"""Verify a release wheel's own payload without a runtime Git checkout.

This is byte identity from a local clean build, not a signature or editorial authority.
The release builder inserts the manifest and repairs wheel RECORD before hashing archives.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

CONTRACT = "khipu/producer-provenance/v1"
MANIFEST = "khipu/producer-provenance.json"
PREFIXES = ("khipu/", "telar/", "listeningstackweb/")
MAX_FILES = 4096
MAX_TOTAL = 128 * 1024**2


def aggregate(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def verify_installed(root: Path):
    marker = root / MANIFEST
    if marker.is_symlink() or marker.stat().st_size > 2 * 1024**2:
        raise ValueError("Invalid installed producer manifest")
    value = json.loads(marker.read_bytes())
    if (
        value.get("contract") != CONTRACT
        or value.get("tree_dirty") is not False
        or not re.fullmatch(r"[0-9a-f]{40}", str(value.get("commit", "")))
        or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("source_sha256", "")))
        or value.get("tag") != "v" + str(value.get("version"))
    ):
        raise ValueError("Installed producer has no clean committed build identity")
    files, total = {}, 0
    for prefix in PREFIXES:
        directory = root / prefix.rstrip("/")
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Installed producer package is missing or linked")
        for path in sorted(directory.rglob("*")):
            name = path.relative_to(root).as_posix()
            if "__pycache__" in path.parts or path.suffix == ".pyc" or name == MANIFEST:
                continue
            if path.is_symlink():
                raise ValueError("Linked producer payload refused")
            if path.is_file():
                size = path.stat().st_size
                total += size
                if total > MAX_TOTAL or len(files) >= MAX_FILES:
                    raise ValueError("Installed producer exceeds verification bounds")
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if path.stat().st_size != size:
                    raise ValueError("Producer payload changed during verification")
                files[name] = dict(sha256=digest, bytes=size)
    if files != value.get("files") or aggregate(files) != value.get("payload_sha256"):
        raise ValueError("Installed producer payload differs from its committed build")
    return value
