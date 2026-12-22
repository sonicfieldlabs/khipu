"""One local protocol process per direct call. No service or credential discovery."""

import os
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .harness_runtime import Interrupted, Refused

MAX_INPUT = 16 * 1024 * 1024
MAX_OUTPUT = 1 * 1024 * 1024


def _profile() -> str:
    # Use parameters for paths, never interpolate them into policy expressions.
    # No network, Mach service lookup, subprocesses, user settings or project mounts.
    # A future authenticated transport must mediate provider I/O outside this worker.
    return """(version 1)
(deny default)
(allow process-exec (literal (param "BINARY")))
(allow file-read* (literal "/") (literal (param "BINARY"))
    (subpath "/usr/lib") (subpath "/System/Library"))
(allow file-read* file-write* (subpath (param "PRIVATE")))
(allow sysctl-read)
"""


def stop_process(process):
    """Reap the sandbox even if it exits between poll and killpg on Darwin."""
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            # A process group containing only a zombie can return EPERM.
            # A live worker cannot fork under either sandbox profile.
            process.kill()
        process.wait()


def _exchange(process, packet, deadline, cancelled, submit):
    view = memoryview(packet)
    response = bytearray()
    with selectors.DefaultSelector() as poll:
        os.set_blocking(process.stdout.fileno(), False)
        os.set_blocking(process.stdin.fileno(), False)
        poll.register(process.stdout, selectors.EVENT_READ)
        poll.register(process.stdin, selectors.EVENT_WRITE)
        while poll.get_map() or process.poll() is None:
            left = deadline - time.monotonic()
            if left <= 0 or cancelled():
                raise Interrupted("Harness stopped or deadline exceeded")
            for key, event in poll.select(min(left, 0.05)):
                if event == selectors.EVENT_WRITE:
                    if len(view) == len(packet):
                        submit()
                    try:
                        count = os.write(key.fd, view[:65536])
                    except BrokenPipeError:
                        raise Refused("Harness did not confirm a complete response") from None
                    view = view[count:]
                    if not view:
                        poll.unregister(key.fd)
                        process.stdin.close()
                else:
                    data = os.read(key.fd, 65536)
                    if not data:
                        poll.unregister(key.fd)
                    response.extend(data)
                    if len(response) > MAX_OUTPUT:
                        raise Refused("Harness response exceeded its bound")
    if process.returncode or not response or view:
        raise Refused("Harness did not confirm a complete response")
    return bytes(response)


@dataclass(frozen=True)
class IsolatedWorker:
    """Executable, arguments and codec come from the adapter, never a preset."""

    executable: Path
    arguments: tuple[str, ...]
    decode: Callable

    def __call__(self, request, packet, *, deadline, cancelled, submit):
        sandbox = Path("/usr/bin/sandbox-exec")
        if sys.platform != "darwin" or not sandbox.is_file():
            raise Refused("No supported process sandbox on this host")
        if (
            not self.executable.is_absolute()
            or not isinstance(packet, bytes)
            or not 0 < len(packet) <= MAX_INPUT
        ):
            raise Refused("Invalid worker or packet bound")
        executable = self.executable.resolve(strict=True)
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise Refused("Harness executable is unavailable")
        if cancelled() or time.monotonic() >= deadline:
            raise Interrupted("Stopped before worker launch")
        with tempfile.TemporaryDirectory(prefix="khipu-worker-") as name:
            root = Path(name).resolve()
            env = {
                key: str(root)
                for key in (
                    "HOME",
                    "TMPDIR",
                    "XDG_CONFIG_HOME",
                    "XDG_CACHE_HOME",
                    "XDG_DATA_HOME",
                    "CODEX_HOME",
                    "CLOUDSDK_CONFIG",
                    "GEMINI_CLI_HOME",
                )
            }
            env.update(PATH="", LANG="C", GIT_CONFIG_NOSYSTEM="1")
            args = [
                str(sandbox),
                "-D",
                f"BINARY={executable}",
                "-D",
                f"PRIVATE={root}",
                "-p",
                _profile(),
                str(executable),
                *self.arguments,
            ]
            with subprocess.Popen(
                args,
                cwd=root,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            ) as process:
                try:
                    data = _exchange(process, packet, deadline, cancelled, submit)
                finally:
                    stop_process(process)
        try:
            return self.decode(request, data)
        except Exception:
            raise Refused("Harness response could not be verified") from None
