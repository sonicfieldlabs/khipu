"""Insert clean build provenance and regenerate wheel RECORD before release hashing."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path


def seal(wheel: Path, *, commit, version, tag, source_sha256):
    from khipu.producer_provenance import CONTRACT, MANIFEST, PREFIXES, aggregate

    with zipfile.ZipFile(wheel) as archive:
        rows = {
            info.filename: archive.read(info) for info in archive.infolist() if not info.is_dir()
        }
    files = {
        name: dict(sha256=hashlib.sha256(payload).hexdigest(), bytes=len(payload))
        for name, payload in sorted(rows.items())
        if name.startswith(PREFIXES) and name != MANIFEST
    }
    provenance = dict(
        contract=CONTRACT,
        commit=commit,
        version=version,
        tag=tag,
        tree_dirty=False,
        source_sha256=source_sha256,
        payload_sha256=aggregate(files),
        files=files,
        scope="Clean committed release build and installed payload bytes; no signature, runtime qualification or publication authority",
    )
    rows[MANIFEST] = (json.dumps(provenance, indent=2, sort_keys=True) + "\n").encode()
    records = [name for name in rows if name.endswith(".dist-info/RECORD")]
    if len(records) != 1:
        raise ValueError("Expected exactly one wheel RECORD")
    record = records[0]
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    for name, payload in sorted(rows.items()):
        if name != record:
            digest = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).decode().rstrip("=")
            writer.writerow([name, "sha256=" + digest, len(payload)])
    writer.writerow([record, "", ""])
    rows[record] = output.getvalue().encode()
    fd, name = tempfile.mkstemp(prefix=".producer-", suffix=".whl", dir=wheel.parent)
    try:
        with (
            os.fdopen(fd, "wb") as stream,
            zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive,
        ):
            for entry, payload in sorted(rows.items()):
                archive.writestr(entry, payload)
        Path(name).replace(wheel)
    finally:
        Path(name).unlink(missing_ok=True)
    return provenance
