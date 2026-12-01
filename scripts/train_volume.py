#!/usr/bin/env python3
"""Report an attached Train volume's identity and print the matching `[train]` settings.

    uv run --locked python scripts/train_volume.py --root /Volumes/khipu-train/train \
        --image /path/to/khipu-train.sparsebundle [--owner-root DIR] [--floor-bytes N]

Read-only: it runs `diskutil info`, `hdiutil info` and a free-space read, creates nothing and
never asks for or handles a passphrase. It prints each fact Train checks on every access and,
when all of them hold, the stack.toml block. The floors are the operator's decision; the
printed values are the ones passed with --floor-bytes, not a recommendation.
"""

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--root", type=Path, required=True, help="the train/ directory on the volume"
    )
    parser.add_argument("--image", type=Path, required=True, help="the encrypted sparsebundle")
    parser.add_argument("--owner-root", type=Path, help="Khipu's station root, for its free space")
    parser.add_argument("--floor-bytes", type=int, help="the same floor for all three, in bytes")
    args = parser.parse_args()
    mount = args.root.parent
    facts = dict(root=str(args.root), mount=str(mount), image=str(args.image))
    try:
        info = plistlib.loads(
            subprocess.check_output(["diskutil", "info", "-plist", str(mount)], timeout=5)
        )
    except (subprocess.SubprocessError, OSError):
        info = {}
    images = plistlib.loads(subprocess.check_output(["hdiutil", "info", "-plist"], timeout=5))
    entries = [
        i
        for i in images.get("images", [])
        if Path(i.get("image-path", "")).resolve() == args.image.resolve()
    ]
    bound = [
        e
        for i in entries
        for e in i.get("system-entities", [])
        if e.get("mount-point") == str(mount) and e.get("dev-entry") == info.get("DeviceNode")
    ]
    facts.update(
        volume_uuid=info.get("VolumeUUID"),
        filesystem=info.get("FilesystemType"),
        mounted_at=info.get("MountPoint"),
        image_attached=len(entries) == 1,
        image_encrypted=bool(entries) and entries[0].get("image-encrypted") is True,
        image_serves_this_mount=len(bound) == 1,
        root_is_directory=args.root.is_dir(),
        mount_parent_writable=os.access(mount.parent, os.W_OK),
        free_bytes=dict(
            volume=shutil.disk_usage(args.root).free if args.root.is_dir() else None,
            backing=shutil.disk_usage(args.image.parent).free
            if args.image.parent.is_dir()
            else None,
            owner=shutil.disk_usage(args.owner_root).free if args.owner_root else None,
        ),
    )
    ready = (
        facts["filesystem"] == "apfs"
        and facts["mounted_at"] == str(mount)
        and facts["image_attached"]
        and facts["image_encrypted"]
        and facts["image_serves_this_mount"]
        and facts["root_is_directory"]
        and args.root.name == "train"
        and not facts["mount_parent_writable"]
    )
    facts["qualifies"] = ready
    print(json.dumps(facts, indent=2))
    if not ready:
        print("\nNot a qualified Train volume; Train would refuse it.", file=sys.stderr)
        return 1
    floor = args.floor_bytes
    print(
        "\n[train]\n"
        f'data_root = "{args.root.resolve()}"\n'
        f'image = "{args.image.resolve()}"\n'
        f'volume_uuid = "{facts["volume_uuid"]}"\n'
        + (
            f"min_free_bytes = {floor}\nmin_backing_free_bytes = {floor}\nmin_owner_free_bytes = {floor}\n"
            if floor
            else "# Set min_free_bytes, min_backing_free_bytes and min_owner_free_bytes (bytes).\n"
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
