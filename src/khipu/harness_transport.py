"""Bounded stdio and a per-process TLS relay for isolated direct harnesses."""

import hashlib
import json
import os
import select
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from pydantic import ConfigDict, Field

from .harness_runtime import Interrupted, Refused
from .harness_worker import MAX_INPUT, MAX_OUTPUT, _profile, stop_process
from .model_contracts import Contract


class Installation(Contract):
    label: ClassVar[str]
    login_name: ClassVar[str]
    model_config = ConfigDict(frozen=True)
    workspace_id: str = Field(pattern=r"^ws_[a-f0-9]{24}$")
    executable: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    auth_file: str
    tokens_per_turn: int = Field(ge=1, le=10**7)

    @classmethod
    def read(cls, path):
        try:
            if not private_file(path):
                raise ValueError()
            return cls.model_validate_json(path.read_bytes())
        except (OSError, ValueError):
            raise Refused(f"No private {cls.label} configuration") from None

    def install(self):
        binary, auth = Path(self.executable), Path(self.auth_file)
        if "\x00" in self.executable or "\x00" in self.auth_file:
            raise Refused("Invalid installation path")
        if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
            raise Refused(f"{self.label} requires the macOS process sandbox")
        if not binary.is_absolute() or binary != binary.resolve() or not os.access(binary, os.X_OK):
            raise Refused(f"Pin an absolute, resolved {self.label} executable")
        if not auth.is_absolute() or auth.name != self.login_name or not private_file(auth):
            raise Refused(f"{self.label} requires a private file-based login")
        with binary.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != self.sha256:
                raise Refused(f"{self.label} executable changed")
        return binary, auth


def private_file(path):
    if not path.is_file() or path != path.resolve():
        return False
    info = path.stat()
    return info.st_uid == os.getuid() and not info.st_mode & 0o077


class _Tunnel(socketserver.BaseRequestHandler):
    """Forward opaque TLS to a fixed service. Never parse credentials or model content."""

    def handle(self):
        try:
            client = self.request
            client.settimeout(4)
            deadline = time.monotonic() + 4
            header = bytearray()
            while b"\r\n\r\n" not in header:
                if self.server.closed.is_set() or time.monotonic() >= deadline:
                    return
                part = client.recv(4096)
                if not part or len(header) + len(part) > 8192:
                    return
                header.extend(part)
            host = self.server.destinations.get(bytes(header).split(b"\r\n", 1)[0])
            if not host or not header.endswith(b"\r\n\r\n"):
                return
            with socket.create_connection((host, 443), timeout=5) as remote:
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                while not self.server.closed.is_set():
                    for source in select.select([client, remote], [], [], 0.2)[0]:
                        data = source.recv(65536)
                        if not data:
                            return
                        (client if source is remote else remote).sendall(data)
        except OSError:
            return


class _Relay(socketserver.ThreadingTCPServer):
    def handle_error(self, request, client_address):
        # Never log headers or data from a failed connection.
        pass


@contextmanager
def relay_for(hosts):
    with _Relay(("127.0.0.1", 0), _Tunnel) as server:
        server.destinations = {f"CONNECT {host}:443 HTTP/1.1".encode(): host for host in hosts}
        server.closed = threading.Event()
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"127.0.0.1:{server.server_address[1]}"
        finally:
            server.closed.set()
            server.shutdown()
            thread.join()


@contextmanager
def isolated(settings, deadline, cancelled, *, hosts, extra_profile, prepare):
    """Only trusted adapter code selects the profile, relay destinations and arguments."""
    try:
        binary, auth = settings.install()
        with (
            tempfile.TemporaryDirectory(
                prefix="khipu-" + settings.label.lower() + "-", dir="/private/tmp"
            ) as name,
            relay_for(hosts) as relay,
        ):
            root = Path(name)
            env = dict.fromkeys(
                ("HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"), name
            )
            env.update(PATH="", LANG="C", GIT_CONFIG_NOSYSTEM="1", HTTPS_PROXY="http://" + relay)
            cwd, arguments = prepare(root, auth, env)
            # Secure Transport resolves the executable path when verifying the
            # TLS chain. Permit stat of exactly its ancestors, never directory reads.
            profile = _profile() + extra_profile
            paths = []
            for index, folder in enumerate(binary.parents):
                paths.extend(("-D", f"ANCESTOR{index}={folder}"))
                profile += f'(allow file-read-metadata (literal (param "ANCESTOR{index}")))\n'
            args = [
                "/usr/bin/sandbox-exec",
                "-D",
                f"BINARY={binary}",
                "-D",
                f"PRIVATE={root}",
                "-D",
                f"AUTH={auth}",
                "-D",
                "RELAY=localhost:" + relay.split(":")[1],
                *paths,
                "-p",
                profile,
                str(binary),
                *arguments,
            ]
            if cancelled() or time.monotonic() >= deadline:
                raise Interrupted(f"Cancelled before {settings.label} launch")
            with subprocess.Popen(
                args,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            ) as process:
                try:
                    yield process, cwd
                finally:
                    stop_process(process)
    except OSError:
        raise Refused(f"{settings.label} process or connection unavailable") from None


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key")
    return result


def parse(raw):
    try:
        value = json.loads(raw, object_pairs_hook=_unique)
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    raise Refused("Malformed harness response")


class JsonLines:
    """Bound reads, writes, notifications and time, including a blocked subprocess."""

    def __init__(self, process, deadline, cancelled):
        self.reader = process.stdout.fileno()
        self.writer = process.stdin.fileno()
        for fd in (self.reader, self.writer):
            os.set_blocking(fd, False)
        self.deadline = deadline
        self.cancelled = cancelled
        self.buffer = bytearray()
        self.total = self.count = self.serial = 0

    def _wait(self, write=False):
        while True:
            left = self.deadline - time.monotonic()
            if left <= 0 or self.cancelled():
                raise Interrupted("Harness cancelled or deadline exceeded")
            ready = select.select(
                [] if write else [self.reader], [self.writer] if write else [], [], min(left, 0.05)
            )
            if ready[int(write)]:
                return

    def send(self, message, submit=None):
        data = memoryview(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        if len(data) > MAX_INPUT:
            raise Refused("Harness packet exceeds its bound")
        while data:
            self._wait(write=True)
            if submit:
                submit()
                submit = None
            data = data[os.write(self.writer, data[:65536]) :]

    def read(self):
        self.count += 1
        if self.count > 8192:
            raise Refused("Excessive harness notifications")
        offset = 0
        while (end := self.buffer.find(b"\n", offset)) == -1:
            self._wait()
            chunk = os.read(self.reader, 65536)
            # App Server can echo the input in both user item notifications.
            self.total += len(chunk)
            if not chunk or self.total > 3 * MAX_INPUT + 4 * MAX_OUTPUT:
                raise Refused("Incomplete or excessive harness stream")
            offset = len(self.buffer)
            self.buffer.extend(chunk)
        value = parse(self.buffer[:end])
        del self.buffer[: end + 1]
        return value
