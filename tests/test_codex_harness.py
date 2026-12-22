"""Offline Codex protocol and Khipu admission. No installed CLI or login required."""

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
from types import SimpleNamespace

import pytest
from akouo_contract.agent_report import agent_report_errors
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from khipu import codex_harness as codex
from khipu import codex_transport as transport
from khipu.codex_listening import Audition, prepare
from khipu.compatibility import workspace_headers
from khipu.harness_api import configured
from khipu.harness_runtime import Interrupted, Ledger, Refused, Runtime
from khipu.harness_transport import relay_for
from khipu.server import create_app
from khipu.workspace import WorkspaceRegistry

MODEL = dict(
    model="audio-fixture",
    hidden=False,
    inputModalities=["audio", "text"],
    supportedReasoningEfforts=[dict(reasoningEffort="medium"), dict(reasoningEffort="high")],
    defaultReasoningEffort="medium",
)
REPORT = dict(
    claims=[dict(category="interpreted", statement="A quiet click.", confidence="medium")],
    limitations=["The origin is unclear."],
)
LIMITS = dict(
    billing="subscription", calls=3, concurrency=1, tokens=3000, audio_ms=6000, deadline_seconds=5
)
BASE = "/api/owner/harnesses/"


def sound(frames=16000, width=2):
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((1, width, 8000, frames, "NONE", ""))
        stream.writeframes(bytes(frames * width))
    return out.getvalue()


def body(target, audio=None, **values):
    data = audio if audio is not None else sound()
    return (
        dict(
            target=target,
            operation="first",
            effort="medium",
            allow_external_audio=True,
            external=dict(
                kind="file", ref="sha256:" + hashlib.sha256(data).hexdigest(), speech=True
            ),
            wav_base64=base64.b64encode(data).decode(),
        )
        | values
    )


class Script:
    """Each call to session() issues an independent, single-turn process double."""

    def __init__(self):
        self.calls = []
        self.pages = {None: dict(data=[MODEL])}
        self.auth = dict(
            account=dict(type="chatgpt", email="private@example.invalid"), userId="private-user"
        )
        self.started = {}
        self.text = json.dumps(REPORT)
        self.status = "completed"
        self.notifications = []
        self.usage = dict(
            totalTokens=29,
            inputTokens=20,
            outputTokens=9,
            cachedInputTokens=1,
            reasoningOutputTokens=2,
        )
        self.sessions = 0
        self.interrupts = []
        self.stop = False
        self.before_submit = lambda: None

    @contextmanager
    def session(self, settings, effort, deadline, cancelled):
        self.sessions += 1
        self.thread = f"thread-{self.sessions}"
        self.turn = f"turn-{self.sessions}"
        self.effort = effort
        yield self

    def call(self, method, params, *, submit=None):
        self.calls.append((method, params))
        if method == "account/read":
            return self.auth
        if method == "model/list":
            return self.pages[params["cursor"]]
        if method == "thread/start":
            row = dict(modelProvider="openai", model=MODEL["model"], reasoningEffort=self.effort)
            return (
                dict(
                    **row,
                    thread=dict(**row, id=self.thread, ephemeral=True, environments=[], turns=[]),
                    approvalPolicy="never",
                    sandbox=dict(type="readOnly", networkAccess=False),
                    instructionSources=[],
                    isolatedDynamicTools=True,
                )
                | self.started
            )
        assert method == "turn/start" and params["threadId"] == self.thread
        self.before_submit()
        submit()
        self.events = iter(self.stream())
        return dict(turn=dict(id=self.turn, status="inProgress"))

    def stream(self):
        binding = dict(threadId=self.thread, turnId=self.turn)
        for notification in self.notifications:
            if isinstance(notification, Exception):
                raise notification
            method, params = notification
            yield method, binding | params
        yield (
            "item/completed",
            binding
            | dict(item=dict(type="agentMessage", id="a", phase="final_answer", text=self.text)),
        )
        if self.usage:
            yield "thread/tokenUsage/updated", binding | dict(tokenUsage=dict(total=self.usage))
        yield (
            "turn/completed",
            dict(threadId=self.thread, turn=dict(id=self.turn, status=self.status)),
        )

    def event(self):
        return next(self.events)

    def interrupt(self, thread, turn):
        self.interrupts.append((thread, turn))
        self.events = iter(
            [("turn/completed", dict(threadId=thread, turn=dict(id=turn, status="interrupted")))]
        )


@pytest.fixture
def station(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    registry = WorkspaceRegistry(root / "operator", root / "trial")
    registry.ensure_defaults()
    ctx = registry.publish_active("testing")
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(ctx.paths["station"]))
    auth = root / "auth.json"
    auth.write_text("fixture")
    auth.chmod(0o600)
    settings = transport.Settings(
        workspace_id=ctx.id,
        executable="/fixture/codex",
        sha256="0" * 64,
        auth_file=str(auth),
        tokens_per_turn=1000,
    )
    folder = ctx.trial_root / "khipu-harnesses"
    folder.mkdir(parents=True)
    config = folder / "codex.json"
    config.write_text(settings.model_dump_json())
    config.chmod(0o600)
    (folder / "limits.json").write_text(json.dumps(dict(openai=LIMITS)))
    script = Script()
    monkeypatch.setattr(codex, "session", script.session)
    runtime = Runtime(ctx.trial_root, workers=configured(ctx, registry))
    adapter = runtime.workers["codex"]
    target = adapter.discover(10, lambda: False)["models"][0]["capability"]["target"]
    script.calls.clear()

    def execute(**overrides):
        source, call, packet = prepare(Audition(**(body(target) | overrides)), 1000)
        return runtime.execute(
            SimpleNamespace(source=source), call, packet, stopped=lambda: script.stop
        )

    return SimpleNamespace(**locals())


def test_two_independent_native_turns_and_transient_agent_reports(station):
    s = station
    results = [s.execute(operation=name) for name in ("first", "second")]
    assert {r["receipt"]["thread_id"] for r in results} == {"thread-2", "thread-3"}
    for result in results:
        assert not agent_report_errors(result["report"])
        claim = result["report"]["features"][0]["claim"]
        assert claim["source"] == "model" and claim["actionability"] == "informational"
        assert result["receipt"]["effective_model"] == MODEL["model"]
    for method, params in s.script.calls:
        if method == "thread/start":
            assert params["ephemeral"] and not params["environments"]
            assert params["isolatedDynamicTools"] and not params["dynamicTools"]
            assert params["allowProviderModelFallback"] is False
        if method == "turn/start":
            assert params["effort"] == "medium" and params["model"] == MODEL["model"]
            text, audio = params["input"]
            assert text["type"] == "text" and "sha256:" not in text["text"]
            assert audio == dict(
                type="audio", url="data:audio/wav;base64," + body(s.target)["wav_base64"]
            )
            assert params["outputSchema"]["additionalProperties"] is False
    ledger = Ledger(s.folder)
    assert ledger.receipt("first")["receipt"] == results[0]["receipt"]
    assert ledger.summary()[0]["reported_tokens"] == 58
    disk = (s.folder / "usage.sqlite3").read_bytes()
    assert all(
        value not in disk
        for value in (
            b"A quiet click",
            b"private-user",
            b"private@example",
            b"Listen to this audio",
            b"data:audio",
        )
    )
    with pytest.raises(Refused, match="replay"):
        s.execute()
    assert s.script.sessions == 3


def test_opaque_deployment_revalidated_with_pagination_and_capabilities(station):
    s = station
    s.script.pages = {
        None: dict(
            data=[dict(MODEL, hidden=True), dict(MODEL, inputModalities=["text"]), {}],
            nextCursor="b",
        ),
        "b": dict(data=[MODEL], nextCursor=None),
    }
    listing = s.adapter.discover(10, lambda: False)
    (row,) = listing["models"]
    assert row["efforts"] == ["medium", "high"] and row["default_effort"] == "medium"
    assert row["capability"]["target"] == s.target and row["capability"]["verified"] is False
    assert "private" not in json.dumps(listing)
    s.script.pages["b"]["nextCursor"] = "b"
    with pytest.raises(Refused, match="Incomplete"):
        s.execute()
    assert s.runtime.ledger.status("first") == "cancelled"
    assert s.runtime.ledger.summary()[0]["calls"] == 0


@pytest.mark.parametrize(
    "case",
    [
        "account",
        "model",
        "effort",
        "login",
        "hidden",
        "text",
        "duplicate",
        "home",
        "isolation",
        "instructions",
        "sandbox",
        "provider",
        "changed",
        "budget",
    ],
)
def test_refusal_before_audio_never_falls_back(station, case):
    s = station
    if case == "account":
        s.script.auth["userId"] = "different"
    if case == "login":
        s.script.auth["account"]["type"] = "apiKey"
    if case == "model":
        s.script.started["model"] = "substitution"
    if case == "effort":
        s.script.started["reasoningEffort"] = "high"
    if case == "hidden":
        s.script.pages[None]["data"] = [dict(MODEL, hidden=True)]
    if case == "text":
        s.script.pages[None]["data"] = [dict(MODEL, inputModalities=["text"])]
    if case == "duplicate":
        s.script.pages[None]["data"] = [MODEL, MODEL]
    if case == "home":
        s.script.started["thread"] = dict(ephemeral=False)
    if case == "isolation":
        s.script.started["isolatedDynamicTools"] = False
    if case == "instructions":
        s.script.started["instructionSources"] = ["extra"]
    if case == "sandbox":
        s.script.started["sandbox"] = dict(type="readOnly", networkAccess=True)
    if case == "provider":
        s.script.started["modelProvider"] = "other"
    if case == "changed":
        s.script.auth["account"]["workspaceName"] = "changed"
    if case == "budget":
        (s.folder / "limits.json").unlink()
    with pytest.raises(Refused):
        s.execute()
    assert "turn/start" not in dict(s.script.calls)


def test_unsupported_effort_and_bad_packet_are_never_submitted(station):
    with pytest.raises(Refused, match="effort"):
        station.execute(effort="max")
    with pytest.raises(ValidationError):
        station.execute(effort='high"\nweb_search="live')
    with pytest.raises(ValidationError):
        station.execute(auth_file="login")
    assert "turn/start" not in dict(station.script.calls)


@pytest.mark.parametrize("case", ["unbound", "audio", "speech", "focus"])
def test_each_source_requires_its_own_grants(station, case):
    s = station
    value = body(s.target)
    if case == "unbound":
        value["external"]["ref"] = "sha256:" + "0" * 64
    if case == "audio":
        value["allow_external_audio"] = False
    if case == "speech":
        value["external"]["speech"] = False
    if case == "focus":
        value["focus_question"] = "Private"
    with pytest.raises(HTTPException) as exc:
        s.execute(**value)
    assert exc.value.status_code == 403
    assert not s.script.calls and s.runtime.ledger.summary() == []


def test_wav_metadata_excluded_and_both_identities_recorded(station):
    s = station
    raw = sound(frames=8001)
    data = raw + b"private metadata"
    value = body(s.target, data, focus_question="Quiet?")
    value["external"]["text"] = True
    receipt = s.execute(**value)["receipt"]
    assert receipt["audio"]["source_sha256"] == hashlib.sha256(data).hexdigest()
    assert receipt["audio"]["submitted_sha256"] == hashlib.sha256(raw).hexdigest()
    assert s.runtime.ledger.summary()[0]["audio_ms"] == 1001
    text, audio = dict(s.script.calls)["turn/start"]["input"]
    assert "Quiet?" in text["text"] and base64.b64decode(audio["url"].split(",")[1]) == raw


@pytest.mark.parametrize(
    "audio",
    [b"bad", sound()[:-3], sound(0), sound(8000 * 60 + 1), sound(width=1)],
    ids=["garbage", "truncated", "empty", "too-long", "width"],
)
def test_invalid_audio_fails_before_provider(station, audio):
    with pytest.raises(Refused, match="WAV"):
        station.execute(**body(station.target, audio))
    assert not station.script.calls


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{}",
        "not json",
        '{"claims":[],"claims":[]}',
        json.dumps(REPORT | dict(action="relisten")),
        json.dumps(dict(REPORT, claims=[dict(REPORT["claims"][0], category="measured")])),
        json.dumps(dict(REPORT, limitations=[" "])),
    ],
)
def test_malformed_reports_are_rejected_but_usage_is_charged(station, text):
    s = station
    s.script.text = text
    with pytest.raises(Refused, match="malformed_report"):
        s.execute()
    assert s.runtime.ledger.receipt("first")["status"] == "rejected"
    totals = s.runtime.ledger.summary()[0]
    assert totals["reported_tokens"] == 29 and not totals["in_flight"]


def test_reroutes_withhold_report_even_when_original_model_returns(station):
    s = station
    s.script.notifications = [
        ("model/rerouted", dict(fromModel=MODEL["model"], toModel="other")),
        ("model/rerouted", dict(fromModel="other", toModel=MODEL["model"])),
    ]
    with pytest.raises(Refused, match="rerouted"):
        s.execute()
    receipt = s.runtime.ledger.receipt("first")["receipt"]
    assert receipt["reroutes"] == ["other", MODEL["model"]]
    assert receipt["error"] == "rerouted" and receipt["completion"] == "completed"


@pytest.mark.parametrize(
    "notification",
    [
        ("item/started", dict(item=dict(type="commandExecution"))),
        ("turn/completed", dict(turn=dict(id="wrong", status="completed"))),
        ("thread/tokenUsage/updated", dict(tokenUsage=dict(total=dict(totalTokens=-1)))),
        ("model/rerouted", dict(threadId="foreign")),
        ("thread/settings/updated", dict(threadSettings=dict(model="different"))),
        ("error", dict(willRetry=True)),
        Refused("lost connection"),
    ],
)
def test_unconfirmed_outcomes_hold_the_reservation_across_restart(station, notification):
    s = station
    s.script.notifications = [notification]
    with pytest.raises(Refused):
        s.execute()
    ledger = Ledger(s.folder)
    assert (
        ledger.status("first") == "unknown_remote_outcome"
        and ledger.summary()[0]["held_tokens"] == 1000
    )
    with pytest.raises(Refused, match="replay"):
        s.execute()
    assert s.script.sessions == 2


def test_failure_receipt_omits_provider_error_text(station):
    s = station
    s.script.notifications = [
        (
            "error",
            dict(willRetry=False, error=dict(codexErrorInfo="rateLimitExceeded", message="secret")),
        )
    ]
    s.script.status = "failed"
    with pytest.raises(Refused, match="failed"):
        s.execute()
    receipt = s.runtime.ledger.receipt("first")["receipt"]
    assert receipt["provider_error"] == "rateLimitExceeded" and "secret" not in json.dumps(receipt)


def test_confirmed_interrupt_does_not_release_unknown_tokens(station):
    s = station
    s.script.notifications = [Interrupted()]
    with pytest.raises(Refused, match="interrupted"):
        s.execute()
    assert s.script.interrupts == [("thread-2", "turn-2")]
    summary = s.runtime.ledger.summary()[0]
    assert summary["held_tokens"] == 1000 and not summary["in_flight"]


def test_token_overrun_is_accounted_and_withholds_result(station):
    s = station
    s.script.usage.update(inputTokens=1000, totalTokens=1009)
    with pytest.raises(Refused, match="reservation_exceeded"):
        s.execute()
    assert s.runtime.ledger.summary()[0]["reported_tokens"] == 1009


def test_local_owner_endpoint_discovery_and_logout_are_workspace_bound(station):
    s = station
    app = create_app(
        owner_urls={"oida": "http://127.0.0.1:19991"},
        workspace_context=s.ctx,
        workspace_registry=s.registry,
    )
    client = TestClient(
        app, client=("127.0.0.1", 50000), headers=workspace_headers(s.ctx.id, s.ctx.generation)
    )
    assert (
        client.post(BASE + "codex/discover", headers={"X-Khipu-Agent": "fixture"}).status_code
        == 403
    )
    assert (
        client.post(BASE + "codex/listen", json=body(s.target) | dict(key="secret")).status_code
        == 422
    )
    assert s.script.calls == []
    result = client.post(BASE + "codex/discover")
    assert (
        result.status_code == 200 and result.json()["models"][0]["capability"]["target"] == s.target
    )
    result = client.post(BASE + "codex/listen", json=body(s.target))
    assert result.status_code == 200 and not agent_report_errors(result.json()["report"])
    assert client.get(BASE + "jobs/first").json()["receipt"] == result.json()["receipt"]
    assert client.post(BASE + "codex/listen", json=body(s.target)).status_code == 409
    s.config.unlink()
    assert client.post(BASE + "codex/discover").status_code == 409
    assert s.script.sessions == 3


def test_nonprivate_or_stale_workspace_settings_do_not_activate(station):
    s = station
    s.config.chmod(0o644)
    assert not configured(s.ctx, s.registry)
    s.config.chmod(0o600)
    assert configured(s.ctx, s.registry)
    other = s.registry.publish_active("manual")
    assert not configured(other, s.registry) and not configured(s.ctx, s.registry)


@pytest.mark.parametrize(
    "wire",
    [
        b"null\n",
        b"{}\n",
        b'{"id":2,"result":{}}\n',
        b'{"id":1,"id":1,"result":{}}\n',
        b'{"id":1,"method":"tool/call","params":{}}\n',
        b'{"method":"configWarning","params":{}}\n',
    ],
)
def test_protocol_rejects_untrusted_or_unattributed_replies(wire):
    a, b = socket.socketpair()
    with a, b:
        rpc = transport.Stdio(
            SimpleNamespace(stdout=a, stdin=a), time.monotonic() + 1, lambda: False
        )
        b.sendall(wire)
        with pytest.raises(Refused):
            rpc.call("initialize", {})


def test_notification_before_response_preserved_and_cancel_settles_after_ack():
    a, b = socket.socketpair()
    with a, b:
        rpc = transport.Stdio(
            SimpleNamespace(stdout=a, stdin=a), time.monotonic() + 1, lambda: False
        )
        b.sendall(b'{"method":"turn/completed","params":{}}\n{"id":1,"result":{}}\n')
        rpc.interrupt("thread", "turn")
        assert json.loads(b.recv(4096))["method"] == "turn/interrupt"
        assert rpc.event() == ("turn/completed", {})


def test_relay_never_connects_to_a_client_selected_host(monkeypatch):
    attempted = []
    with relay_for(transport.HOSTS) as relay:
        host, port = relay.split(":")
        with socket.create_connection((host, int(port)), timeout=2) as sock:
            monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: attempted.append(a))
            sock.sendall(b"CONNECT example.invalid:443 HTTP/1.1\r\n\r\n")
            assert sock.recv(1) == b""
    assert not attempted


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox")
def test_real_sandbox_hides_home_files_and_auth_is_read_only(station, monkeypatch):
    s = station
    probe = s.root / "probe"
    private = s.root / "settings"
    private.write_text("do not read")
    monkeypatch.setenv("PRIVATE_TEST_CREDENTIAL", "never-forward")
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
 char line[4096];
 if (!fgets(line,sizeof(line),stdin))return 1;
 if(getenv("PRIVATE_TEST_CREDENTIAL") || fork()!=-1)return 2;
 if(fopen("auth.json","w") || !fopen("auth.json","r"))return 3;
 if(fopen(SECRET,"r"))return 4;
 int fd=socket(AF_INET,SOCK_STREAM,0);
 struct sockaddr_in addr={.sin_family=AF_INET,.sin_port=htons(9),.sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
 if(fd>=0 && connect(fd,(struct sockaddr*)&addr,sizeof(addr))==0)return 5;
 if(errno!=EPERM && errno!=EACCES)return 6;
 printf("{\\"id\\":1,\\"result\\":{\\"userAgent\\":\\"khipu/0.179.0 (fixture)\\",\\"codexHome\\":\\"%s\\"}}\\n",getenv("HOME"));
 fflush(stdout);
 return !fgets(line,sizeof(line),stdin);
}
""".replace(b"SECRET", json.dumps(str(private)).encode()),
    )
    settings = s.settings.model_copy(
        update=dict(executable=str(probe), sha256=hashlib.sha256(probe.read_bytes()).hexdigest())
    )
    with transport.session(settings, None, time.monotonic() + 5, lambda: False) as rpc:
        assert rpc.serial == 1
    assert s.auth.read_text() == "fixture"
    with pytest.raises(Refused, match="changed"):
        with transport.session(
            settings.model_copy(update=dict(sha256="1" * 64)),
            None,
            time.monotonic() + 5,
            lambda: False,
        ):
            pytest.fail("unverified worker launched")


def test_workspace_switch_keeps_limits_but_hides_receipts_and_cancellation(station):
    s = station
    first = Ledger(s.folder, s.ctx.id)
    other = Ledger(s.folder, "ws_" + "b" * 24)
    _, req, _ = prepare(Audition(**body(s.target)), 1000)
    limits = s.runtime.limits("openai")
    with first.lease(req.operation):
        first.reserve(req, limits)
        first.begin(req.operation)
        assert other.receipt(req.operation) is None
        assert not other.cancel(req.operation)
        assert other.summary()[0]["in_flight"] == 1
        first.finish(req.operation, codex.Usage(tokens=13), receipt={"effective_model": "fixture"})
    assert other.receipt(req.operation) is None
    assert other.summary()[0]["reported_tokens"] == 13
    assert Ledger(s.folder, s.ctx.id).receipt(req.operation)["status"] == "complete"


def test_policy_revocation_while_preparing_never_dispatches(station):
    s = station
    s.script.before_submit = (s.folder / "limits.json").unlink
    with pytest.raises(Interrupted):
        s.execute()
    assert s.runtime.ledger.status("first") == "cancelled"
    assert s.runtime.ledger.summary()[0]["calls"] == 0


def test_eval_workspace_cannot_register_direct_codex(station, monkeypatch):
    s = station
    manifest = s.registry.load(s.ctx.slug)
    monkeypatch.setattr(
        s.registry, "load", lambda slug: manifest | {"eval_preset": {"id": "fixture"}}
    )
    assert not configured(s.ctx, s.registry)


def test_stale_generation_blocks_dispatch_after_preflight(station):
    s = station
    assert configured(s.ctx, s.registry)
    s.registry.publish_active(s.ctx.slug)
    assert not configured(s.ctx, s.registry)
