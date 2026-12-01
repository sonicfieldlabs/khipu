"""Regenerate the Listening Station contract fixtures from the synthetic receipts.

The receipts are constructed, not executed; the outputs are what
``khipu.station_projection`` makes of them. The Listening Station copies these
files as its parity fixtures, so a change here is a contract change there.

    python3 scripts/refresh_station_fixtures.py          # write
    python3 scripts/refresh_station_fixtures.py --check  # fail if stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from khipu.station_projection import Receipts, sessions, timeline  # noqa: E402

ROOT = REPO / "docs" / "contracts" / "station" / "fixtures"
TIMELINES = {"swarm": "swarm:swarm-synthetic", "run": "run:run-synthetic-a"}


def receipts() -> Receipts:
    raw = json.loads((ROOT / "receipts.synthetic.json").read_text(encoding="utf-8"))
    return Receipts(**{k: v for k, v in raw.items() if k != "note"})


def outputs() -> dict[str, str]:
    value = receipts()
    files = {"sessions.synthetic.json": sessions(value)}
    for name, key in TIMELINES.items():
        files[f"timeline.{name}.synthetic.json"] = timeline(receipts(), key)
    return {
        name: json.dumps(body, indent=2, ensure_ascii=False) + "\n" for name, body in files.items()
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stale = []
    for name, text in outputs().items():
        path = ROOT / name
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            path.write_text(text, encoding="utf-8")
            print(name)
    if stale:
        print(
            "stale: " + ", ".join(stale) + "; run scripts/refresh_station_fixtures.py",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
