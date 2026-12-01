#!/usr/bin/env python3
"""Export a workspace's histories as ``centaur/history-export/v1``.

The artifact ships with Khipu's history so a reader can see what the
instrument did, not only the cases chosen for publication. That makes the
disclosure question sharper than for a case bundle: a history is everything,
including the runs that failed, the sources that were refused, and the paths
this machine happens to use.

So the rule here is inverted. A case bundle selects and then scrubs; this
exporter **allows only fields it recognises**, and anything it does not
recognise is dropped rather than passed through. A new column in a future
schema therefore arrives absent rather than exposed.

Audio never travels here at all, under any grant. A history is metadata; the
media path is the publication case.

Usage:
    python3 scripts/export_history.py --workspace <workspace-dir> --out ./history
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from khipu.disclosure_policy import (  # noqa: E402
    EDITORIAL_DECISION,
    DisclosureError,
    check_editorial_decision,
)
from khipu.export_safety import checked_directory, digest, promote_new_directory  # noqa: E402
from khipu.store_snapshot import SnapshotSet  # noqa: E402

CONTRACT = "centaur/history-export/v1"

# Every field that may leave. Anything else is dropped, including fields added
# later, which is the point: an allowlist fails closed.
ALLOWED = {
    "runs": [
        "id",
        "kind",
        "status",
        "created_at",
        "updated_at",
        "completed_at",
        "route_preset",
        "listening_mode",
        "source_kind",
        "retention_mode",
        "initiator_class",
    ],
    "programs": [
        "id",
        "swarm_id",
        "role",
        "name",
        "kind",
        "status",
        "created_at",
        "updated_at",
        "cycle",
        "step",
        "stopping_reason",
    ],
    "akousmata": [
        "akousma_id",
        "created_at",
        "originating_app",
        "source_type",
        "origin",
        "record_class",
        "listening_count",
        "disagreement_count",
        "honest_absence_count",
        "route_decision_count",
        "stop_decision_count",
    ],
}

# Khipu's control tables keep one JSON document per row in a `payload`
# column. An allowlisted name that is not a top-level key of that document is
# read from the path given here; a name with no path and no key stays absent.
# Nothing else in the document leaves.
PAYLOAD_PATHS = {
    "runs": {
        "route_preset": ("options", "source", "route_preset"),
        "listening_mode": ("options", "source", "listening_mode"),
        "source_kind": ("options", "source", "kind"),
        "retention_mode": ("options", "retention_mode"),
    },
    "programs": {
        "role": ("plan", "role"),
        "name": ("plan", "name"),
        "kind": ("plan", "kind"),
    },
}

DISCLOSURE = [
    (re.compile(r"(?i)(?:/(?:Users|home)/|[A-Z]:[\\/])"), "an absolute home path"),
    (re.compile(r"\b[A-Za-z0-9-]+\.ts\.net\b"), "a Tailnet hostname"),
    (
        re.compile(r"\b(?:100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|192\.168)\.\d{1,3}\.\d{1,3}\b"),
        "a private address",
    ),
    (re.compile(r"(?i)\b(api[_-]?key|bearer|authorization)\b\s*[:=]"), "a credential"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{10,}"), "a Google API key"),
    (
        re.compile(r"(?i)\.(?:wav|flac|mp3|ogg|opus|aif|aiff|m4a|aac|webm|mp4)\b"),
        "an audio filename",
    ),
]

DICTIONARY = {
    "runs": "One admitted listening operation. status is Khipu's, not a judgement of the account.",
    "programs": "A chain, loop or Swarm role. Names are neutral type labels; private names and stopping prose are not exported. Status remains the recorded status. A role is a scaffold, not a separate model.",
    "akousmata": "One retained record's metadata. Counts are of entries, not of findings; a "
    "disagreement count of zero means none was recorded, not that there was agreement.",
}


def _from_payload(name: str, document: dict) -> dict:
    """Project one stored JSON document onto the allowlist. Fails closed: a
    field that is neither a top-level key nor a named path is left out."""
    out = {}
    for field in ALLOWED[name]:
        if field in document:
            out[field] = document[field]
            continue
        value: object = document
        for key in PAYLOAD_PATHS.get(name, {}).get(field, ()):
            value = value.get(key) if isinstance(value, dict) else None
        if value is not document and value is not None:
            out[field] = value
    return _safe_fields(name, out)


def _safe_fields(name: str, row: dict) -> dict:
    """Typed local projection, never a scrubbed copy of user-authored labels."""
    out = {}
    for field, value in row.items():
        if value is None:
            continue
        if name == "programs" and field == "name":
            kind = row.get("kind")
            out[field] = {
                "chain": "Chain program",
                "loop": "Loop program",
                "swarm": "Swarm program",
            }.get(kind if isinstance(kind, str) else "", "Listening program")
        elif name == "programs" and field == "stopping_reason":
            out[field] = "Private stopping detail omitted"
        elif field in {"cycle", "step"} or field.endswith("_count"):
            if type(value) is not int or value < 0:
                raise ValueError(f"invalid history count: {name}.{field}")
            out[field] = value
        elif not isinstance(value, str) or len(value) > 256:
            raise ValueError(f"invalid history scalar: {name}.{field}")
        else:
            out[field] = value
    return out


def _table(conn: sqlite3.Connection, name: str) -> list[dict]:
    try:
        columns = {row[1] for row in conn.execute(f"pragma table_info({name})")}
    except sqlite3.Error:
        return []
    if not columns:
        return []
    if "payload" in columns:
        rows = conn.execute(f"SELECT payload FROM {name}").fetchall()
        out = []
        for (payload,) in rows:
            try:
                document = json.loads(payload) if isinstance(payload, str) else None
            except ValueError:
                document = None
            if not isinstance(document, dict):
                raise ValueError(f"malformed history receipt in {name}; export refused")
            out.append(_from_payload(name, document))
        return out
    keep = [c for c in ALLOWED[name] if c in columns]
    if not keep:
        return []
    rows = conn.execute(f"SELECT {', '.join(keep)} FROM {name}").fetchall()
    return [_safe_fields(name, dict(zip(keep, row, strict=True))) for row in rows]


def build(workspace: Path) -> dict:
    workspace = Path(workspace).resolve()
    sections: dict[str, list[dict]] = {}
    sources = {
        "akousmata": workspace / "akousmata" / "index.sqlite",
        "runs": workspace / "station" / "control" / "control.sqlite3",
        "programs": workspace / "station" / "control" / "programs.sqlite3",
    }
    missing = []
    with SnapshotSet() as snaps:
        for name, path in sources.items():
            if not path.is_file():
                missing.append(name)
                continue
            # Freeze first, read second. See store_snapshot for why.
            snapshot = snaps.add(name, path)
            conn = snapshot.connect()
            try:
                sections[name] = _table(conn, name)
            finally:
                conn.close()
        extraction = snaps.receipt()

    return {
        "contract": CONTRACT,
        "exported_at": datetime.now(UTC).isoformat(),
        "producer": producer(),
        "workspace": workspace.name,
        "extraction": extraction,
        "disclosure": {
            "audience": "local",
            "publication_authorized": False,
            "limitation": "This history is a local inspection export. Shared history requires a separate scoped disclosure workflow.",
            "rule": "typed allowlist; program labels are neutral type labels and private stopping prose is omitted",
            "audio_included": False,
            "audio_note": "A history carries no media under any grant. Media travels only in a publication case.",
            "absent_sections": sorted(missing),
            "absent_reason": "the store is not present in this workspace; absence here is not a claim that the records never existed",
        },
        "data_dictionary": DICTIONARY,
        "counts": {name: len(rows) for name, rows in sections.items()},
        "sections": sections,
    }


def producer() -> dict:
    """Who made this bundle. The artifact must be able to say which Khipu instance it
    shows: the snapshot the v28 evidence came from and the one that exported
    this are different programs, and a colophon that names only one is wrong
    about the other."""
    import subprocess
    import tomllib

    version = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["version"]
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True
            ).stdout.strip()
        )
    except Exception:
        commit, dirty = None, None
    return {
        "system": "Khipu",
        "version": version,
        "commit": commit,
        "tree_dirty": dirty,
        "exporter": Path(__file__).name,
        "exporter_contract": CONTRACT,
    }


EDITORIAL_LIMITATION = (
    "Written for a named editorial audience under an approved decision over exactly this "
    "content. It is not a public licence, and a decision withdrawn later does not recall it."
)


def editorial_scope(bundle: dict) -> dict:
    """What an editorial approval of a history binds: its substance, not its clocks."""
    substance = {
        k: bundle[k] for k in ("producer", "workspace", "data_dictionary", "counts", "sections")
    }
    return {
        "history": bundle["workspace"],
        "counts": bundle["counts"],
        "content_sha256": digest(substance),
    }


def make_editorial(bundle: dict, decision: Path) -> dict:
    """Bind a local history to an approved editorial decision, or refuse."""
    made_by = bundle["producer"]
    if not made_by.get("commit") or made_by.get("tree_dirty") is not False:
        raise DisclosureError("an editorial history names a committed, clean Khipu")
    receipt = check_editorial_decision(decision, editorial_scope(bundle))
    bundle["disclosure"] = {
        **bundle["disclosure"],
        "audience": "editorial",
        "publication_authorized": True,
        "decision": receipt,
        "limitation": EDITORIAL_LIMITATION,
    }
    return bundle


def editorial_proposal(bundle: dict) -> dict:
    return {
        "contract": EDITORIAL_DECISION,
        "audience": "editorial",
        "state": "unapproved",
        "revision": 1,
        "decision_id": "",
        "authorized_by": "",
        "reviewer": "",
        "basis": "",
        "authorized_at": "",
        "expires_at": "",
        "scope": editorial_scope(bundle),
    }


def check_disclosure(bundle: dict) -> list[str]:
    text = json.dumps(bundle, ensure_ascii=False)
    return [why for pattern, why in DISCLOSURE if pattern.search(text)]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--out")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--audience",
        default="local",
        choices=["local", "editorial"],
        help="local by default; editorial needs --decision, an approved decision for this exact history",
    )
    parser.add_argument(
        "--decision",
        type=Path,
        help="an approved editorial disclosure decision for this exact history",
    )
    parser.add_argument(
        "--prepare-editorial-decision",
        type=Path,
        help="write the unapproved decision for this exact history to a new file, and nothing else",
    )
    args = parser.parse_args()
    if not args.out and not args.dry_run:
        parser.error("--out is required unless --dry-run is given")

    bundle = build(Path(args.workspace))
    if args.prepare_editorial_decision:
        target = args.prepare_editorial_decision.expanduser().absolute()
        checked_directory(target.parent)
        with open(target, "x") as handle:
            handle.write(json.dumps(editorial_proposal(bundle), indent=2) + "\n")
        print(f"wrote {target}; approve it, then export with --audience editorial --decision")
        return 0
    if args.audience == "editorial":
        if not args.decision:
            parser.error("--audience editorial needs --decision")
        bundle = make_editorial(bundle, args.decision)
    problems = check_disclosure(bundle)
    if problems:
        raise SystemExit("Refusing to write: " + ", ".join(sorted(set(problems))))

    text = json.dumps(bundle, indent=2, ensure_ascii=False) + "\n"
    if args.dry_run:
        print(
            json.dumps(
                {k: bundle[k] for k in ("contract", "workspace", "counts", "disclosure")}, indent=2
            )
        )
        return 0
    out = Path(args.out).absolute()
    checked_directory(out.parent)
    if out.exists() or out.is_symlink():
        raise DisclosureError("history output must be a new directory")
    with tempfile.TemporaryDirectory(prefix=".centaur-history-", dir=out.parent) as temporary:
        (Path(temporary) / "history-export.json").write_text(text, encoding="utf-8")
        promote_new_directory(Path(temporary), out)
    path = out / "history-export.json"
    print(f"wrote {path}: " + ", ".join(f"{n}={c}" for n, c in bundle["counts"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
