#!/usr/bin/env python3
"""Record one operator authorization for audio to travel.

Akousmata's grant governs metadata fields and explicitly not
audio (`exports.sanitize(..., include_audio=False)`). Audio disclosure is a
separate decision and needs a separate, attributable record.

This writes that record. It does not decide rights: where third-party terms
apply, `--source-terms` names them and the basis names the operator's
attestation, so a reader can see what the disclosure actually rests on.

Usage:
    python3 scripts/record_audio_release.py \
        --station-root <workspace>/station \
        --asset seg_... --record akm_... --audience editorial \
        --content-sha256 <64-hex> --record-sha256 <64-hex> \
        --expires-at <timezone-aware-timestamp> \
        --authorized-by "Synthetic Operator" \
        --basis "..." [--source-terms "..."] [--revoke]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from khipu.audio_release import (  # noqa: E402
    AudioReleaseError,
    record_release,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--station-root", required=True)
    parser.add_argument("--asset", required=True)
    parser.add_argument("--record", required=True)
    parser.add_argument("--audience", required=True)
    parser.add_argument(
        "--authorized-by",
        required=True,
        help="the person authorising it; a disclosure has an author",
    )
    parser.add_argument(
        "--basis", required=True, help="what this authorization rests on, in their words"
    )
    parser.add_argument(
        "--source-terms", help="third-party terms that apply to the source material"
    )
    parser.add_argument(
        "--content-sha256", required=True, help="exact audio SHA-256 (64 hex characters)"
    )
    parser.add_argument(
        "--record-sha256", required=True, help="SHA-256 of canonical sorted compact record JSON"
    )
    parser.add_argument("--expires-at", required=True, help="expiry timestamp with timezone")
    parser.add_argument("--revoke", action="store_true", help="withdraw an existing release")
    args = parser.parse_args()

    root = Path(args.station_root)
    try:
        release = record_release(
            root,
            asset_id=args.asset,
            record_id=args.record,
            audience=args.audience,
            authorized_by=args.authorized_by,
            basis=args.basis,
            source_terms=args.source_terms,
            content_sha256=args.content_sha256,
            record_sha256=args.record_sha256,
            expires_at=args.expires_at,
            revoked=args.revoke,
        )
    except AudioReleaseError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(release.as_dict(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
