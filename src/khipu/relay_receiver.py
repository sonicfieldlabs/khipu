"""A stand-in receiver for Khipu's relay: it keeps on disk every package it is handed.

    python -m khipu.relay_receiver --port 5320 --path /sessions --into <folder>

It listens on loopback only and knows no site. For each hand-off it keeps the request, every
blob it asked for, and the receipt it answered, under ``<folder>/<session>/part-<n>/<key digest>/``.
It answers as ``khipu/relay/v1`` asks: ``{"received": true, "missing": [...]}`` until every file
of the manifest is in, then ``{"received": true, "receipt": "..."}``. The same idempotency key
answers the same receipt. It weaves nothing, so its answer does not say ``woven``. It refuses a
request that carries an ``Origin`` (a browser's) and a POST that is not JSON. A blob is written to
a temporary name and renamed, and checked against its digest again when the package is assembled.
It is a test instrument, not a site's program.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SESSION = re.compile(r"^ses_[a-f0-9]{24}$")
BLOB = re.compile(r"^[0-9a-f]{64}$")
MAX_REQUEST = 16 * 1024 * 1024
# The relay contract's limit for one file (``station_package.AUDIO_FILE_BYTES``).
MAX_BLOB = 64 * 1024 * 1024


def _digest(path: Path) -> str:
    state = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            state.update(chunk)
    return state.hexdigest()


class Receiver:
    def __init__(self, into: Path, path: str):
        self.into = Path(into)
        self.into.mkdir(parents=True, exist_ok=True)
        self.path = "/" + path.strip("/")
        self.lock = threading.Lock()
        self.blobs = self.into / "blobs"
        self.blobs.mkdir(exist_ok=True)

    def received(self, body: dict, authorized: bool) -> dict:
        if body.get("contract") != "khipu/relay/v1" or not SESSION.fullmatch(
            str(body.get("session"))
        ):
            raise ValueError("not a khipu/relay/v1 hand-off")
        key = str(body.get("idempotency_key") or "")
        part = body.get("part") or {}
        manifest = body.get("manifest") or {}
        if (
            not key
            or type(part.get("index")) is not int
            or not isinstance(manifest.get("files"), list)
        ):
            raise ValueError("a hand-off names its key, its part and its manifest")
        files = manifest["files"]
        for f in files:
            if not isinstance(f, dict):
                raise ValueError("invalid manifest file entry")
            rel = f.get("path")
            sha = f.get("sha256")
            if (
                not isinstance(rel, str)
                or not rel
                or "\\" in rel
                or "\x00" in rel
                or Path(rel).is_absolute()
                or not Path(rel).parts
                or any(part in {"", ".", ".."} for part in Path(rel).parts)
                or rel in {"request.json", "receipt.json"}
            ):
                raise ValueError("unsafe manifest file path")
            if not isinstance(sha, str) or not BLOB.fullmatch(sha):
                raise ValueError("invalid manifest blob digest")
        if part["index"] < 0:
            raise ValueError("invalid part index")
        place = (
            self.into
            / body["session"]
            / f"part-{part['index']}"
            / hashlib.sha256(key.encode()).hexdigest()[:16]
        )
        with self.lock:
            place.mkdir(parents=True, exist_ok=True)
            request = place / "request.json"
            if not request.exists():
                request.write_text(json.dumps(dict(body, authorization_sent=authorized), indent=2))
            receipt = place / "receipt.json"
            if receipt.exists():
                return dict(received=True, receipt=json.loads(receipt.read_text())["receipt"])
            missing = []
            for f in files:
                kept = self.blobs / f["sha256"]
                if kept.is_file() and _digest(kept) != f["sha256"]:
                    kept.unlink()  # a write cut short is not the blob: ask for it again
                if not kept.is_file():
                    missing.append("sha256:" + f["sha256"])
            if missing:
                return dict(received=True, missing=missing)
            base = place.resolve()
            for f in files:
                rel = f["path"]
                sha = f["sha256"]
                target = (place / rel).resolve()
                try:
                    target.relative_to(base)
                except ValueError as exc:
                    raise ValueError("unsafe manifest file path") from exc
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((self.blobs / sha).read_bytes())
            value = "rcpt_" + hashlib.sha256(key.encode()).hexdigest()[:24]
            receipt.write_text(json.dumps(dict(receipt=value, key=key)))
            return dict(received=True, receipt=value)

    def blob(self, sha: str, data: bytes):
        if len(data) > MAX_BLOB:
            raise ValueError("invalid or too large")
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("the blob does not match its digest")
        with self.lock:
            partial = self.blobs / f".{sha}.{os.getpid()}.{threading.get_ident()}.part"
            try:
                with partial.open("wb") as sink:
                    sink.write(data)
                    sink.flush()
                    os.fsync(sink.fileno())
                os.replace(partial, self.blobs / sha)
            finally:
                partial.unlink(missing_ok=True)


def handler(receiver: Receiver):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, status, value=None):
            data = json.dumps(value).encode() if value is not None else b""
            self.send_response(status)
            if value is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def body(self, limit):
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError as exc:
                raise ValueError("invalid content length") from exc
            if size < 0 or size > limit:
                raise ValueError("invalid or too large")
            return self.rfile.read(size)

        def browser(self):
            if self.headers.get("Origin") is not None:
                self.answer(403, dict(error="a browser's request is not a hand-off"))
                return True
            return False

        def do_POST(self):
            if self.browser():
                return
            kind = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if kind != "application/json":
                return self.answer(415, dict(error="a hand-off is application/json"))
            if self.path != receiver.path:
                return self.answer(404, dict(error="not here"))
            try:
                value = json.loads(self.body(MAX_REQUEST))
                authorized = bool(self.headers.get("Authorization"))
                self.answer(200, receiver.received(value, authorized))
            except (ValueError, KeyError, TypeError) as exc:
                self.answer(422, dict(error=str(exc)[:200]))

        def do_PUT(self):
            if self.browser():
                return
            prefix = receiver.path + "/blobs/"
            sha = self.path[len(prefix) :] if self.path.startswith(prefix) else ""
            if not BLOB.fullmatch(sha):
                return self.answer(404, dict(error="not a blob"))
            try:
                receiver.blob(sha, self.body(MAX_BLOB))
                self.answer(204)
            except ValueError as exc:
                self.answer(422, dict(error=str(exc)[:200]))

    return Handler


def serve(into: Path, *, port: int = 0, path: str = "/sessions", host: str = "127.0.0.1"):
    """Start a receiver on loopback; returns the server (``server_address`` has its port)."""
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("The stand-in receiver listens on this computer only")
    server = ThreadingHTTPServer((host, port), handler(Receiver(into, path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=5320)
    parser.add_argument("--path", default="/sessions")
    parser.add_argument("--into", required=True, type=Path)
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler(Receiver(args.into, args.path)))
    print(
        f"receiving at http://127.0.0.1:{args.port}{'/' + args.path.strip('/')} into {args.into}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
