#!/usr/bin/env python3
"""Write a private pilot starter manifest, or inspect supplied private evidence.

uv run --locked python scripts/check_eval_pilot.py --template --out /private/new.json
uv run --locked python scripts/check_eval_pilot.py --manifest /private/pilot.json --out /private/new-report.json
No private files belong in Git. Neither mode admits execution or qualification.
"""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from khipu.benchmark.pilot_preflight import Manifest, inspect, template  # noqa: E402


def external(path: Path) -> Path:
    path = path.expanduser().resolve()
    if path == ROOT or path.is_relative_to(ROOT):
        raise ValueError("Private pilot files must stay outside the Khipu checkout")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--template", action="store_true")
    mode.add_argument("--manifest", type=Path)
    parser.add_argument(
        "--out", type=Path, required=True, help="new private file outside the checkout"
    )
    args = parser.parse_args()
    try:
        output = external(args.out)
        if output.exists():
            raise ValueError("Output must be new")
        if args.template:
            value = template()
        else:
            source = external(args.manifest)
            if source.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("Manifest too large")
            manifest = Manifest.model_validate_json(source.read_bytes())
            value = inspect(source.parent, manifest)
        output.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write(json.dumps(value, indent=2) + "\n")
    except (OSError, ValueError):
        raise SystemExit(
            "Pilot preparation refused: invalid manifest, changed/missing evidence or unsafe private path. No qualification occurred."
        ) from None
    print("Private preparation file written. Execution and scientific qualification remain closed.")


if __name__ == "__main__":
    main()
