#!/usr/bin/env python3
"""Probe the streams of Khipu's station catalogue; network access is explicit.

The catalogue comes from the source registry (`khipu/sources/v3`), which is authored from the
reading of each source's terms; a probe reports on the streams and changes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from khipu.public_fetch import PublicFetcher  # noqa: E402

AUDIO_TYPES = {
    "audio/mpeg",
    "audio/aac",
    "audio/aacp",
    "audio/x-aac",
    "audio/mp3",
    "audio/ogg",
    "application/ogg",
}


def inspect(value: dict, *, network: bool) -> dict:
    result = {
        "id": value["id"],
        "url": value["url"],
        "check_status": "unchecked",
        "checked_at": None,
        "content_type": None,
        "final_url": None,
        "error": None,
    }
    if not network:
        return result
    result["checked_at"] = datetime.now(UTC).isoformat()
    try:
        response = PublicFetcher().get(value["url"], limit=256 * 1024, stream_seconds=2)
        if response.content_type not in AUDIO_TYPES or not response.data:
            raise ValueError("unsupported or empty audio response")
        result.update(
            check_status="ok",
            content_type=response.content_type,
            final_url=response.url,
        )
    except (OSError, ValueError, TimeoutError) as exc:
        result.update(check_status="failed", error=str(exc)[:240])
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--network",
        action="store_true",
        help="Perform bounded public network checks; omitted means dry-run",
    )
    args = parser.parse_args()
    from khipu.source_inputs import RADIOS

    results = [inspect(row, network=args.network) for row in RADIOS]
    print(
        json.dumps(
            {
                "contract": "centaur/radio-check-report/v1",
                "mode": "network" if args.network else "dry-run",
                "results": results,
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
