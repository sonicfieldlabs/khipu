"""One isolated Antigravity ACP process and a new session per operator request."""

import json
import time
from contextlib import contextmanager
from uuid import UUID

from .harness_runtime import Interrupted, Refused
from .harness_transport import Installation, JsonLines, isolated

VERSION = "1.6.2"
HOSTS = ("oauth2.googleapis.com", "daily-cloudcode-pa.googleapis.com", "aicode.googleapis.com")
# The embedded language server binds loopback. Only the TLS relay is reachable
# outbound. Resolve localhost from hosts without granting DNS or directory access.
PROFILE = r"""
(allow file-read-metadata (literal "/private") (literal "/private/tmp") (literal "/etc") (literal "/private/etc"))
(allow file-read* (literal "/private/etc/hosts") (literal (param "AUTH")) (literal "/dev/urandom"))
(allow file-read* file-write* (literal "/dev/null"))
(allow mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.trustd.agent"))
(allow network-bind network-inbound (local tcp "localhost:*"))
(allow network-outbound (remote tcp (param "RELAY")))
"""
POLICY = dict(
    toolPermission="strict",
    historySize=0,
    permissions=dict(
        deny=[
            f"{action}(*)"
            for action in ("read_file", "write_file", "command", "read_url", "execute_url", "mcp")
        ]
    ),
)


class Settings(Installation):
    label = "Antigravity"
    login_name = "antigravity-oauth-token"


def prepare(root, auth, env):
    # The CLI writes a conversation database even for a new, empty session.
    # Keep all state (including any refreshed login) in this disposable home.
    cwd = root / "empty"
    cwd.mkdir(mode=0o700)
    settings = root / ".gemini" / "antigravity-cli"
    settings.mkdir(mode=0o700, parents=True)
    (settings / auth.name).symlink_to(auth)
    (settings / "settings.json").write_text(json.dumps(POLICY))
    env["GODEBUG"] = "netdns=go"
    return cwd, [
        "acp",
        "--stdio",
        "--disable-telemetry",
        "--include-default-customizations=false",
        "--sandbox",
        "--log-file",
        str(root / "acp.log"),
    ]


def mapping(value):
    if not isinstance(value, dict):
        raise Refused("Malformed Antigravity response")
    return value


class ACP(JsonLines):
    """One outstanding JSON-RPC 2.0 call. Handle updates before accepting a result."""

    session_id = None
    interrupted = False

    def call(self, method, params, *, submit=None, observe=None):
        self.serial += 1
        self.send(dict(jsonrpc="2.0", id=self.serial, method=method, params=params), submit)
        while True:
            try:
                value = self.read()
            except Interrupted:
                if self.interrupted or method != "session/prompt":
                    raise
                # Keep waiting only for the original prompt's correlated stop.
                self.interrupted = True
                self.deadline = time.monotonic() + 1.5
                self.cancelled = lambda: False
                self.send(
                    dict(
                        jsonrpc="2.0",
                        method="session/cancel",
                        params=dict(sessionId=self.session_id),
                    )
                )
                continue
            if value.get("jsonrpc") != "2.0":
                raise Refused("Unexpected ACP version")
            if "method" in value:
                if value["method"] != "session/update" or any(
                    k in value for k in ("id", "result", "error")
                ):
                    raise Refused("Antigravity server requests and tools are disabled")
                event = mapping(value.get("params"))
                if not self.session_id or event.get("sessionId") != self.session_id:
                    raise Refused("Unrelated ACP update")
                update = mapping(event.get("update"))
                if update.get("sessionUpdate") == "available_commands_update" or (
                    update.get("sessionUpdate") == "usage_update" and method != "session/prompt"
                ):
                    continue
                if observe is None:
                    raise Refused("Unexpected ACP update")
                observe(update)
                continue
            if type(value.get("id")) is not int or value["id"] != self.serial:
                raise Refused("Uncorrelated ACP response")
            if "error" in value:
                if "result" in value or type(mapping(value["error"]).get("code")) is not int:
                    raise Refused("Malformed ACP error")
                if value["error"]["code"] == -32000:
                    raise Refused("Antigravity sign-in required")
                # A protocol error cannot establish the remote inference outcome.
                raise Refused(f"Antigravity refused {method}")
            return mapping(value.get("result"))

    def open(self, cwd):
        init = self.call(
            "initialize",
            dict(
                protocolVersion=1, clientCapabilities={}, clientInfo=dict(name="khipu", version="1")
            ),
        )
        agent = mapping(init.get("agentInfo"))
        caps = mapping(init.get("agentCapabilities"))
        sessions = mapping(caps.get("sessionCapabilities"))
        if (
            type(init.get("protocolVersion")) is not int
            or init["protocolVersion"] != 1
            or agent.get("name") != "Antigravity ACP Server"
            or agent.get("version") != VERSION
            or mapping(caps.get("promptCapabilities")).get("audio") is not True
            or any(not isinstance(sessions.get(name), dict) for name in ("list", "close"))
        ):
            raise Refused("Antigravity did not confirm the pinned audio protocol")
        listing = self.call("session/list", {})
        if listing.get("sessions") != [] or listing.get("nextCursor") is not None:
            raise Refused("Antigravity home has existing sessions")
        result = self.call("session/new", dict(cwd=str(cwd), mcpServers=[]))
        sid = result.get("sessionId")
        try:
            if not isinstance(sid, str) or str(UUID(sid)) != sid:
                raise ValueError()
        except ValueError:
            raise Refused("Invalid ACP session identity") from None
        self.session_id = sid
        return result


@contextmanager
def session(settings, deadline, cancelled):
    with isolated(
        settings, deadline, cancelled, hosts=HOSTS, extra_profile=PROFILE, prepare=prepare
    ) as (process, cwd):
        rpc = ACP(process, deadline, cancelled)
        initial = rpc.open(cwd)
        yield rpc, initial
        # Close is best-effort after a confirmed outcome. Always reap the
        # process and remove its private databases, including on exceptions.
        try:
            rpc.deadline = min(rpc.deadline, time.monotonic() + 1.5)
            rpc.call("session/close", dict(sessionId=rpc.session_id))
        except (Refused, Interrupted, OSError):
            pass
