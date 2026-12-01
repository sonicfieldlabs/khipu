"""Network-denied synthetic subject. No provider integration or model inference.

The installed Oída routes are deliberately not adapted by silently changing the
frozen request. A future live adapter needs its own qualification and receipts.
"""

import base64
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .imports import canonical, parse
from .sources import digest

WORKER = r"""
import base64, hashlib, json, sys
p = json.loads(sys.stdin.buffer.read(16000000))
assert set(p) == {"audio", "envelope", "operation_id"}
audio = base64.b64decode(p["audio"], validate=True)
envelope = p["envelope"]
assert set(envelope) == {"system", "user", "stage", "tools", "fresh_context", "sha256"}
assert envelope["tools"] == [] and envelope["fresh_context"] is True
text = "Synthetic conformance response. No model or acoustic judgment was used."
print(json.dumps({"operation_id":p["operation_id"], "input_sha256":hashlib.sha256(audio).hexdigest(),
 "request_sha256":envelope["sha256"], "deployment":"khipu-conformance-v1",
 "text":text, "physical_model_calls":0, "cost_usd":0, "evidence_class":"fixture"}))
"""


class KnownFailure(Exception):
    """The adapter proves dispatch did not happen; retry is safe within policy."""


class UnknownOutcome(Exception):
    """Never retry automatically: execution or its sealed result is uncertain."""

    def __init__(self, message, raw=None):
        super().__init__(message)
        self.raw = raw if isinstance(raw, bytes) and len(raw) <= 65536 else None


def policy(workspace=None):
    # Python is resolved outside the checkout, -I -S disables user/site imports.
    # The child cannot read the workspace, corpus paths, references or credentials.
    private = ["/Users", "/Volumes", "/private/tmp", "/tmp", "/private/var/folders", "/var/folders"]
    if workspace is not None:
        private.append(str(Path(workspace).resolve()))
    denied = " ".join("(subpath " + json.dumps(p) + ")" for p in private)
    interpreter = json.dumps(str(Path(sys.base_prefix).resolve()))
    return f"(version 1)(allow default)(deny network*)(deny file-write*)(deny file-read* {denied})(allow file-read* (subpath {interpreter}))"


class ConformanceExecutor:
    deployment = "khipu-conformance-v1"

    def __init__(self, workspace=None):
        self._proof = None
        self.workspace = workspace

    def qualification(self, probe=False):
        supported = sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file()
        value = dict(
            deployment=self.deployment,
            evidence_class="fixture",
            live_models=False,
            worker_sha256=digest(WORKER.encode()),
            policy_sha256=digest(policy(self.workspace).encode()),
            interpreter_sha256=digest(Path(sys.executable).resolve().read_bytes()),
            isolation="macOS sandbox: workspace reads, filesystem writes and network denied",
            qualified=False,
            reason="Explicit preview must verify the local sandbox",
        )
        if not supported:
            return dict(value, reason="This conformance executor requires macOS sandbox-exec")
        if probe:
            with tempfile.TemporaryDirectory(prefix="khipu-eval-probe-") as root:
                canary = Path(root) / "withheld"
                canary.write_text("not subject evidence")
                code = (
                    "import socket,sys\n"
                    "denied=[]\n"
                    "for f in [lambda:open(sys.argv[1]).read(),lambda:open(sys.argv[1]+'-write','w'),lambda:socket.socket().connect(('127.0.0.1',9))]:\n"
                    " try:f();denied.append(False)\n"
                    " except PermissionError:denied.append(True)\n"
                    " except OSError:denied.append(False)\n"
                    "print(denied==[True,True,True])\n"
                )
                try:
                    result = subprocess.run(
                        self.command(code) + [str(canary)],
                        cwd=root,
                        env={"LANG": "C"},
                        capture_output=True,
                        timeout=5,
                        check=False,
                    )
                    self._proof = result.returncode == 0 and result.stdout.strip() == b"True"
                except (OSError, subprocess.TimeoutExpired):
                    self._proof = False
        return dict(
            value,
            qualified=self._proof is True,
            reason="Verified synthetic process boundary; no model qualified"
            if self._proof
            else value["reason"],
        )

    def command(self, code):
        return [
            "/usr/bin/sandbox-exec",
            "-p",
            policy(self.workspace),
            str(Path(sys.executable).resolve()),
            "-I",
            "-S",
            "-c",
            code,
        ]

    def execute(self, audio, envelope, operation_id, timeout, lease_fd):
        body = canonical(
            {
                "audio": base64.b64encode(audio).decode(),
                "envelope": envelope,
                "operation_id": operation_id,
            }
        )
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="khipu-eval-subject-") as root:
            try:
                process = subprocess.Popen(
                    self.command(WORKER),
                    cwd=root,
                    env={"LANG": "C"},
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                    pass_fds=(lease_fd,),
                )
            except OSError as exc:
                raise KnownFailure("Conformance child was not started") from exc
            try:
                output, _ = process.communicate(body, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                raise UnknownOutcome(
                    "Child timed out; process reaped, response outcome unknown"
                ) from exc
            if process.returncode != 0 or len(output) > 65536:
                raise UnknownOutcome(
                    "Child did not return a bounded successful receipt", raw=output
                )
        try:
            value = parse(output)
        except (ValueError, TypeError, RecursionError):
            raise UnknownOutcome("Child receipt is malformed", raw=output) from None
        if not isinstance(value, dict):
            raise UnknownOutcome("Child receipt is not an object", raw=output)
        if (
            value.get("operation_id") != operation_id
            or value.get("input_sha256") != digest(audio)
            or value.get("request_sha256") != envelope["sha256"]
            or value.get("deployment") != self.deployment
            or value.get("evidence_class") != "fixture"
            or value.get("physical_model_calls") != 0
            or not isinstance(value.get("text"), str)
        ):
            raise UnknownOutcome(
                "Child receipt failed input, request or deployment attestation", raw=output
            )
        return {"raw": output, "receipt": value, "wall_ms": (time.monotonic() - started) * 1000}


LIVE_GATES = [
    "No qualified Oída endpoint for exact arbitrary system/user envelopes across all selected conditions",
    "Effective model input and deployment attestation not qualified for this recipe",
    "Subject filesystem/network isolation and context reset not qualified for live models",
    "Operation idempotency, cancellation settlement and global budget holds require live-owner qualification",
]
