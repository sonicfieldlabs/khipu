"""Private stdio transport for one Codex App Server. Never attach to a daemon."""

import json
import time
from collections import deque
from contextlib import contextmanager

from .harness_runtime import Refused
from .harness_transport import Installation, JsonLines, isolated

VERSION = "0.179.0"
# No CLI flags, secrets, arbitrary config or URLs are accepted from the client.
CONFIG = """
cli_auth_credentials_store = "file"
forced_login_method = "chatgpt"
check_for_update_on_startup = false
project_doc_max_bytes = 0
approval_policy = "never"
sandbox_mode = "read-only"
web_search = "disabled"
model_provider = "openai"
[analytics]
enabled = false
[agents]
enabled = false
[features]
code_mode_host = false
shell_tool = false
unified_exec = false
shell_snapshot = false
apps = false
hooks = false
plugins = false
multi_agent_v2 = false
memories = false
image_generation = false
computer_use = false
browser_use = false
remote_plugin = false
"""

# The binary requires CFPreferences to check managed settings. It sees exactly one
# existing login file, read-only. Its only outbound socket is a local CONNECT relay.
PROFILE = r"""
(allow file-read-metadata (literal "/private") (literal "/private/tmp")
    (literal "/etc") (literal "/private/etc") (subpath "/private/etc/codex"))
(allow file-read* (literal (param "AUTH")) (literal "/dev/urandom"))
(allow file-read* file-write* (literal "/dev/null"))
(allow mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.trustd.agent")
    (global-name "com.apple.cfprefsd.daemon")
    (global-name "com.apple.cfprefsd.agent") (global-name "com.apple.system.notification_center"))
(allow ipc-posix-shm-read-data (ipc-posix-name-regex #"^apple\.cfprefs\."))
(allow user-preference-read (preference-domain "com.openai.codex"))
(allow network-outbound (remote tcp (param "RELAY")))
"""


HOSTS = ("chatgpt.com",)


class Settings(Installation):
    label = "Codex"
    login_name = "auth.json"


@contextmanager
def session(settings, effort, deadline, cancelled):
    def prepare(root, auth, env):
        (root / "auth.json").symlink_to(auth)
        (root / "config.toml").write_text(
            (f"model_reasoning_effort = {json.dumps(effort)}\n" if effort else "") + CONFIG
        )
        env["CODEX_HOME"] = str(root)
        return root, ["app-server", "--stdio"]

    with isolated(
        settings, deadline, cancelled, hosts=HOSTS, extra_profile=PROFILE, prepare=prepare
    ) as (process, root):
        rpc = Stdio(process, deadline, cancelled)
        result = rpc.call(
            "initialize",
            dict(
                clientInfo=dict(name="khipu", version="1"),
                capabilities=dict(experimentalApi=True),
            ),
        )
        if result.get("codexHome") != str(root) or not str(result.get("userAgent")).startswith(
            f"khipu/{VERSION} "
        ):
            raise Refused("Unverified Codex App Server version or home")
        rpc.send(dict(method="initialized"))
        yield rpc


class Stdio(JsonLines):
    def __init__(self, process, deadline, cancelled):
        super().__init__(process, deadline, cancelled)
        self.pending = deque()

    def _read(self):
        value = self.read()
        if "method" in value:
            if "id" in value or value["method"] == "configWarning":
                raise Refused("Unexpected Codex server request or configuration warning")
            if not isinstance(value["method"], str) or not isinstance(value.get("params"), dict):
                raise Refused("Malformed Codex notification")
        return value

    def call(self, method, params, *, submit=None):
        self.serial += 1
        self.send(dict(id=self.serial, method=method, params=params), submit)
        while True:
            value = self._read()
            if "method" in value:
                self.pending.append(value)
                continue
            if type(value.get("id")) is not int or value["id"] != self.serial:
                raise Refused("Mismatched Codex response")
            if "error" in value or not isinstance(value.get("result"), dict):
                raise Refused(f"Codex refused {method}")
            return value["result"]

    def event(self):
        value = self.pending.popleft() if self.pending else self._read()
        if "method" not in value:
            raise Refused("Unexpected Codex response")
        return value["method"], value["params"]

    def interrupt(self, thread, turn):
        # Acknowledgement alone is not a final outcome. Give the server a short
        # bounded interval to confirm interruption before killing the process.
        self.cancelled = lambda: False
        self.deadline = time.monotonic() + 1.5
        self.call("turn/interrupt", {"threadId": thread, "turnId": turn})
