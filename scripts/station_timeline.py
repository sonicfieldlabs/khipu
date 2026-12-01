#!/usr/bin/env python3
"""Project a workspace's retained receipts into Listening Station timelines.

Phase T1 tool. It freezes each store with ``store_snapshot`` before reading, builds
every session's timeline with ``khipu.station_projection``, and prints counts. It
serves nothing and changes nothing.

    python3 scripts/station_timeline.py --workspace <workspace-dir>
    python3 scripts/station_timeline.py --workspace <dir> --session loop:<id> --out /new/file.json

``--out`` writes one timeline to a new file outside this repository, for local
Station development. Events carry no content, but the file still names private
record and run identities, so it is refused inside the checkout and never
overwrites.

Record visibility is **not** applied here: this tool reads record metadata columns
from a frozen copy of the workspace's Akousmata index (no summaries, no tags). The
live Station routes read records through Khipu's visibility-filtered path instead.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from khipu.station_projection import (  # noqa: E402
    STORES,
    Receipts,
    read_payloads,
    sessions,
    timeline,
)
from khipu.store_snapshot import SnapshotSet  # noqa: E402

RECORD_COLUMNS = (
    "akousma_id",
    "created_at",
    "source_type",
    "revision_of",
    "listening_count",
    "disagreement_count",
    "honest_absence_count",
)


def load(workspace: Path) -> tuple[Receipts, dict]:
    receipts = Receipts()
    stored = {}
    with SnapshotSet() as snaps:
        opened = {}
        for name, (relative, table) in STORES.items():
            path = workspace / relative
            if not path.is_file():
                receipts.problems.append({"locator": relative, "reason": "store absent"})
                continue
            if relative not in opened:
                opened[relative] = snaps.add(relative, path).connect()
            rows = read_payloads(opened[relative], table, name, receipts.problems)
            setattr(receipts, name, rows)
            stored[name] = len(rows)
        index = workspace / "akousmata" / "index.sqlite"
        if index.is_file():
            conn = snaps.add("akousmata", index).connect()
            columns = {row[1] for row in conn.execute("pragma table_info(akousmata)")}
            keep = [c for c in RECORD_COLUMNS if c in columns]
            receipts.records = [
                dict(zip(keep, row, strict=True))
                for row in conn.execute(f"SELECT {', '.join(keep)} FROM akousmata")
            ]
            stored["records"] = len(receipts.records)
        for conn in opened.values():
            conn.close()
    return receipts, stored


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--session", help="one session key, e.g. loop:<id>")
    parser.add_argument("--out", type=Path, help="write that session's timeline to a new file")
    args = parser.parse_args()
    if args.out and not args.session:
        parser.error("--out needs --session")
    workspace = args.workspace.expanduser().resolve()
    receipts, stored = load(workspace)
    index = sessions(receipts)

    if args.session:
        value = timeline(receipts, args.session)
        if args.out:
            out = args.out.expanduser().absolute()
            if out.resolve().is_relative_to(REPO):
                raise SystemExit("Refusing to write private identities inside the Khipu checkout")
            if out.exists() or out.is_symlink():
                raise SystemExit("Refusing to overwrite an existing file")
            out.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"wrote {out}")
        print(json.dumps({k: value[k] for k in ("session", "counts", "lanes")}, indent=2))
        print(f"boundaries={len(value['boundaries'])} problems={len(value['problems'])}")
        return 0

    totals = Counter()
    failed = []
    boundary_kinds = Counter()
    for row in index["sessions"]:
        try:
            value = timeline(receipts, row["key"])
        except (KeyError, ValueError) as exc:
            failed.append((row["key"], str(exc)[:200]))
            continue
        totals[row["kind"]] += 1
        totals["events"] += value["counts"]["events"]
        totals["problems"] += len(value["problems"])
        boundary_kinds.update(b["kind"] for b in value["boundaries"])
    print(
        json.dumps(
            {
                "stores": stored,
                "sessions": index["counts"],
                "timelines_built": {k: totals[k] for k in index["counts"]},
                "events_across_timelines": totals["events"],
                "boundaries_by_kind": dict(boundary_kinds),
                "problems_across_timelines": totals["problems"],
                "store_problems": receipts.problems,
                "failed": failed,
                "record_visibility": "not applied by this tool; Khipu's live routes apply Oída's archive visibility",
            },
            indent=2,
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
