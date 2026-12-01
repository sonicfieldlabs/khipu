#!/usr/bin/env python3
"""Check Python/Node prerequisites without installing or opening application data."""

import json
import re
import shutil
import subprocess
import sys


def main():
    problems = []
    if sys.version_info < (3, 12):  # noqa: UP036 - preflight runs before the supported environment exists
        problems.append("Khipu requires Python 3.12 or newer; select the project .venv interpreter")
    node = shutil.which("node")
    version = None
    if node:
        result = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=5)
        match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)\s*", result.stdout)
        if result.returncode == 0 and match:
            version = tuple(int(part) for part in match.groups())
    if version is None or not (((20, 19, 0) <= version < (21, 0, 0)) or version >= (22, 12, 0)):
        problems.append("The locked Vite cohort requires Node 20.19+ within 20.x, or Node 22.12+")
    print(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "node": list(version) if version else None,
                "status": "ready" if not problems else "unavailable",
                "problems": problems,
                "scope": "Tool versions only; no owner or runtime qualification",
            },
            indent=2,
        )
    )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
