#!/usr/bin/env python3
"""Score a research-context study run, write its blind review packet, or report reviewer agreement.

uv run --locked python scripts/check_research_study.py score --protocol P.json --run R.json --out /private/report.json
uv run --locked python scripts/check_research_study.py packet --protocol P.json --run R.json --seed 21 \
    --out /private/packet.json --key-out /private/packet-key.json
uv run --locked python scripts/check_research_study.py agreement --packet /private/packet.json \
    --judgments /private/judgments.json --out /private/agreement.json

Never runs an owner, a model or a listener. Outputs are new private files outside this checkout.
Scores are structural; listening quality, relevance and usefulness stay with blind human review.
"""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from khipu.benchmark.research_study import (  # noqa: E402
    Judgments,
    Protocol,
    agreement,
    review_packet,
    score,
)

LIMIT = 64 * 1024 * 1024


def external(path: Path) -> Path:
    path = path.expanduser().resolve()
    if path == ROOT or path.is_relative_to(ROOT):
        raise ValueError("Study files stay outside the Khipu checkout")
    return path


def load(path: Path):
    source = external(path)
    if source.stat().st_size > LIMIT:
        raise ValueError("Study file too large")
    return json.loads(source.read_bytes())


def write(path: Path, value) -> None:
    output = external(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("mode", choices=["score", "packet", "agreement"])
    parser.add_argument("--protocol", type=Path)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--packet", type=Path)
    parser.add_argument("--judgments", type=Path)
    parser.add_argument("--seed", type=int, default=21)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key-out", type=Path)
    args = parser.parse_args()
    try:
        if args.mode in ("score", "packet"):
            protocol = Protocol.model_validate(load(args.protocol))
            run = load(args.run)
            if args.mode == "score":
                write(args.out, score(protocol, run))
            else:
                if args.key_out is None:
                    raise ValueError("Keep the unblinding key in its own file")
                packet, key = review_packet(protocol, run, args.seed)
                write(args.out, packet)
                write(args.key_out, key)
        else:
            packet = load(args.packet)
            write(args.out, agreement(packet, Judgments.model_validate(load(args.judgments))))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(
            f"Research study refused: {type(exc).__name__}. Nothing was scored or published."
        ) from None
    print("Written. Structural scores only; human review and any quality claim remain separate.")


if __name__ == "__main__":
    main()
