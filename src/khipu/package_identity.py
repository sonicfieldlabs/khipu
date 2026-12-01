"""Compare installed dependency files with the locally reviewed wheel payloads.

This is a disk snapshot against a local manifest, not a signature, a check of
loaded code, or runtime qualification. No installed paths are exposed.
"""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path


def manifest_path() -> Path:
    packaged = Path(__file__).parent / "legal" / "package-payloads.json"
    if packaged.is_file():
        return packaged
    return Path(__file__).parents[2] / "vendor" / "package-payloads.json"


def snapshot() -> dict:
    try:
        manifest = json.loads(manifest_path().read_text())
        if manifest["contract"] != "khipu/package-payloads/v1":
            raise ValueError("Unknown payload contract")
        packages = manifest["packages"]
        if not isinstance(packages, list) or not packages:
            raise ValueError("Missing package entries")
        result = []
        for package in packages:
            row = {
                "distribution": package["distribution"],
                "expected_version": package["version"],
                "expected_wheel_sha256": package["wheel_sha256"],
                "status": "unavailable",
            }
            try:
                installed = distribution(package["distribution"])
            except PackageNotFoundError:
                result.append(row)
                continue
            mismatches = 0
            files = package["files"]
            if not isinstance(files, dict) or not files:
                raise ValueError("Missing payload files")
            for name, expected in files.items():
                if Path(name).is_absolute() or ".." in Path(name).parts:
                    raise ValueError("Unsafe payload path")
                try:
                    actual = hashlib.sha256(installed.locate_file(name).read_bytes()).hexdigest()
                except OSError:
                    actual = None
                mismatches += actual != expected
            row.update(
                installed_version=installed.version,
                checked_files=len(files),
                mismatched_files=mismatches,
                status="verified"
                if installed.version == package["version"] and not mismatches
                else "mismatch",
            )
            result.append(row)
        return {
            "status": "verified"
            if all(p["status"] == "verified" for p in result)
            else "unverified",
            "packages": result,
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "unavailable", "packages": []}
