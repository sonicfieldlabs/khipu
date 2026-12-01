#!/usr/bin/env python3
"""Prepare, write, list and copy editorial publications (`telar/station-publication/v1`).

A publication is one session written for a named editorial audience, under Akousmata's record
grants, exact audio releases and an approved editorial decision (see
src/khipu/station_publication.py). Khipu writes it, because only the running Khipu can ask the
owners; this tool drives that and copies a finished publication out.

    # 1. The unapproved decision for the session's exact projection (writes a new file):
    python3 scripts/export_station_publication.py prepare --session loop:<id> \\
        [--reviewer-group <group>] [--no-audio] --out decision.json

    # 2. Review decision.json: its "review" block lists records without a grant and sounds
    #    needing an audio release (scripts/record_audio_release.py takes the exact values).
    #    Fill decision_id, authorized_by, reviewer, basis, authorized_at, expires_at; set
    #    state to "approved". Any change to the session after this needs a new prepare.

    # 3. Write it inside Khipu's Station state:
    python3 scripts/export_station_publication.py publish --session loop:<id> \\
        [--reviewer-group <group>] [--no-audio] --decision decision.json

    # 4. List and copy out, verifying the copy:
    python3 scripts/export_station_publication.py list --workspace <dir>
    python3 scripts/export_station_publication.py copy --workspace <dir> --publication <name> --to <new dir>

prepare and publish talk to Khipu on loopback only, with the workspace and generation headers
Khipu requires, read from its /runtime.json.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from khipu.export_safety import checked_directory, promote_new_directory  # noqa: E402
from khipu.station_publication import PublicationError, verify_publication  # noqa: E402


def _khipu(origin: str, path: str, body: dict | None = None) -> dict:
    from urllib.parse import urlsplit

    if urlsplit(origin).hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("--khipu must be a loopback origin")
    with urllib.request.urlopen(f"{origin}/runtime.json", timeout=15) as response:
        runtime = json.load(response)
    workspace = runtime.get("workspace") or {}
    request = urllib.request.Request(
        f"{origin}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method="POST" if body is not None else "GET",
        headers={
            "Content-Type": "application/json",
            "X-Khipu-Workspace": str(workspace.get("id", "")),
            "X-Khipu-Generation": str(workspace.get("generation", "")),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:600]
        raise SystemExit(f"Khipu refused ({exc.code}): {detail}") from None


def _request(args) -> dict:
    value = {"session": args.session, "include_audio": not args.no_audio}
    if args.reviewer_group:
        value["reviewer_group"] = args.reviewer_group
    return value


def _new_file(path: Path, value: dict) -> None:
    path = path.expanduser().absolute()
    checked_directory(path.parent)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "publish"):
        command = commands.add_parser(name)
        command.add_argument("--khipu", "--telar", dest="khipu", default="http://127.0.0.1:5288")
        command.add_argument("--session", required=True)
        command.add_argument("--reviewer-group")
        command.add_argument("--no-audio", action="store_true")
        if name == "prepare":
            command.add_argument("--out", required=True, type=Path)
        else:
            command.add_argument("--decision", required=True, type=Path)
    listing = commands.add_parser("list")
    listing.add_argument("--workspace", required=True, type=Path)
    copying = commands.add_parser("copy")
    copying.add_argument("--workspace", required=True, type=Path)
    copying.add_argument("--publication", required=True)
    copying.add_argument("--to", required=True, type=Path)
    args = parser.parse_args()

    if args.command == "prepare":
        decision = _khipu(args.khipu, "/api/owner/station/publications/prepare", _request(args))
        _new_file(args.out, decision)
        review = decision.get("review", {})
        print(
            f"wrote {args.out}: {review.get('events')} events, "
            f"{review.get('sounds_included')} sounds included, "
            f"{len(review.get('records_without_grant', []))} records without a grant, "
            f"{len(review.get('sounds_needing_release', []))} sounds needing a release"
        )
        return 0
    if args.command == "publish":
        decision = json.loads(args.decision.read_text())
        made = _khipu(
            args.khipu, "/api/owner/station/publications", {**_request(args), "decision": decision}
        )
        print(json.dumps(made, indent=2))
        return 0

    root = args.workspace.expanduser().resolve() / "station" / "feed" / "publications"
    if args.command == "list":
        for directory in sorted(root.iterdir() if root.is_dir() else []):
            if directory.is_dir() and not directory.name.startswith("."):
                try:
                    manifest = verify_publication(directory)
                    print(directory.name, manifest["session"]["key"], manifest["counts"])
                except (PublicationError, OSError, ValueError, KeyError) as exc:
                    print(directory.name, "INVALID", exc)
        return 0
    source = root / args.publication
    if source.parent != root or not source.is_dir():
        raise SystemExit("No such publication")
    manifest = verify_publication(source)
    destination = args.to.expanduser().absolute()
    checked_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise SystemExit("Refusing to overwrite: --to must be a new directory")
    with tempfile.TemporaryDirectory(prefix=".station-publication-", dir=destination.parent) as tmp:
        staging = Path(tmp) / "copy"
        shutil.copytree(source, staging, symlinks=False)
        verify_publication(staging)
        promote_new_directory(staging, destination)
    verify_publication(destination)
    print(
        f"copied and verified: {len(manifest['files'])} files, session {manifest['session']['key']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
