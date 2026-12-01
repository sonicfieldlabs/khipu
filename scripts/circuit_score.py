#!/usr/bin/env python3
"""Compile a circuit score (a LISTENING.md with a khipu-circuit-v1 block).

    python scripts/circuit_score.py <LISTENING.md>            # its digests
    python scripts/circuit_score.py <LISTENING.md> --options  # the run options it sets

Prints JSON. It starts nothing and adopts nothing: adopting a score, and running it, are the
operator's.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khipu.circuit_score import ScoreError, check_sources, compile_score, run_options  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("score", type=Path)
    parser.add_argument(
        "--options", action="store_true", help="print the run options the score sets"
    )
    args = parser.parse_args()
    try:
        score, _, digests = compile_score(args.score)
        sources = check_sources(score)
        value = {
            "title": score.title,
            "purpose": score.purpose,
            "stations": [source.id for source in sources],
            **digests,
        }
        if args.options:
            value["options"] = run_options(score, digests)
    except (ScoreError, OSError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(value, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
