# Train custody: provisioning the encrypted volume

Train keeps private payloads (intake audio, transforms, ties, receipts) only on an
encrypted APFS sparsebundle that the operator creates, unlocks and removes. Khipu never
creates the image, never asks for its passphrase and never falls back to an internal
directory. This page is the operator's procedure for the selected SD card.

## What Train checks on every access

1. `diskutil info -plist <mount>` reports the configured `VolumeUUID`, `FilesystemType`
   `apfs` and `MountPoint` equal to the parent of `data_root`.
2. `hdiutil info -plist` lists exactly one attached image at the configured path, with
   `image-encrypted` true, serving that mount point from the same device node.
3. The mount point's parent is not writable by Khipu's user (true for `/Volumes`), so a
   volume removed between a check and a write cannot be recreated as an internal folder.
4. `data_root` is a directory named `train`, with no symlink on its path.
5. Free space on the volume, on the image's backing disk and on Khipu's own store is at
   least the three configured floors.

Two facts of current macOS shaped these checks (P9, 21 October 2026): `hdiutil isencrypted`
cannot open an attached sparsebundle ("Resource temporarily unavailable"), and
`diskutil info -plist` has no `Mounted` key. Train 0.7.1 relied on both and refused every
real encrypted volume; it was only ever exercised with mocked tool output.

## Provisioning the card (operator)

Keep the passphrase in the login Keychain; give it to `hdiutil` on stdin. Choose the size
against the card's current headroom.

```sh
# Once: store a passphrase you generate yourself (security -i keeps it out of argv).
security -i <<'EOF'
add-generic-password -a khipu-train -s khipu-train-volume -w <passphrase>
EOF

# Once: create the encrypted image on the card.
security find-generic-password -a khipu-train -s khipu-train-volume -w | tr -d '\n' |
  hdiutil create -size <size> -type SPARSEBUNDLE -fs APFS -volname khipu-train \
    -encryption AES-256 -stdinpass /path/to/khipu-train.sparsebundle

# Each session: unlock and mount, then make the two directories once.
security find-generic-password -a khipu-train -s khipu-train-volume -w | tr -d '\n' |
  hdiutil attach -nobrowse -stdinpass /path/to/khipu-train.sparsebundle
mkdir -p /Volumes/khipu-train/train /Volumes/khipu-train/intake

# Read the identity Train will check and print the [train] block.
uv run --locked python scripts/train_volume.py --root /Volumes/khipu-train/train \
  --image /path/to/khipu-train.sparsebundle \
  --owner-root "<Khipu station root>" --floor-bytes <bytes>
```

Copy the printed `[train]` block into `stack.toml` and restart Khipu through the launcher.
`train_volume.py` exits non-zero and prints no block when any check fails. Detach with
`hdiutil detach /Volumes/khipu-train` after stopping Train work; Train reports
`unavailable` until the same image is attached again, and every record is re-verified
by its content hash on the next read.

## Qualified so far

On 21 October 2026 the checks above, intake, refusals, an L1 transform, index loss and
rebuild, writer conflict, removal and remount, and Khipu restarts with wrong identities
were exercised over HTTP against a running Khipu and a temporary AES-256 sparsebundle on
the internal disk (58 checks). The selected card itself has not been provisioned; its
speed, capacity and removal under write load remain the operator's qualification.
