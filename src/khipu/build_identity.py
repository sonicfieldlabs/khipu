"""Declared build inputs and current asset bytes; neither is runtime qualification.

This stdlib module also runs directly before the frontend build, without importing
Khipu or its owners. The manifest seals build-info.json and every payload file;
only build-manifest.json itself is excluded (no circular self-hash).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

CONTRACT = "khipu/build-manifest/v1"


def aggregate(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def file_entry(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError("build input/output symlinks are not admitted")
    payload = path.read_bytes()
    return {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload)}


def input_manifest(root: Path) -> dict:
    declaration = json.loads((root / "build-inputs.json").read_text())
    if declaration["contract"] != "khipu/build-inputs/v1":
        raise ValueError("unknown build input declaration")
    # Vite's automatic dotenv loading must not silently add undeclared inputs.
    if any(name.startswith("VITE_") for name in os.environ) or any(
        path.name != ".env.example"
        for directory in (root, root / "web")
        for path in directory.glob(".env*")
    ):
        raise ValueError("VITE_* or dotenv build overrides are not admitted")
    entries = {}
    for name in declaration["paths"]:
        base = root / name
        if (
            not base.exists()
            or base.is_symlink()
            or not base.resolve().is_relative_to(root.resolve())
        ):
            raise ValueError(f"missing or unsafe declared build input: {name}")
        paths = sorted(base.rglob("*")) if base.is_dir() else [base]
        for path in paths:
            relative = path.relative_to(root)
            if relative.as_posix() in declaration.get("exclude_paths", []):
                continue
            if any(part in declaration["exclude_names"] for part in relative.parts) or any(
                path.name.endswith(suffix) for suffix in declaration["exclude_suffixes"]
            ):
                continue
            if path.is_symlink():
                raise ValueError("build input symlinks are not admitted")
            if path.is_file():
                entries[relative.as_posix()] = file_entry(path)
    return entries


def payload_manifest(root: Path) -> dict:
    entries = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("build output symlinks are not admitted")
        if path.is_file() and path.relative_to(root).as_posix() != "build-manifest.json":
            entries[path.relative_to(root).as_posix()] = file_entry(path)
    return entries


def capture(root: Path) -> dict:
    inputs = input_manifest(root)
    # A source archive has no candidate commit. Never borrow an enclosing
    # checkout's HEAD or invent Git history to build its readers.
    commit = None
    dirty = True
    if (root / ".git").exists():
        top = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], cwd=root, text=True
        ).strip()
        if Path(top).resolve() != root.resolve():
            raise ValueError("build Git identity belongs to another source root")
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True))
    return {"commit": commit, "dirty": dirty, "inputs": inputs, "inputs_sha256": aggregate(inputs)}


def seal(root: Path, before: dict, readers: list[str]) -> None:
    if input_manifest(root) != before["inputs"]:
        raise ValueError("declared source inputs changed during build; outputs are unsealed")
    for reader in readers:
        directory = root / reader
        # A failed/restarted build cannot reuse a previous seal.
        (directory / "build-manifest.json").unlink(missing_ok=True)
        info = {
            "contract": "khipu/build-info/v1",
            "commit": before["commit"],
            "dirty": before["dirty"],
            "built_at": datetime.now(UTC).isoformat(),
            "inputs_sha256": before["inputs_sha256"],
            "inputs_files": len(before["inputs"]),
            "reader": reader,
            "scope": "Declared inputs before compilation; not loaded code or runtime qualification",
        }
        (directory / "build-info.json").write_text(json.dumps(info, indent=2) + "\n")
        files = payload_manifest(directory)
        manifest = {
            "contract": CONTRACT,
            "reader": reader,
            "inputs_sha256": before["inputs_sha256"],
            "aggregate_sha256": aggregate(files),
            "files": files,
            "scope": "Current output bytes including build-info.json; excludes this manifest; no signature",
        }
        (directory / "build-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    if input_manifest(root) != before["inputs"]:
        for reader in readers:
            (root / reader / "build-manifest.json").unlink(missing_ok=True)
        raise ValueError("declared source inputs changed while sealing; outputs are unsealed")


def verify_assets(root: Path) -> dict:
    """Re-read current served files. Never follow paths supplied by a manifest."""
    scope = "Asset bytes on disk at this check; not browser-loaded bytes, authenticity or runtime qualification"
    try:
        manifest = json.loads((root / "build-manifest.json").read_text())
        info = json.loads((root / "build-info.json").read_text())
    except (OSError, ValueError):
        return {"status": "unrecorded", "scope": scope}
    try:
        files = payload_manifest(root)
        valid = (
            manifest.get("contract") == CONTRACT
            and info.get("contract") == "khipu/build-info/v1"
            and manifest.get("reader") == info.get("reader")
            and manifest.get("inputs_sha256") == info.get("inputs_sha256")
            and manifest.get("aggregate_sha256") == aggregate(files)
            and manifest.get("files") == files
        )
        return {
            "status": "verified" if valid else "mismatch",
            "reader": info.get("reader"),
            "commit": info.get("commit"),
            "dirty": info.get("dirty"),
            "inputs_sha256": info.get("inputs_sha256"),
            "assets_sha256": aggregate(files),
            "files": len(files),
            "scope": scope,
        }
    except (OSError, ValueError, AttributeError, TypeError):
        return {"status": "mismatch", "scope": scope}


class AssetVerification:
    """Full byte checks are explicit; runtime reads expose a dated receipt, not a new proof."""

    def __init__(self, root):
        import threading

        self.root = root
        self.lock = threading.Lock()
        self.result = None
        self.stamp = None
        self.check()

    def marker(self):
        try:
            return tuple(
                (
                    p.stat().st_dev,
                    p.stat().st_ino,
                    p.stat().st_size,
                    p.stat().st_mtime_ns,
                    p.stat().st_ctime_ns,
                )
                for p in (
                    self.root,
                    self.root / "build-info.json",
                    self.root / "build-manifest.json",
                )
            )
        except OSError:
            return None

    def check(self):
        with self.lock:
            before = self.marker()
            result = verify_assets(self.root)
            after = self.marker()
            if before != after:
                result = {
                    "status": "mismatch",
                    "scope": "Build markers changed during verification",
                }
            self.stamp = after
            self.result = result | {
                "checked_at": datetime.now(UTC).isoformat(),
                "verification": "full_bytes",
                "freshness": "at_checked_at",
            }
            return dict(self.result)

    def receipt(self):
        with self.lock:
            if self.marker() != self.stamp:
                # A replaced build must be checked explicitly before its identity is trusted.
                return {
                    "status": "unrecorded",
                    "verification": "markers_changed",
                    "checked_at": self.result["checked_at"],
                    "freshness": "needs_check",
                    "scope": "Build markers changed; use /build-status.json for a full byte check",
                }
            return self.result | {
                "verification": "cached_receipt",
                "freshness": "at_checked_at",
                "scope": "Receipt of asset bytes at checked_at; payload changes since then are not checked by runtime polling. Use /build-status.json to verify current bytes.",
            }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["capture", "seal", "verify"])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--reader", action="append", choices=["dist", "dist-artifact"])
    args = parser.parse_args()
    if args.mode == "capture":
        args.snapshot.write_text(json.dumps(capture(args.root)))
    elif args.mode == "seal":
        seal(
            args.root,
            json.loads(args.snapshot.read_text()),
            args.reader or ["dist", "dist-artifact"],
        )
    else:
        result = {
            reader: verify_assets(args.root / reader)
            for reader in (args.reader or ["dist", "dist-artifact"])
        }
        print(json.dumps(result, indent=2))
        if any(value["status"] != "verified" for value in result.values()):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
