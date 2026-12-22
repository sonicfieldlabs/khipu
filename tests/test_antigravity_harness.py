"""Offline ACP transcripts, permissions and isolation. No account or CLI required."""

import base64
import hashlib
import io
import json
import socket
import subprocess
import sys
import time
import wave
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from akouo_contract.agent_report import agent_report_errors
from fastapi.testclient import TestClient

from khipu import antigravity_transport as transport
from khipu import codex_transport
from khipu.compatibility import workspace_headers
from khipu.harness_api import configured
from khipu.harness_listening import Audition, prepare
from khipu.harness_runtime import Interrupted, Ledger, Refused, Runtime
from khipu.harness_transport import relay_for
from khipu.server import create_app
from khipu.workspace import WorkspaceRegistry

BASE = "/api/owner/harnesses/"
NEON = "gemini-4-neon"
CARBON = "gemini-4-carbon"
OTHER = "gemini-pro-orchestrator-neon"
REPORT = dict(
    claims=[dict(statement="An ascending interval.", category="interpreted", confidence="medium")],
    limitations=["Unclear origin."],
)
USAGE = dict(
    inputTokens=113,
    outputTokens=31,
    totalTokens=144,
    thoughtTokens=8,
    cachedReadTokens=0,
    cachedWriteTokens=0,
)
LIMITS = dict(
    billing="subscription", calls=3, concurrency=1, tokens=3000, audio_ms=6000, deadline_seconds=10
)


def options(model=NEON, effort="high", mode="default"):
    def option(key, value, choices):
        return dict(
            id=key, type="select", currentValue=value, options=[dict(value=c) for c in choices]
        )

    return [
        option("model", model, [NEON, CARBON, OTHER, "claude-fixture"]),
        option("thought_level", effort, ["medium", "high"] + (["xhigh"] if model == NEON else [])),
        option("mode", mode, ["default", "auto"]),
    ]


def initial():
    ids = [
        NEON + "-medium",
        NEON + "-high",
        NEON + "-xhigh",
        CARBON + "-medium",
        CARBON + "-high",
        OTHER + "-medium",
        "claude-fixture-medium",
    ]
    return dict(
        configOptions=options(),
        models=dict(currentModelId=NEON + "-high", availableModels=[dict(modelId=i) for i in ids]),
        _meta=dict(antigravity=dict(tier=dict(name="Google AI Ultra", id="private-plan"))),
    )


def audio(frames=8001, width=2):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, width, 8000, frames, "NONE", ""))
        f.writeframes(bytes(width * frames))
    return buf.getvalue()


def body(target, data=None, **patch):
    raw = audio() if data is None else data
    return (
        dict(
            operation="op",
            target=target,
            effort="medium",
            allow_external_audio=True,
            external=dict(
                kind="file", ref="sha256:" + hashlib.sha256(raw).hexdigest(), speech=True
            ),
            wav_base64=base64.b64encode(raw).decode(),
        )
        | patch
    )


class Script:
    """Exercise the real ACP state machine, substituting only subprocess I/O."""

    def __init__(self):
        self.calls = []
        self.setup = dict(
            protocolVersion=1,
            agentInfo=dict(name="Antigravity ACP Server", version=transport.VERSION),
            agentCapabilities=dict(
                promptCapabilities=dict(audio=True), sessionCapabilities=dict(close={}, list={})
            ),
        )
        self.listing = dict(sessions=[])
        self.initial = initial()
        self.reply = dict(stopReason="end_turn", usage=USAGE.copy())
        self.before = []
        self.text = json.dumps(REPORT)
        self.usage = self.reply["usage"]
        self.mismatch = False
        self.sessions = []
        self.before_submit = lambda: None
        self.stop = False

    @contextmanager
    def process(self, *args, **kwargs):
        a, b = socket.socketpair()
        with a, b:
            self.sid = str(uuid4())
            self.sessions.append(self.sid)
            self.model = NEON
            self.pending = []
            yield SimpleNamespace(stdin=a, stdout=a), "/empty"

    def update(self, **values):
        return dict(
            jsonrpc="2.0", method="session/update", params=dict(sessionId=self.sid, update=values)
        )

    def send(self, msg, submit=None):
        assert msg["jsonrpc"] == "2.0"
        method, p = msg["method"], msg["params"]
        self.calls.append((method, p))
        if method == "initialize":
            assert p["clientCapabilities"] == {}
            result = self.setup
        elif method == "session/list":
            result = self.listing
        elif method == "session/new":
            assert p == dict(cwd="/empty", mcpServers=[])
            result = dict(sessionId=self.sid) | self.initial
        else:
            assert p["sessionId"] == self.sid
            if method == "session/set_config_option":
                if p["configId"] == "model":
                    self.model = p["value"]
                effort = "high" if p["configId"] == "model" or self.mismatch else p["value"]
                result = dict(configOptions=options(self.model, effort))
                self.pending.append(self.update(sessionUpdate="config_option_update", **result))
            elif method == "session/prompt":
                self.before_submit()
                submit()
                self.prompt_id = msg["id"]
                self.pending.extend(self.before)
                self.pending.append(
                    self.update(sessionUpdate="agent_thought_chunk", content={"text": "secret"})
                )
                for chunk in (self.text[:6], self.text[6:]):
                    self.pending.append(
                        self.update(
                            sessionUpdate="agent_message_chunk",
                            messageId="step-1",
                            content=dict(type="text", text=chunk),
                        )
                    )
                self.pending.append(
                    self.update(
                        sessionUpdate="usage_update",
                        used=999,
                        size=1048576,
                        _meta=dict(antigravity=dict(turnUsage=self.usage)),
                    )
                )
                result = self.reply
            elif method == "session/cancel":
                assert "id" not in msg
                self.pending = [dict(jsonrpc="2.0", id=self.prompt_id, result=self.reply)]
                return
            else:
                assert method == "session/close"
                result = {}
        self.pending.append(dict(jsonrpc="2.0", id=msg["id"], result=result))

    def read(self):
        item = self.pending.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def methods(self):
        return [name for name, _ in self.calls]


@pytest.fixture
def station(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    registry = WorkspaceRegistry(root / "operator", root / "trial")
    registry.ensure_defaults()
    ctx = registry.publish_active("testing")
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(ctx.paths["station"]))
    auth = root / "antigravity-oauth-token"
    auth.write_text("fixture")
    auth.chmod(0o600)
    settings = transport.Settings(
        workspace_id=ctx.id,
        executable="/fixture/agy",
        auth_file=str(auth),
        sha256="0" * 64,
        tokens_per_turn=1000,
    )
    folder = ctx.trial_root / "khipu-harnesses"
    folder.mkdir(parents=True)
    config = folder / "antigravity.json"
    config.write_text(settings.model_dump_json())
    config.chmod(0o600)
    (folder / "limits.json").write_text(json.dumps(dict(google=LIMITS)))
    script = Script()
    monkeypatch.setattr(transport, "isolated", script.process)
    monkeypatch.setattr(transport.ACP, "send", script.send)
    monkeypatch.setattr(transport.ACP, "read", script.read)
    runtime = Runtime(ctx.trial_root, workers=configured(ctx, registry), workspace_id=ctx.id)
    adapter = runtime.workers["antigravity"]
    listing = adapter.discover(10, lambda: False)
    target = listing["models"][0]["capability"]["target"]
    script.calls.clear()

    def execute(**patch):
        source, req, packet = prepare(
            Audition(**(body(target) | patch)), 1000, harness_id="antigravity"
        )
        return runtime.execute(
            SimpleNamespace(source=source), req, packet, stopped=lambda: script.stop
        )

    def client():
        app = create_app(
            owner_urls=dict(oida="http://127.0.0.1:19991"),
            workspace_registry=registry,
            workspace_context=ctx,
        )
        return TestClient(
            app, client=("127.0.0.1", 5551), headers=workspace_headers(ctx.id, ctx.generation)
        )

    return SimpleNamespace(**locals())


def test_separate_efforts_fresh_sessions_and_native_audio(station):
    s = station
    neon, carbon = s.listing["models"]
    assert neon["efforts"] == ["medium", "high", "xhigh"] and neon["default_effort"] == "high"
    assert carbon["efforts"] == ["medium", "high"] and carbon["default_effort"] is None
    assert not neon["capability"]["verified"] and "private-plan" not in json.dumps(s.listing)
    raw = audio()
    values = body(s.target, raw + b"private tag", focus_question="What changes?")
    values["external"]["text"] = True
    a = s.execute(**values)
    b = s.execute(operation="second", target=carbon["capability"]["target"])
    assert len(set(s.script.sessions)) == 3 and s.script.methods().count("session/close") == 2
    assert s.script.methods().count("session/prompt") == 2
    assert a["receipt"]["session_id"] != b["receipt"]["session_id"]
    assert b["receipt"]["effective_model"] == CARBON
    assert not agent_report_errors(a["report"])
    assert a["report"]["listener_id"] == "agent:antigravity:" + NEON
    assert a["receipt"]["usage"] == USAGE and a["receipt"]["audio"]["frames"] == 8001
    assert a["receipt"]["audio"]["submitted_sha256"] == hashlib.sha256(raw).hexdigest()
    text, media = next(p["prompt"] for name, p in s.script.calls if name == "session/prompt")
    assert media == dict(type="audio", mimeType="audio/wav", data=base64.b64encode(raw).decode())
    assert "What changes?" in text["text"] and "private tag" not in text["text"]
    assert (
        "sha256:" not in text["text"]
        and "What changes?" not in dict(s.script.calls)["session/prompt"]["prompt"][0]["text"]
    )
    ledger = Ledger(s.folder, s.ctx.id)
    assert ledger.summary()[0]["audio_ms"] == 2002
    assert ledger.summary()[0]["reported_tokens"] == 288
    assert ledger.receipt("op")["receipt"] == a["receipt"]
    data = (s.folder / "usage.sqlite3").read_bytes()
    assert not any(
        word in data
        for word in (
            b"secret",
            b"ascending interval",
            b"What changes?",
            b"private-plan",
            b"private tag",
        )
    )
    with pytest.raises(Refused, match="replay"):
        s.execute()


@pytest.mark.parametrize(
    "case",
    [
        "protocol",
        "server",
        "version",
        "no_audio",
        "unclear_audio",
        "existing",
        "pagination",
        "session",
        "tier",
        "billing",
        "auto",
        "duplicate",
        "stale",
        "variant",
        "effort",
        "substitution",
        "login",
        "missing",
        "changed",
        "revoked",
        "budget",
    ],
)
def test_invalid_before_submission_does_not_use_quota(station, case):
    s = station
    f = s.script
    args = {}
    if case == "protocol":
        f.setup["protocolVersion"] = True
    if case == "server":
        f.setup["agentInfo"]["name"] = "other"
    if case == "version":
        f.setup["agentInfo"]["version"] = "changed"
    if case == "no_audio":
        f.setup["agentCapabilities"]["promptCapabilities"] = {}
    if case == "unclear_audio":
        f.setup["agentCapabilities"]["promptCapabilities"]["audio"] = 1
    if case == "existing":
        f.listing["sessions"] = [{"sessionId": "previous"}]
    if case == "pagination":
        f.listing["nextCursor"] = "next"
    if case == "session":
        f.initial["sessionId"] = "../foreign"
    if case == "tier":
        f.initial["_meta"]["antigravity"]["tier"]["id"] = "other"
    if case == "billing":
        f.initial["_meta"]["antigravity"]["tier"]["name"] = "pay as you go"
    if case == "auto":
        f.initial["configOptions"] = options(mode="auto")
    if case == "duplicate":
        f.initial["configOptions"].append(options()[0])
    if case == "stale":
        f.initial["models"]["currentModelId"] = CARBON + "-high"
    if case == "variant":
        f.initial["models"]["availableModels"].pop(0)
    if case == "effort":
        args = dict(target=s.listing["models"][1]["capability"]["target"], effort="xhigh")
    if case == "substitution":
        f.mismatch = True
    if case == "login":
        s.auth.write_text("changed")
    if case == "missing":
        s.auth.unlink()
    if case == "changed":
        f.before_submit = lambda: s.auth.write_text("replacement")
    if case == "revoked":
        f.before_submit = lambda: setattr(f, "stop", True)
    if case == "budget":
        (s.folder / "limits.json").unlink()
    with pytest.raises((Refused, Interrupted)):
        s.execute(**args)
    assert not getattr(f, "prompt_id", None)
    assert all(row["calls"] == 0 for row in s.runtime.ledger.summary())


@pytest.mark.parametrize(
    "case",
    [
        "tool",
        "permission",
        "other_session",
        "other_id",
        "reroute",
        "effort",
        "mode",
        "bad_usage",
        "conflict",
        "oversize",
        "multiple",
        "missing_stop",
        "provider",
        "disconnect",
        "retry",
        "non_text",
        "protocol",
    ],
)
def test_unconfirmed_prompt_keeps_capacity_and_cannot_be_replayed(station, case):
    s = station
    f = s.script

    # The session id only exists after session/new.
    def inject():
        def update(kind, **opts):
            return f.update(sessionUpdate=kind, **opts)

        event = update("tool_call")
        if case == "permission":
            event = dict(jsonrpc="2.0", id=77, method="session/request_permission")
        if case == "other_session":
            event["params"]["sessionId"] = "unrelated"
        if case == "other_id":
            event = dict(jsonrpc="2.0", id=300, result={})
        if case == "reroute":
            event = update("config_option_update", configOptions=options(CARBON))
        if case == "effort":
            event = update("config_option_update", configOptions=options(effort="xhigh"))
        if case == "mode":
            event = update("current_mode_update", currentModeId="auto")
        if case == "multiple":
            event = update(
                "agent_message_chunk", messageId="step-2", content=dict(type="text", text="")
            )
        if case == "non_text":
            event = update("agent_message_chunk", content=dict(type="image"))
        if case == "provider":
            event = dict(
                jsonrpc="2.0", id=5, error=dict(code=-32603, message="hidden provider text")
            )
        if case == "disconnect":
            event = Refused("lost")
        if case == "retry":
            event = update("retry")
        if case == "protocol":
            event["jsonrpc"] = "1.0"
        if case == "bad_usage":
            f.reply["usage"] = dict(USAGE, thoughtTokens=True)
        elif case == "conflict":
            f.usage = dict(USAGE, totalTokens=145, inputTokens=114)
        elif case == "oversize":
            f.text = "a" * 48001
        elif case == "missing_stop":
            f.reply = {}
        else:
            f.before.append(event)

    f.before_submit = inject
    with pytest.raises(Refused) as exc:
        s.execute()
    assert "hidden provider text" not in str(exc.value)
    ledger = Ledger(s.folder, s.ctx.id)
    assert ledger.status("op") == "unknown_remote_outcome"
    assert ledger.summary()[0]["held_tokens"] == 1000 and ledger.summary()[0]["in_flight"] == 1
    with pytest.raises(Refused):
        s.execute(operation="another")
    assert f.methods().count("session/prompt") == 1


@pytest.mark.parametrize(
    "case",
    ["refusal", "max_tokens", "max_turn_requests", "malformed_report", "reservation_exceeded"],
)
def test_terminal_failure_settles_without_accepting_claims(station, case):
    s = station
    if case == "malformed_report":
        s.script.text = json.dumps(REPORT | {"action": "relisten"})
    elif case == "reservation_exceeded":
        s.script.usage = s.script.reply["usage"] = dict(USAGE, inputTokens=1000, totalTokens=1031)
    else:
        s.script.reply["stopReason"] = case
    with pytest.raises(Refused, match=case):
        s.execute()
    receipt = s.runtime.ledger.receipt("op")
    assert receipt["status"] == "rejected" and receipt["receipt"]["error"] == case
    assert s.runtime.ledger.summary()[0]["reported_tokens"] == s.script.usage["totalTokens"]


@pytest.mark.parametrize("confirmed", [True, False])
def test_context_occupancy_is_not_turn_usage(station, confirmed):
    s = station
    s.script.reply.pop("usage")
    if not confirmed:
        s.script.usage = None
    result = s.execute()
    assert result["receipt"]["usage"] == (USAGE if confirmed else None)
    assert s.runtime.ledger.summary()[0]["held_tokens"] == (0 if confirmed else 1000)


@pytest.mark.parametrize("status", ["cancelled", "end_turn"])
def test_cancel_is_a_notification_and_late_result_never_accepted(station, status):
    s = station
    s.script.before.append(Interrupted())
    s.script.reply["stopReason"] = status
    with pytest.raises(Refused, match="cancelled|late_after_cancel"):
        s.execute()
    assert s.script.methods().count("session/cancel") == 1
    assert s.runtime.ledger.summary()[0]["reported_tokens"] == 144


def test_changed_packet_denied_before_launch(station):
    s = station
    source, req, window = prepare(Audition(**body(s.target)), 1000, harness_id="antigravity")
    with pytest.raises(Refused, match="packet"):
        s.runtime.execute(
            SimpleNamespace(source=source),
            req,
            replace(window, wav=audio(8002)),
            stopped=lambda: False,
        )
    assert not s.script.calls


def test_local_endpoints_grants_revocation_and_independent_registration(station):
    s = station
    codex = s.folder / "codex.json"
    codex.write_text(s.settings.model_dump_json())
    codex.chmod(0o600)
    assert configured(s.ctx, s.registry).keys() == {"antigravity", "codex"}
    codex.chmod(0o644)
    assert configured(s.ctx, s.registry).keys() == {"antigravity"}
    client = s.client()
    path = BASE + "antigravity/"
    assert client.post(path + "discover", headers={"X-Khipu-Agent": "fixture"}).status_code == 403
    assert client.post(BASE + "codex/discover").status_code == 409
    for change, code in [
        (dict(allow_external_audio=False), 403),
        (dict(focus_question="private"), 403),
        (dict(api_key="secret"), 422),
        (
            dict(
                target=s.target
                | dict(harness_id="codex", transport="codex_app_server", provider_id="openai")
            ),
            409,
        ),
        (dict(wav_base64="bad!"), 409),
    ]:
        assert (
            client.post(
                path + "listen",
                json=body(s.target, **change) if "target" not in change else body(change["target"]),
            ).status_code
            == code
        )
    assert (
        client.post(path + "listen", content=b'{"operation":"op","operation":"other"}').status_code
        == 422
    )
    for raw in (b"bad", audio(0), audio(8 * 1000 * 60 + 1), audio(width=1), audio()[:-1]):
        assert client.post(path + "listen", json=body(s.target, raw)).status_code == 409
    assert s.script.calls == []
    assert client.post(path + "discover").json() == s.listing
    assert client.post(path + "listen", json=body(s.target)).status_code == 200
    assert s.client().post(path + "listen", json=body(s.target)).status_code == 409
    assert client.get(BASE + "jobs/op").json()["status"] == "complete"
    s.config.unlink()
    assert client.post(path + "discover").status_code == 409
    assert client.post(path + "listen", json=body(s.target, operation="other")).status_code == 409
    assert s.script.methods().count("session/prompt") == 1


@pytest.mark.parametrize("hosts", [transport.HOSTS, codex_transport.HOSTS])
def test_relays_allow_only_their_own_exact_tls_destinations(monkeypatch, hosts):
    attempts = []
    connect = socket.create_connection

    def remote(address, timeout):
        attempts.append(address)
        raise OSError("fixture network disabled")

    monkeypatch.setattr(socket, "create_connection", remote)
    with relay_for(hosts) as local:
        ip, port = local.split(":")
        for name in (*transport.HOSTS, *codex_transport.HOSTS, hosts[0] + ".invalid", "localhost"):
            with connect((ip, int(port)), timeout=2) as client:
                client.sendall(f"CONNECT {name}:443 HTTP/1.1\r\n\r\n".encode())
                assert client.recv(1) == b""
    assert attempts == [(host, 443) for host in hosts]


def test_ambient_login_plugins_and_settings_are_excluded(tmp_path):
    home = tmp_path / "private"
    home.mkdir()
    auth = tmp_path / "antigravity-oauth-token"
    auth.write_text("dummy")
    cwd, args = transport.prepare(home, auth, {})
    assert not list(cwd.iterdir())
    assert "--disable-telemetry" in args and "--include-default-customizations=false" in args
    assert "--sandbox" in args and "--dangerously-skip-permissions" not in args
    config = home / ".gemini" / "antigravity-cli"
    assert (config / auth.name).is_symlink()
    settings = json.loads((config / "settings.json").read_text())
    assert settings["toolPermission"] == "strict"
    assert set(settings["permissions"]["deny"]) == {
        "command(*)",
        "mcp(*)",
        "read_url(*)",
        "execute_url(*)",
        "read_file(*)",
        "write_file(*)",
    }
    assert not (home / ".gemini" / "config").exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox")
def test_sandbox_denies_workspace_hooks_other_sockets_and_writes_to_login(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    login = root / "antigravity-oauth-token"
    login.write_text("fixture")
    login.chmod(0o600)
    secret = root / "hooks.json"
    secret.write_text("unrelated")
    probe = root / "probe"
    monkeypatch.setenv("GEMINI_API_KEY", "do-not-forward")
    subprocess.run(
        ["/usr/bin/clang", "-x", "c", "-", "-o", str(probe)],
        check=True,
        input=b"""
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <errno.h>
#include <arpa/inet.h>
#include <sys/socket.h>
int main(){
 if(getenv("GEMINI_API_KEY") || fork()!=-1 || fopen(SECRET,"r"))return 2;
 const char *login="../.gemini/antigravity-cli/antigravity-oauth-token";
 if(fopen(login,"w") || !fopen(login,"r"))return 3;
 int fd=socket(AF_INET,SOCK_STREAM,0);
 struct sockaddr_in addr={.sin_family=AF_INET,.sin_port=htons(9),.sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
 if(fd>=0 && connect(fd,(struct sockaddr*)&addr,sizeof(addr))==0)return 4;
 if(errno!=EPERM && errno!=EACCES)return 5;
 if(!fopen("../conversation.db","w"))return 6;
 return 0;
}
""".replace(b"SECRET", json.dumps(str(secret)).encode()),
    )
    settings = transport.Settings(
        workspace_id="ws_" + "0" * 24,
        executable=str(probe),
        sha256=hashlib.sha256(probe.read_bytes()).hexdigest(),
        auth_file=str(login),
        tokens_per_turn=200,
    )
    with transport.isolated(
        settings,
        time.monotonic() + 5,
        lambda: False,
        hosts=transport.HOSTS,
        extra_profile=transport.PROFILE,
        prepare=transport.prepare,
    ) as (process, cwd):
        assert process.wait(timeout=4) == 0
        assert (cwd.parent / "conversation.db").exists()
    assert not cwd.parent.exists() and login.read_text() == "fixture"
