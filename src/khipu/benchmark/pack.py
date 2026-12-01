"""Create a portable import from an explicit local descriptor, without owner writes.

Usage: python -m khipu.benchmark.pack descriptor.json output.json
       python -m khipu.benchmark.pack --example output.json

Paths in the descriptor are relative to its directory and must remain inside it.
Each artifact supplies name, kind and path. JSON/JSONL content is kept byte-exact;
YAML can be retained as an attachment beside a schema-conforming JSON suite.
"""

import argparse
import base64
from pathlib import Path

from .imports import MAX_BODY, canonical, example, parse, prepare
from .sources import digest


def package(descriptor):
    descriptor = Path(descriptor).resolve()
    if descriptor.stat().st_size > 128 * 1024:
        raise ValueError("Descriptor exceeds 128 KiB")
    spec = parse(descriptor.read_bytes())
    if set(spec) != {"record_ids", "routing_decision_ids", "artifacts"}:
        raise ValueError("Descriptor needs record_ids, routing_decision_ids and artifacts")
    if not isinstance(spec["artifacts"], list) or not 1 <= len(spec["artifacts"]) <= 256:
        raise ValueError("Descriptor needs 1-256 artifacts")
    artifacts = []
    total = 0
    for entry in spec["artifacts"]:
        if set(entry) != {"name", "kind", "path"}:
            raise ValueError("Artifact needs name, kind and path")
        source = (descriptor.parent / entry["path"]).resolve()
        if not source.is_relative_to(descriptor.parent) or not source.is_file():
            raise ValueError("Artifact must be a file within the descriptor directory")
        if source.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Artifact exceeds 8 MiB")
        content = source.read_bytes()
        total += len(content)
        if total > 24 * 1024 * 1024:
            raise ValueError("Package exceeds 24 MiB decoded")
        artifacts.append(
            {
                "name": entry["name"],
                "kind": entry["kind"],
                "sha256": digest(content),
                "content_base64": base64.b64encode(content).decode(),
            }
        )
    return {
        "contract": "khipu/auditumswe-import/v1",
        "record_ids": spec["record_ids"],
        "routing_decision_ids": spec["routing_decision_ids"],
        "artifacts": artifacts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("descriptor", nargs="?", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    if args.example == bool(args.descriptor):
        parser.error("Choose a descriptor or --example")
    try:
        raw = canonical(example() if args.example else package(args.descriptor))
        if len(raw) > MAX_BODY:
            raise ValueError("Package exceeds 32 MiB")
        value = prepare(raw)
        with args.output.open("xb") as output:
            output.write(raw)
    except (ValueError, OSError, KeyError, TypeError):
        parser.exit(
            1,
            "Unable to package: check descriptor, artifacts, schemas and destination (never overwritten).\n",
        )
    print(f"Wrote {len(raw)} bytes; package SHA-256 {value['projection']['key']}")


if __name__ == "__main__":
    main()
