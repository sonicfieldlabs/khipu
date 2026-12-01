"""Explicit private workspace reports, independent snapshots, and staged restore.

No implicit workspace discovery, deletion, activation, or replay. Input is an
operator-selected spec of SQLite stores and file trees; tests use fixtures only.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path, PurePosixPath

from .store_snapshot import SnapshotSet

MAX_FILES = 20000
MAX_BYTES = 2 * 1024 * 1024 * 1024
LOCKS = {"writer.lock", "audio.lock", "publication.lock"}
POLICY = {
    "immutable_evidence": "Retain originals, shared/referenced audio, publication intents, journals and frozen artifacts; no age-based deletion.",
    "archive_copies": "Only explicitly selected, digest-bound portable copies use the existing Eval retention workflow; source evidence stays retained.",
    "operational_receipts": "Warn at 100,000 rows or 256 MiB per store. Export an independently frozen snapshot for review. No automatic truncation or deletion; unresolved work is retained.",
    "orphan_candidates": "Report only. Missing metadata is repaired from verified publication intent or an explicit identical re-upload; unknown bytes are preserved.",
    "restore": "Restore into a new staged directory. Preserve identities, inspect owner compatibility and unresolved work, then separately authorize activation. Never replay retained jobs automatically.",
}


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def safe_path(value):
    path = Path(value).absolute()
    for parent in [path, *path.parents]:
        if parent.is_symlink():
            raise ValueError("Maintenance paths cannot contain symlinks")
    return path.resolve()


def spec_value(value):
    if (
        set(value) != {"workspace", "stores", "trees"}
        or not isinstance(value["workspace"], dict)
        or not value["workspace"].get("id")
    ):
        raise ValueError("Spec needs workspace identity and explicit stores/trees")
    names = set()
    paths = []
    for category in ("stores", "trees"):
        if not isinstance(value[category], list) or len(value[category]) > 32:
            raise ValueError("Select at most 32 stores/trees per class")
        for row in value[category]:
            if (
                set(row) != {"name", "path"}
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", row["name"])
                or row["name"] in names
            ):
                raise ValueError("Store/tree names must be unique safe identifiers")
            names.add(row["name"])
            path = safe_path(row["path"])
            if not Path(row["path"]).is_absolute() or not path.exists():
                raise ValueError("Every selected source must be an existing absolute path")
            if (
                category == "stores"
                and not path.is_file()
                or category == "trees"
                and not path.is_dir()
            ):
                raise ValueError("Source type differs from its spec")
            if any(
                path == old or path.is_relative_to(old) or old.is_relative_to(path) for old in paths
            ):
                raise ValueError("Select nonoverlapping sources; exclude SQLite from file trees")
            paths.append(path)
    return value


def tree_inventory(root):
    result = {}
    total = 0
    for folder, directories, filenames in os.walk(root, followlinks=False):
        for name in directories + filenames:
            path = Path(folder) / name
            if path.is_symlink():
                raise ValueError("File trees cannot contain symlinks")
        for name in sorted(filenames):
            if name in LOCKS:
                continue
            path = Path(folder) / name
            if not path.is_file():
                raise ValueError("Only regular recovery files are supported")
            if name.endswith((".sqlite", ".sqlite3", ".db", "-wal", "-shm", "-journal")):
                raise ValueError("SQLite belongs in stores, never a raw copied tree")
            size = path.stat().st_size
            total += size
            if len(result) >= MAX_FILES or total > MAX_BYTES:
                raise ValueError("Recovery tree exceeds aggregate bounds")
            result[path.relative_to(root).as_posix()] = {
                "sha256": sha(path),
                "bytes": size,
                "mode": path.stat().st_mode & 0o777,
            }
    return result


def storage_report(spec):
    spec = spec_value(spec)
    rows = []
    for row in spec["stores"]:
        path = safe_path(row["path"])
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            db.execute("PRAGMA query_only=ON")
            deadline = time.monotonic() + 5
            db.set_progress_handler(
                lambda deadline=deadline: int(time.monotonic() > deadline), 1000
            )
            counts = {}
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ):
                quoted = '"' + name.replace('"', '""') + '"'
                counts[name] = db.execute(f"SELECT count(*) FROM {quoted}").fetchone()[0]
        size = sum(
            p.stat().st_size for p in [path, path.with_name(path.name + "-wal")] if p.exists()
        )
        rows.append(
            {
                "name": row["name"],
                "bytes": size,
                "table_rows": counts,
                "state": "review_storage"
                if size >= 256 * 1024 * 1024 or any(n >= 100000 for n in counts.values())
                else "within_warning_thresholds",
                "consistency": "per_statement_read_only",
                "cleanup_eligible": False,
            }
        )
    trees = []
    for row in spec["trees"]:
        files = tree_inventory(safe_path(row["path"]))
        trees.append(
            {
                "name": row["name"],
                "files": len(files),
                "bytes": sum(r["bytes"] for r in files.values()),
                "cleanup_eligible": False,
            }
        )
    return {
        "contract": "khipu/workspace-maintenance/v1",
        "workspace": spec["workspace"],
        "stores": rows,
        "trees": trees,
        "policy": POLICY,
        "read_only": True,
        "atomic_across_stores": False,
    }


def durable_tree(root):
    for folder, _, filenames in os.walk(root, topdown=False):
        for name in filenames:
            with (Path(folder) / name).open("rb") as stream:
                os.fsync(stream.fileno())
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    fd = os.open(root.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_manifest(path, value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    envelope = {"manifest": value, "sha256": hashlib.sha256(raw).hexdigest()}
    with path.open("xb") as stream:
        stream.write(json.dumps(envelope, indent=2).encode() + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    return envelope


def snapshot_workspace(spec, output):
    spec = spec_value(spec)
    output = safe_path(output)
    if output.exists() or any(output.is_relative_to(safe_path(r["path"])) for r in spec["trees"]):
        raise ValueError("Recovery output must be a new directory outside every source")
    output.mkdir(parents=True, mode=0o700)
    try:
        members = {}
        with SnapshotSet(output / ".snapshots") as snapshots:
            for row in spec["stores"]:
                snap = snapshots.add(row["name"], safe_path(row["path"]))
                name = f"stores/{row['name']}.sqlite3"
                target = output / name
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(snap.path, target)
                target.chmod(0o600)
                members[name] = {
                    "sha256": sha(target),
                    "bytes": target.stat().st_size,
                    "mode": 0o600,
                }
            receipt = snapshots.receipt()
        shutil.rmtree(output / ".snapshots", ignore_errors=True)
        trees = {}
        for row in spec["trees"]:
            root = safe_path(row["path"])
            before = tree_inventory(root)
            (output / "trees" / row["name"]).mkdir(parents=True, exist_ok=True)
            for relative, entry in before.items():
                name = f"trees/{row['name']}/{relative}"
                target = output / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / relative, target)
                target.chmod(entry["mode"])
                if sha(target) != entry["sha256"]:
                    raise ValueError("Source changed while copying")
                members[name] = entry
            if tree_inventory(root) != before:
                raise ValueError("Source tree changed during recovery capture")
            trees[row["name"]] = {"source": str(root), "files": len(before)}
        if len(members) > MAX_FILES or sum(r["bytes"] for r in members.values()) > MAX_BYTES:
            raise ValueError("Recovery bundle exceeds aggregate bounds")
        for name in members:
            with (output / name).open("rb") as stream:
                os.fsync(stream.fileno())
        manifest = {
            "contract": "khipu/workspace-recovery/v1",
            "workspace": spec["workspace"],
            "members": members,
            "stores": receipt,
            "trees": trees,
            "sources": spec,
            "atomic_across_stores": False,
            "activated": False,
            "replay_authorized": False,
            "policy": POLICY,
        }
        envelope = write_manifest(output / "manifest.json", manifest)
        durable_tree(output)
        return envelope
    except BaseException:
        # Only this newly created, incomplete recovery output is discarded.
        shutil.rmtree(output)
        raise


def verify_bundle(bundle):
    bundle = safe_path(bundle)
    manifest_path = safe_path(bundle / "manifest.json")
    if manifest_path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Recovery manifest exceeds bound")
    envelope = json.loads(manifest_path.read_bytes())
    value = envelope["manifest"]
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    if (
        hashlib.sha256(raw).hexdigest() != envelope["sha256"]
        or value["contract"] != "khipu/workspace-recovery/v1"
    ):
        raise ValueError("Recovery manifest identity mismatch")
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name) for name in value["trees"]):
        raise ValueError("Invalid recovery tree name")
    members = value["members"]
    if len(members) > MAX_FILES or sum(r["bytes"] for r in members.values()) > MAX_BYTES:
        raise ValueError("Recovery bundle exceeds aggregate bounds")
    for name, entry in members.items():
        relative = PurePosixPath(name)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or str(relative) != name
            or relative.parts[0] not in {"stores", "trees"}
        ):
            raise ValueError("Unsafe recovery member")
        path = safe_path(bundle / name)
        if path.stat().st_size != entry["bytes"] or sha(path) != entry["sha256"]:
            raise ValueError("Recovery member identity mismatch")
    actual = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()}
    if actual != set(members) | {"manifest.json"}:
        raise ValueError("Recovery bundle has unlisted members")
    return envelope


def restore_workspace(bundle, output):
    bundle, output = safe_path(bundle), safe_path(output)
    envelope = verify_bundle(bundle)
    if output.exists() or output.is_relative_to(bundle):
        raise ValueError("Restore requires a new directory outside the bundle")
    output.mkdir(parents=True, mode=0o700)
    try:
        for name in envelope["manifest"]["trees"]:
            (output / "trees" / name).mkdir(parents=True, exist_ok=True)
        for name, entry in envelope["manifest"]["members"].items():
            target = output / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bundle / name, target)
            target.chmod(entry["mode"] & 0o777)
            if sha(target) != entry["sha256"]:
                raise ValueError("Restore identity mismatch")
        # Recheck source bundle as well: no successful restore from a moving input.
        if verify_bundle(bundle) != envelope:
            raise ValueError("Recovery bundle changed during restore")
        (output / "manifest.json").write_text(json.dumps(envelope, indent=2) + "\n")
        verify_bundle(output)
        durable_tree(output)
        return {
            "status": "restored_staged",
            "workspace": envelope["manifest"]["workspace"],
            "manifest_sha256": envelope["sha256"],
            "members_verified": len(envelope["manifest"]["members"]),
            "atomic_across_stores": False,
            "activated": False,
            "replayed": False,
        }
    except BaseException:
        shutil.rmtree(output)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("report", "snapshot"):
        command = commands.add_parser(name)
        command.add_argument("--spec", type=Path, required=True)
        if name == "snapshot":
            command.add_argument("--output", type=Path, required=True)
    restore = commands.add_parser("restore")
    restore.add_argument("--bundle", type=Path, required=True)
    restore.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "restore":
        result = restore_workspace(args.bundle, args.output)
    else:
        spec = json.loads(args.spec.read_text())
        result = (
            storage_report(spec)
            if args.command == "report"
            else snapshot_workspace(spec, args.output)
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
