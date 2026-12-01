"""Serve a verified package copy on loopback with a short reader lease."""

import argparse
from pathlib import Path

import uvicorn

from khipu.package_reader import build_reader

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("package", type=Path)
parser.add_argument("--audience", choices=["local", "editorial"], default="local")
parser.add_argument("--port", type=int, default=5198)
parser.add_argument("--lease-seconds", type=int, default=30)
args = parser.parse_args()
if not 1024 <= args.port <= 65535:
    raise ValueError("Reader port must be within 1024..65535")
uvicorn.run(
    build_reader(args.package, audience=args.audience, lease_seconds=args.lease_seconds),
    host="127.0.0.1",
    port=args.port,
    access_log=False,
)
