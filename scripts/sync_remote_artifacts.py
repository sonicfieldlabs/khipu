"""Explicit private artifact-copy CLI; never opens remote execution authority."""

import argparse
import json
import signal
import threading
from pathlib import Path

from khipu.remote_transfer import MutualTLS, Peer, transfer

parser = argparse.ArgumentParser(description=__doc__)
for name in ("peer", "ca", "certificate", "key", "destination"):
    parser.add_argument("--" + name, type=Path, required=True)
args = parser.parse_args()
with args.peer.open("rb") as stream:
    raw = stream.read(64 * 1024 + 1)
if len(raw) > 64 * 1024:
    raise ValueError("Peer manifest exceeds bounds")
peer = Peer.model_validate_json(raw)
transport = MutualTLS(peer, ca=args.ca, certificate=args.certificate, key=args.key)
cancel = threading.Event()

signal.signal(signal.SIGINT, lambda *_: cancel.set())
signal.signal(signal.SIGTERM, lambda *_: cancel.set())
print(json.dumps(transfer(peer, transport, args.destination, cancel)))
