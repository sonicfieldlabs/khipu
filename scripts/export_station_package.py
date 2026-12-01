#!/usr/bin/env python3
"""Verify a Listening Station package and copy it to a new directory.

Packages are written by Khipu's Station section (or POST /api/owner/station/packages)
inside the workspace's Khipu state, under station/feed/packages/. This tool checks one
against its manifest and copies it byte for byte to a new directory, for example the
Listening Station's git-ignored packages/ folder, checking the copy again.

    python3 scripts/export_station_package.py --workspace <dir> --list
    python3 scripts/export_station_package.py --workspace <dir> --package <name> --to <new dir>
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from khipu.export_safety import checked_directory, promote_new_directory  # noqa: E402
from khipu.station_package import PackageError, verify  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--package")
    parser.add_argument("--to", type=Path)
    args = parser.parse_args()
    root = args.workspace.expanduser().resolve() / "station" / "feed" / "packages"
    if args.list:
        for directory in sorted(root.iterdir() if root.is_dir() else []):
            if directory.is_dir() and not directory.name.startswith("."):
                try:
                    manifest = verify(directory)
                    print(directory.name, manifest["session"]["key"], manifest["counts"])
                except (PackageError, OSError, ValueError, KeyError) as exc:
                    print(directory.name, "INVALID", exc)
        return 0
    if not args.package or not args.to:
        parser.error("--package and --to are needed unless --list")
    source = root / args.package
    if source.parent != root or not source.is_dir():
        raise SystemExit("No such package")
    manifest = verify(source)
    destination = args.to.expanduser().absolute()
    checked_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise SystemExit("Refusing to overwrite: --to must be a new directory")
    with tempfile.TemporaryDirectory(
        prefix=".station-package-", dir=destination.parent
    ) as temporary:
        staging = Path(temporary) / "copy"
        shutil.copytree(source, staging, symlinks=False)
        verify(staging)
        promote_new_directory(staging, destination)
    verify(destination)
    print(
        f"copied and verified: {len(manifest['files'])} files, session {manifest['session']['key']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
