#!/usr/bin/env python3
"""Reverify source claims into a separate receipt; never restamp frozen evidence.

Failures, skips and source changes during verification prevent writing a receipt.
Historical runtime observations are not requalified by source tests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTER = ROOT / "src/khipu/data/claim-capabilities.json"


def verification_command(nodes: list[str]) -> list[str]:
    # conftest imports Khipu before individual tests can adjust sys.path.
    # An installed older wheel must never be stamped as verification of these
    # working-tree bytes. Pin and assert the import before pytest starts.
    bootstrap = (
        "import sys; from pathlib import Path; "
        "root=Path(sys.argv[1]).resolve(); sys.path.insert(0,str(root)); "
        "import khipu; "
        "assert Path(khipu.__file__).resolve()==root/'khipu/__init__.py', 'Wrong source import'; "
        "import pytest; raise SystemExit(pytest.main(sys.argv[2:]))"
    )
    return [
        sys.executable,
        "-I",
        "-c",
        bootstrap,
        str(ROOT / "src"),
        "tests/test_claim_register.py",
        *nodes,
        "-k",
        "not test_the_code_has_not_changed_since_the_register_was_verified",
        "-q",
    ]


def source_identity(root: Path = ROOT) -> dict[str, str]:
    if not (root / ".git").exists():
        raise ValueError("Full source verification requires an initialized candidate repository")
    names = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                "src",
                "web/src",
                "web/public",
                "scripts",
                "tests",
                "pyproject.toml",
                "uv.lock",
                "package.json",
                "package-lock.json",
                "vite.config.ts",
                "vite.artifact.config.ts",
                "tsconfig.json",
                "tsconfig.tests.json",
            ],
            cwd=root,
        )
        .decode()
        .split("\0")
    )
    return {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest()
        for name in sorted(set(names))
        if name and (root / name).is_file()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    receipt_path = args.output.expanduser().resolve()
    if receipt_path.is_relative_to(ROOT.resolve()):
        parser.error("verification receipts must be written outside the repository")
    if receipt_path.exists():
        print("Verification receipts are immutable; choose a new output path", file=sys.stderr)
        return 1
    register_bytes = REGISTER.read_bytes()
    register = json.loads(register_bytes)
    before = source_identity()
    nodes = sorted({node for entry in register["entries"] for node in entry["tests"]})
    # The freshness assertion consumes this receipt; all other register checks
    # must run first. No referenced capability test is omitted.
    command = verification_command(nodes)
    with tempfile.TemporaryDirectory(prefix="centaur-claim-verification-") as folder:
        result_file = Path(folder) / "results.xml"
        result = subprocess.run([*command, f"--junitxml={result_file}"], cwd=ROOT, check=False)
        if result.returncode:
            return result.returncode
        xml = ET.parse(result_file).getroot()
        cases = list(xml.iter("testcase"))
        if not cases or any(list(xml.iter(tag)) for tag in ("skipped", "failure", "error")):
            print("Required claim verification did not pass without skips", file=sys.stderr)
            return 1
    if before != source_identity() or register_bytes != REGISTER.read_bytes():
        print("Sources changed during verification; receipt not written", file=sys.stderr)
        return 1
    value = {
        "contract": "centaur/claim-source-verification/v3",
        "verified_at": datetime.now(UTC).isoformat(),
        "historical_register_sha256": hashlib.sha256(register_bytes).hexdigest(),
        "files": before,
        "tests": nodes,
        "passed_cases": len(cases),
        "skipped_cases": 0,
        "command": ["python", *command[1:4], "src", *command[5:]],
        "source_import": "Pinned and asserted src/khipu/__init__.py before pytest/conftest import",
        "runtime_qualification": "not_requalified",
        "scope": "Current source and named contract tests only; historical live observations remain dated evidence, not current deployment qualification.",
    }
    with receipt_path.open("x") as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    print(f"Wrote {receipt_path}; source catalog unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
