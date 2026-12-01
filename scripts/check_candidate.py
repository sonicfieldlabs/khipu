#!/usr/bin/env python3
"""Qualify one local candidate in isolation; publish nothing and leave Git untouched.

Usage: uv run --locked python scripts/check_candidate.py --out /new/external/directory
The disposable Git commit/tag exists only to exercise the tagged release builder.
The quality receipt binds it back to the operator's exact tracked/untracked bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path

from quality_environment import install_runtime_guard, isolated_environment

ROOT = Path(__file__).resolve().parents[1]


def source_manifest(root: Path) -> dict:
    names = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root
        )
        .decode()
        .split("\0")
    )
    entries = {}
    for name in sorted(set(names) - {""}):
        path = root / name
        if path.is_symlink():
            raise ValueError("candidate source symlinks are not admitted")
        if path.is_file():
            payload = path.read_bytes()
            entries[name] = {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload)}
    return entries


def digest(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def assert_source(root: Path, expected: dict) -> None:
    if source_manifest(root) != expected:
        raise ValueError("candidate source changed during qualification")


def failed_destination(output: Path) -> Path:
    """Retain every failed attempt without replacing an earlier receipt."""
    initial = output.with_name(output.name + "-failed")
    candidate, attempt = initial, 1
    while candidate.exists():
        candidate = initial.with_name(initial.name + f"-{attempt}")
        attempt += 1
    return candidate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, required=True, help="new directory outside this checkout"
    )
    parser.add_argument("--offline", action="store_true", help="require cached locked dependencies")
    args = parser.parse_args()
    output = args.out.expanduser().resolve()
    if output.exists() or output == ROOT or output.is_relative_to(ROOT):
        raise SystemExit("quality output must be new and outside the checkout")
    before = source_manifest(ROOT)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="khipu-quality-", dir=output.parent) as temporary:
        scratch = Path(temporary)
        environment = isolated_environment(scratch, os.environ, offline=args.offline)
        candidate, bundle = scratch / "source", scratch / "evidence"
        candidate.mkdir()
        (bundle / "logs").mkdir(parents=True)
        for name in before:
            target = candidate / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        assert_source(ROOT, before)
        subprocess.run(
            ["git", "init", "-q", "-b", "candidate-fixture"],
            cwd=candidate,
            check=True,
            env=environment,
        )

        def run(name: str, command: list[str]) -> dict:
            print(f"{name}: running", flush=True)
            started = time.monotonic()
            log = bundle / "logs" / f"{name}.log"
            with log.open("w") as stream:
                result = subprocess.run(
                    command, cwd=candidate, env=environment, stdout=stream, stderr=subprocess.STDOUT
                )
            if result.returncode:
                # Keep failure evidence outside the source tree too.
                failed = failed_destination(output)
                shutil.copytree(bundle, failed)
                raise SystemExit(f"{name} failed ({result.returncode}); logs: {failed}")
            print(f"{name}: passed", flush=True)
            return {
                "command": command,
                "exit_code": 0,
                "seconds": round(time.monotonic() - started, 3),
                "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
            }

        # This directory contains only the already selected snapshot. Some
        # tracked notices/manifests match ignore rules in a fresh repository.
        run("fixture-add", ["git", "add", "--force", "."])
        assert_source(candidate, before)
        run(
            "fixture-commit",
            [
                "git",
                "-c",
                "user.name=Khipu quality fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "-qm",
                "Disposable local quality fixture; not a release",
            ],
        )
        fixture = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=candidate, text=True
        ).strip()
        version = tomllib.loads((candidate / "pyproject.toml").read_text())["project"]["version"]
        run("fixture-tag", ["git", "tag", f"v{version}"])
        python = str(candidate / ".venv/bin/python")
        gates = {}
        commands = [
            ("node-install", ["npm", "ci"]),
            (
                "python-dependencies",
                ["uv", "sync", "--locked", "--group", "build", "--no-install-project"],
            ),
            ("frontend-build", ["npm", "run", "build"]),
            ("project-install", ["uv", "sync", "--locked", "--group", "build"]),
            ("frontend-lint", ["npm", "run", "lint"]),
            ("local-package-cohort", [python, "scripts/check_local_packages.py"]),
            (
                "python-lint",
                [str(candidate / ".venv/bin/ruff"), "check", "src", "scripts", "tests"],
            ),
            ("frontend-tests", ["npm", "test"]),
            (
                "backend-tests",
                [python, "-m", "pytest", "-q", "--junitxml", str(bundle / "backend-tests.xml")],
            ),
            (
                "frozen-replay",
                [
                    python,
                    "scripts/verify_eval_reproduction.py",
                    "--output",
                    str(bundle / "frozen-replay.json"),
                ],
            ),
            (
                "quality-matrices",
                [
                    python,
                    "scripts/check_quality_matrix.py",
                    "--junit",
                    str(bundle / "backend-tests.xml"),
                    "--frontend",
                    str(bundle / "logs/frontend-tests.log"),
                    "--out",
                    str(bundle / "verification-matrices.json"),
                ],
            ),
            ("design-tokens", ["node", "scripts/design_tokens.mjs", "--check"]),
            ("css-policy", [python, "scripts/check_css.py"]),
            ("naming-policy", [python, "scripts/check_khipu_naming.py"]),
            ("route-inventory", [python, "scripts/generate_inventory.py", "--check"]),
            ("asset-identity", [python, "src/khipu/build_identity.py", "verify"]),
            ("dist-audit", [python, "scripts/audit_dist.py"]),
            (
                "release-package",
                [python, "scripts/build_khipu_release.py", "--out", str(bundle / "release")],
            ),
        ]
        for name, command in commands:
            gates[name] = run(name, command)
            if name == "project-install":
                install_runtime_guard(candidate, scratch, environment)
            assert_source(candidate, before)
        release = json.loads((bundle / "release/release-manifest.json").read_text())
        if release["source"]["files"] != before or release["git_commit"] != fixture:
            raise ValueError("release source differs from the tested candidate")
        assert_source(ROOT, before)
        receipt = {
            "contract": "khipu/local-quality/v1",
            "candidate_sha256": digest(before),
            "operator_head": head,
            "operator_dirty": bool(status),
            "files": before,
            "fixture_commit": fixture,
            "fixture_tag": f"v{version}",
            "gates": gates,
            "isolation": {
                "environment": "explicit tool allowlist; fresh fixture owner/data roots",
                "python_runtime_network": "fixture-bound loopback only",
                "offline_dependencies": args.offline,
                "external_credentials_inherited": False,
                "advisories": "separate review; npm install auditing disabled",
            },
            "release_manifest_sha256": hashlib.sha256(
                (bundle / "release/release-manifest.json").read_bytes()
            ).hexdigest(),
            "scope": "Source checks, frozen synthetic replay and archive bytes; fixture Git only; no operator commit/tag, push, deployment, live model, browser or physical qualification",
        }
        (bundle / "quality.json").write_text(json.dumps(receipt, indent=2) + "\n")
        if output.exists():
            raise SystemExit("quality output was created by another process")
        bundle.rename(output)
    print(json.dumps({"candidate_sha256": digest(before), "evidence": str(output)}, indent=2))


if __name__ == "__main__":
    main()
