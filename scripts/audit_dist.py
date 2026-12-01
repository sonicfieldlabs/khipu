#!/usr/bin/env python3
"""Scan the built frontends for what a Khipu build must never carry.

Ported from the Listening Station's `scripts/audit-build.ts` when its player became
Khipu's Station page (25 September 2026). Every file under `dist/` and
`dist-artifact/` is read as bytes, and the build fails on an absolute home path, a
Tailnet hostname, a private address, a bearer token or a fixture canary. It cannot
recognise record or attestation text that carries no such marker; the page never
bundles any, because it reads listening content from Khipu at run time.

usage: python3 scripts/audit_dist.py [directory ...]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = [
    (re.compile(rb"/(?:Users|home)/[A-Za-z]"), "an absolute home path"),
    (re.compile(rb"\b[A-Za-z0-9-]+\.ts\.net\b"), "a Tailnet hostname"),
    (
        re.compile(rb"\b(?:100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|192\.168)\.\d{1,3}\.\d{1,3}\b"),
        "a private address",
    ),
    (re.compile(rb"Bearer\s+[A-Za-z0-9._-]{16,}"), "a bearer token"),
    (re.compile(rb"CANARY"), "a fixture canary"),
]


def audit(directories: list[Path]) -> tuple[int, list[str]]:
    files = [
        path for directory in directories for path in sorted(directory.rglob("*")) if path.is_file()
    ]
    found = [
        f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}: {why}"
        for path in files
        for pattern, why in PATTERNS
        if pattern.search(path.read_bytes())
    ]
    return len(files), found


def main(argv: list[str]) -> int:
    directories = [Path(value).resolve() for value in argv] or [
        ROOT / "dist",
        ROOT / "dist-artifact",
    ]
    missing = [str(directory) for directory in directories if not directory.is_dir()]
    if missing:
        print(f"Build first (npm run build); missing: {', '.join(missing)}", file=sys.stderr)
        return 2
    count, found = audit(directories)
    if found:
        print("\n".join(found), file=sys.stderr)
        return 1
    print(f"Scanned {count} built files: nothing private found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
