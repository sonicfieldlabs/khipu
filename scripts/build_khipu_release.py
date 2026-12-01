#!/usr/bin/env python3
"""Build and verify a tagged Khipu release into a new external directory.

The release manifest binds one clean Git commit and version tag to the source
tree, both generated frontends, the sdist and the wheel. The wheel's embedded
frontend bytes must match the freshly built trees exactly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = "telar/release-manifest/v1"


def _run(*command: str, capture: bool = False, cwd: Path | None = None) -> str:
    environment = os.environ.copy()
    for key in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_PYTHON", "PYTHONPATH", "PYTHONHOME"):
        environment.pop(key, None)
    result = subprocess.run(
        command,
        cwd=cwd or ROOT,
        check=True,
        text=True,
        capture_output=capture,
        env=environment,
    )
    return result.stdout.strip() if capture else ""


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _aggregate(entries: dict[str, dict[str, object]]) -> str:
    encoded = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _tree_manifest(root: Path) -> dict[str, dict[str, object]]:
    return {
        path.relative_to(root).as_posix(): {
            "sha256": _sha256(path),
            "bytes": path.stat().st_size,
        }
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _embedded_tree(wheel: Path, prefix: str) -> dict[str, dict[str, object]]:
    entries: dict[str, dict[str, object]] = {}
    with zipfile.ZipFile(wheel) as archive:
        for info in archive.infolist():
            if info.is_dir() or not info.filename.startswith(prefix):
                continue
            relative = info.filename.removeprefix(prefix)
            payload = archive.read(info)
            entries[relative] = {
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
            }
    return entries


def _source_manifest(root: Path = ROOT) -> dict[str, dict[str, object]]:
    names = _run("git", "ls-files", "-z", capture=True, cwd=root).split("\0")
    return {
        name: {"sha256": _sha256(root / name), "bytes": (root / name).stat().st_size}
        for name in sorted(names)
        if name and (root / name).is_file()
    }


def _version(root: Path = ROOT) -> str:
    python_version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    node_version = json.loads((root / "package.json").read_text())["version"]
    if python_version != node_version:
        raise SystemExit(
            f"version mismatch: pyproject.toml={python_version}, package.json={node_version}"
        )
    return str(python_version)


def discover_archives(build: Path, project: str, version: str) -> tuple[Path, Path]:
    stem = re.sub(r"[-_.]+", "_", project).lower()
    selected = []
    for pattern in (f"{stem}-{version}-*.whl", f"{stem}-{version}.tar.gz"):
        matches = sorted(build.glob(pattern))
        if len(matches) != 1:
            found = ", ".join(path.name for path in sorted(build.iterdir())) or "none"
            raise SystemExit(
                f"expected exactly one {pattern}; found {len(matches)}; archives: {found}"
            )
        selected.append(matches[0])
    return selected[0], selected[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new external release directory")
    args = parser.parse_args()
    output = args.out.expanduser().resolve()
    validate_output(output)

    if _run("git", "status", "--porcelain", capture=True):
        raise SystemExit("release build requires a clean worktree")
    commit = _run("git", "rev-parse", "HEAD", capture=True)
    version = _version()
    tag = f"v{version}"
    if tag not in _run("git", "tag", "--points-at", "HEAD", capture=True).splitlines():
        raise SystemExit(f"HEAD must carry release tag {tag}")

    # Build only a detached, private copy of the exact tagged commit. A concurrent
    # edit in the operator checkout cannot enter the archive or its source manifest.
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="khipu-release-build-", dir=output.parent) as temporary:
        scratch = Path(temporary)
        checkout = scratch / "source"
        _run("git", "clone", "--local", "--no-hardlinks", "--no-checkout", str(ROOT), str(checkout))
        _run("git", "checkout", "--detach", commit, cwd=checkout)
        if _run("git", "rev-parse", f"{tag}^{{commit}}", cwd=checkout, capture=True) != commit:
            raise SystemExit("release tag changed before isolation")
        manifest = build_snapshot(
            checkout, scratch / "bundle", scratch / "archives", commit, tag, version
        )
        # Never replace an existing release directory, even if another builder won.
        validate_output(output)
        (scratch / "bundle").rename(output)
    print(
        json.dumps(
            {"release": str(output), "git_commit": commit, "archives": manifest["archives"]},
            indent=2,
        )
    )
    return 0


def validate_output(output: Path):
    if output == ROOT or output.is_relative_to(ROOT):
        raise SystemExit("release directory must be outside the checkout")
    if output.exists():
        raise SystemExit(f"release directory must be new: {output}")


def assert_source(checkout: Path, commit: str, source: dict):
    if (
        _run("git", "rev-parse", "HEAD", cwd=checkout, capture=True) != commit
        or _run("git", "status", "--porcelain", cwd=checkout, capture=True)
        or _source_manifest(checkout) != source
    ):
        raise SystemExit("isolated release source changed during build")


def build_snapshot(checkout: Path, output: Path, build: Path, commit: str, tag: str, version: str):
    source = _source_manifest(checkout)
    assert_source(checkout, commit, source)
    if _version(checkout) != version:
        raise SystemExit("isolated version changed")
    _run("npm", "ci", cwd=checkout)
    _run("uv", "sync", "--locked", "--only-group", "build", "--no-install-project", cwd=checkout)
    _run(str(checkout / ".venv/bin/python"), "scripts/check_local_packages.py", cwd=checkout)
    _run("npm", "run", "build", cwd=checkout)
    frontend = _tree_manifest(checkout / "dist")
    artifact_frontend = _tree_manifest(checkout / "dist-artifact")
    _run(
        "uv",
        "build",
        "--python",
        str(checkout / ".venv/bin/python"),
        "--no-build-isolation",
        "--out-dir",
        str(build),
        cwd=checkout,
    )

    project = tomllib.loads((checkout / "pyproject.toml").read_text())["project"]["name"]
    wheel, sdist = discover_archives(build, project, version)

    if _embedded_tree(wheel, "khipu/static/") != frontend:
        raise SystemExit("wheel static assets differ from the fresh main frontend")
    if _embedded_tree(wheel, "khipu/artifact/") != artifact_frontend:
        raise SystemExit("wheel artifact assets differ from the fresh artifact frontend")

    # Seal after packaging, before archive checksums. Only this clean release
    # pipeline can supply committed producer identity to an installed wheel.
    import sys

    sys.path.insert(0, str(checkout / "src"))
    sys.path.insert(0, str(checkout / "scripts"))
    from seal_wheel_producer import seal

    producer_identity = seal(
        wheel, commit=commit, version=version, tag=tag, source_sha256=_aggregate(source)
    )

    output.mkdir(parents=True, exist_ok=False)
    wheel_out = output / wheel.name
    sdist_out = output / sdist.name
    shutil.copy2(wheel, wheel_out)
    shutil.copy2(sdist, sdist_out)

    assert_source(checkout, commit, source)
    # The release can now be installed without reaching back into a source checkout
    # for its manifest-selected local owner dependencies. Their bytes also enter SHA256SUMS.
    dependencies = []
    for name, source_spec in tomllib.loads((checkout / "pyproject.toml").read_text())["tool"]["uv"][
        "sources"
    ].items():
        dependency = (checkout / source_spec["path"]).resolve()
        if not dependency.is_relative_to(checkout / "vendor") or dependency.suffix != ".whl":
            raise SystemExit(f"review non-vendored release dependency: {name}")
        target = output / dependency.name
        shutil.copy2(dependency, target)
        if _sha256(target) != source[dependency.relative_to(checkout).as_posix()]["sha256"]:
            raise SystemExit(f"vendored dependency bytes changed during packaging: {name}")
        dependencies.append(target)
    assert_source(checkout, commit, source)
    archives = {
        path.name: {"sha256": _sha256(path), "bytes": path.stat().st_size}
        for path in (sdist_out, wheel_out, *dependencies)
    }
    manifest = {
        "contract": CONTRACT,
        "generated_at": datetime.now(UTC).isoformat(),
        "version": version,
        "tag": tag,
        "git_commit": commit,
        "worktree": "clean",
        "build_isolation": "detached clone; npm ci; uv locked build group; no build isolation resolver",
        "dependency_wheels": [path.name for path in dependencies],
        "source": {"aggregate_sha256": _aggregate(source), "files": source},
        "frontend": {
            "aggregate_sha256": _aggregate(frontend),
            "files": frontend,
        },
        "artifact_frontend": {
            "aggregate_sha256": _aggregate(artifact_frontend),
            "files": artifact_frontend,
        },
        "archives": archives,
        "wheel_embedded_assets_match": True,
        "producer_identity": {
            key: producer_identity[key]
            for key in ("contract", "commit", "source_sha256", "payload_sha256")
        },
        "evidence_boundary": (
            "Build and byte-identity evidence only; no deployment, physical audio, "
            "perceptual judgement or publication authorization."
        ),
    }
    manifest_path = output / "release-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    checksummed = [sdist_out, wheel_out, *dependencies, manifest_path]
    (output / "SHA256SUMS").write_text(
        "".join(f"{_sha256(path)}  {path.name}\n" for path in checksummed)
    )
    return manifest


if __name__ == "__main__":
    raise SystemExit(main())
