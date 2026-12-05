"""Khipu's MCP for agents: fixed tools over existing routes, an exact digest, no retries."""

import io
import json
import re

import pytest

from khipu import agent_mcp as m
from khipu.eco_bridge import BridgeError

HEX = "a" * 64


class FakeKhipu:
    """The owner routes the MCP uses, in memory; every call is recorded."""

    def __init__(self, *, profile="mac-mps"):
        self.generation = "g1"
        self.profile = profile
        self.calls = []
        self.runs = {
            "agent-arpa_old": dict(
                id="agent-arpa_old",
                status="done",
                results=dict(record_id="akm-old", prompt_sha256="c" * 64),
            ),
            "agent-arpa_dry": dict(
                id="agent-arpa_dry", status="done", results=dict(record_id="akm-dry")
            ),
            "agent-arpa_new": dict(id="agent-arpa_new", status="running", results={}),
        }
        self.programs = {}
        self.fail_post = None
        self.down = False
        self.extra_state = {}

    def __call__(self, method, path, payload, headers):
        self.calls.append((method, path, payload))
        if self.down:
            raise BridgeError(
                "owner_unavailable", outcome="unknown" if method == "POST" else "read_failed"
            )
        if path == "/runtime.json":
            return dict(
                owner_controls=True, workspace=dict(id="ws", generation=self.generation)
            ), {}
        body = json.loads(payload) if payload else None
        if method == "POST" and self.fail_post and path == self.fail_post:
            raise BridgeError("owner_unavailable", outcome="unknown")
        value = self.route(method, path, body)
        return value, dict(headers)

    def route(self, method, path, body):
        if path == "/api/owner/listening/options":
            return dict(
                engine=dict(profile=self.profile, state="ready", device="mps"),
                models=[dict(id="thinking", available=True, path="/Users/someone/weights")],
            )
        if path == "/api/owner/control/state":
            return dict(
                runs=list(self.runs.values()),
                presets=[
                    dict(
                        id="radio-basic",
                        name="Radio",
                        options=dict(
                            source=dict(
                                kind="radio",
                                ref="dublab",
                                label="dublab",
                                seconds=20,
                                route_preset="basic",
                            )
                        ),
                    ),
                    dict(
                        id="cloud",
                        name="Cloud",
                        options=dict(
                            provider_id="gemini",
                            reasoning_context="web",
                            source=dict(kind="radio", ref="dublab", label="dublab"),
                        ),
                    ),
                    dict(
                        id="mic",
                        name="Room",
                        options=dict(source=dict(kind="microphone", ref="0", label="Mac")),
                    ),
                ],
            )
        if path == "/api/owner/programs/state":
            return dict(
                programs=list(self.programs.values()),
                presets=[
                    dict(
                        id="loop-hour",
                        plan=dict(
                            kind="loop",
                            name="Hour",
                            cycles=2,
                            limits=dict(time_seconds=1800),
                            steps=[dict(source=dict(kind="radio", ref="dublab", label="dublab"))],
                        ),
                    ),
                    dict(
                        id="chain-gen",
                        plan=dict(
                            kind="chain",
                            allow_generation=True,
                            limits=dict(time_seconds=600),
                            steps=[
                                dict(
                                    generation="prompt",
                                    source=dict(kind="radio", ref="dublab", label="dublab"),
                                )
                            ],
                        ),
                    ),
                ],
            )
        if path == "/api/owner/control/circuit/stations":
            return dict(
                stations=[
                    dict(
                        id="dublab",
                        name="dublab",
                        state="admitted",
                        analysis=True,
                        publication=True,
                    ),
                    dict(
                        id="unread",
                        name="Unread",
                        state="unchecked",
                        analysis=True,
                        publication=False,
                    ),
                    dict(
                        id="closed",
                        name="Closed",
                        state="admitted",
                        analysis=False,
                        analysis_reason="The terms do not allow analysis.",
                    ),
                ]
            )
        if path == "/api/owner/control/plan/preview":
            return dict(preview="ok", preflight_valid=True, source=body["source"])
        if path == "/api/owner/control/run":
            run = dict(id=body["request_id"], status="running", options=body["options"])
            self.runs[run["id"]] = run
            return run
        if path == "/api/owner/programs/start":
            program = dict(id=body["request_id"], status="running", plan=body["plan"])
            self.programs[program["id"]] = program
            return program
        if path == "/api/owner/control/stop":
            self.runs[body["id"]]["status"] = "stopping"
            return self.runs[body["id"]]
        match = re.fullmatch(r"/api/owner/control/runs/(.+)", path)
        if match:
            if match.group(1) not in self.runs:
                raise BridgeError("owner_refused", status=404, outcome="refused")
            return self.runs[match.group(1)]
        match = re.fullmatch(r"/api/owner/programs/([^/]+)(/intervene)?", path)
        if match:
            if match.group(1) not in self.programs:
                raise BridgeError("owner_refused", status=404, outcome="refused")
            if match.group(2):
                self.programs[match.group(1)]["status"] = "stopping"
            return self.programs[match.group(1)]
        if path == "/api/owner/transport/state":
            return dict(mode="running")
        if path == "/api/owner/memory/akm-old":
            return dict(record=dict(auditum="a hum"), replay=dict(state="retained", key=HEX))
        if path == "/api/owner/memory/akm-dry":
            return dict(
                record=dict(auditum="x"), replay=dict(state="not_retained", reason="No clip")
            )
        return dict(
            path=path,
            note="local capture at /Users/someone/buffer.wav via 127.0.0.1:5191",
            stream="https://radio.example.org/home/live.mp3",
        )

    def posts(self):
        return [(p, json.loads(b) if b else None) for meth, p, b in self.calls if meth == "POST"]


def server(profile="listen", agent="arpa", **kw):
    kw.setdefault("oida_profile", "mac-mps")
    fake = kw.pop("fake", None) or FakeKhipu()
    return m.KhipuAgentServer(
        profile=profile,
        agent=agent,
        origin="http://127.0.0.1:5288",
        workspace="ws",
        transport=fake,
        **kw,
    ), fake


def call(srv, name, **arguments):
    response = srv.handle(
        dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=name, arguments=arguments))
    )
    result = response["result"]
    text = result["content"][0]["text"]
    return result["isError"], (text if result["isError"] else json.loads(text))


# ── the boundary ──────────────────────────────────────────────────────────────

FORBIDDEN = re.compile(
    r"covenant|credential|providers?/|probe|budget.*put|/transport/(?!state|agenda)|resume|"
    r"publication|publish|withdraw|authorit|/config|download|models/|adopt|grant|revoke|"
    r"station/(?!status|preview)|inscriptions/execute|/costs/|reasoning/(?!budget)|"
    r"sources/(?!registered)|/memory/export|/train/|upload|/mic/",
    re.I,
)


def test_each_profile_has_exactly_its_frozen_tools():
    assert m.PROFILES["read"] == (
        "status",
        "sources",
        "source",
        "presets",
        "runs",
        "run",
        "record",
        "executions",
        "execution",
        "station",
        "inscriptions",
        "inscription",
        "agenda",
        "costs",
        "now",
        "arrivals",
        "queue",
        "pools",
        "session",
        "session_brief",
        "report",
    )
    assert m.PROFILES["listen"] == m.PROFILES["read"] + (
        "prepare_listening",
        "prepare_relistening",
        "start_listening",
        "stop_listening",
        "reconcile",
        "send_arrival",
        "prepare_session",
        "start_session",
        "stop_session",
        "write_report",
    )
    assert set(m.ROUTES) == set(m.SCHEMAS) == set(m.DESCRIPTIONS) == set(m.PROFILES["listen"])
    for name in m.PROFILES["read"]:
        assert all(method == "GET" for method, _ in m.ROUTES[name]), name


def test_no_tool_reaches_an_owner_operation():
    posts = {path for routes in m.ROUTES.values() for method, path in routes if method == "POST"}
    assert posts == {
        "/api/owner/control/plan/preview",
        "/api/owner/control/run",
        "/api/owner/programs/start",
        "/api/owner/control/stop",
        "/api/owner/programs/{identifier}/intervene",
        # Delivering audio and ordering a listening: both start nothing by themselves.
        "/api/owner/arrivals",
        "/api/owner/queue",
        # Sessions: a preview starts nothing; the line holds the order; stop is the agent's own.
        "/api/owner/sessions/preview",
        "/api/owner/line",
        "/api/owner/sessions/{identifier}/{action}",
    }
    puts = {path for routes in m.ROUTES.values() for method, path in routes if method == "PUT"}
    # The one write that is not a listening: a report on a session.
    assert puts == {"/api/owner/sessions/{identifier}/reports/{report}"}
    for name, routes in m.ROUTES.items():
        assert not FORBIDDEN.search(name), name
        for method, path in routes:
            assert method in {"GET", "POST", "PUT"}
            assert not FORBIDDEN.search(path), (name, path)


def test_every_route_exists_in_the_real_app():
    from khipu.server import create_app

    app = create_app(
        owner_urls=dict(oida="http://127.0.0.1:5191", cosmoaudition="http://127.0.0.1:5193")
    )
    real = set()

    def walk(routes, prefix=""):
        for r in routes:
            if type(r).__name__ == "_IncludedRouter":
                inner = getattr(r, "router", None) or getattr(r, "original_router", None)
                walk(inner.routes if inner else [], prefix + (getattr(r, "prefix", "") or ""))
            elif getattr(r, "methods", None):
                for method in r.methods:
                    real.add((method, prefix + r.path))

    walk(app.routes)
    for name, routes in m.ROUTES.items():
        for route in routes:
            assert route in real, (name, route)


def test_any_agent_label_is_attribution_and_the_host_chooses_the_profile():
    # The label is free: the host decides who reads and who listens.
    for agent in ("arpa", "field-notes", "listener2"):
        srv, _ = server(profile="listen", agent=agent)
        assert srv.identity == f"agent:{agent}"
    for agent in ("", "A", "Arpa", "a_b", "x" * 40, "agent:arpa", "../x"):
        with pytest.raises(ValueError):
            server(profile="read", agent=agent)
    assert m._agent_of("agent-field-notes_abc12345") == "agent:field-notes"
    assert m._agent_of("358b9b46-bdf7-4f2d-9eef-946cddbf8842") is None


def test_a_reading_profile_has_no_listening_tools():
    srv, fake = server(profile="read", agent="reader")
    names = [
        t["name"]
        for t in srv.handle(dict(jsonrpc="2.0", id=1, method="tools/list"))["result"]["tools"]
    ]
    assert names == list(m.READ)
    error, text = call(
        srv, "start_listening", payload={}, digest=HEX, request_id="agent-reader_12345678"
    )
    assert error and "has no tool" in text
    assert fake.posts() == []


# ── preparing and starting ────────────────────────────────────────────────────


def test_preparing_executes_nothing_and_fits_the_envelope():
    srv, fake = server()
    error, prep = call(srv, "prepare_listening", preset="radio-basic", seconds=30)
    assert not error
    assert prep["status"] == "prepared_not_executed" and prep["envelope"] == dict(
        inside=True, reasons=[]
    )
    assert [p for p, _ in fake.posts()] == ["/api/owner/control/plan/preview"]
    assert prep["payload"]["options"]["source"]["seconds"] == 30
    assert re.fullmatch(r"[a-f0-9]{64}", prep["digest"])


def test_the_digest_cannot_be_skipped_or_reused_for_another_payload():
    srv, fake = server()
    _, prep = call(srv, "prepare_listening", preset="radio-basic")
    error, text = call(
        srv,
        "start_listening",
        payload=prep["payload"],
        digest="b" * 64,
        request_id="agent-arpa_k1234567",
    )
    assert error and "prepare it again" in text
    changed = json.loads(json.dumps(prep["payload"]))
    changed["options"]["source"]["seconds"] = 60
    error, _ = call(
        srv,
        "start_listening",
        payload=changed,
        digest=prep["digest"],
        request_id="agent-arpa_k1234567",
    )
    assert error
    assert all(p != "/api/owner/control/run" for p, _ in fake.posts())
    error, started = call(
        srv,
        "start_listening",
        payload=prep["payload"],
        digest=prep["digest"],
        request_id="agent-arpa_k1234567",
    )
    assert not error and started["outcome"] == "started"
    runs = [b for p, b in fake.posts() if p == "/api/owner/control/run"]
    assert len(runs) == 1 and runs[0]["request_id"] == "agent-arpa_k1234567"
    assert runs[0]["initiator_class"] == "model_proposed_admitted"


def test_a_new_generation_voids_a_preparation():
    srv, fake = server()
    _, prep = call(srv, "prepare_listening", preset="radio-basic")
    fake.generation = "g2"  # Khipu restarted
    error, text = call(
        srv,
        "start_listening",
        payload=prep["payload"],
        digest=prep["digest"],
        request_id="agent-arpa_k1234567",
    )
    assert error and "restarted" in text
    assert all(p != "/api/owner/control/run" for p, _ in fake.posts())
    # The tool itself still works under the new generation.
    error, state = call(srv, "status")
    assert not error and state["generation"] == "g2"


def test_request_ids_carry_the_agent_and_nothing_else():
    srv, _ = server()
    _, prep = call(srv, "prepare_listening", preset="radio-basic")
    for rid in ("agent-reader_12345678", "arpa-12345678", "agent-arpa_x", "agent-arpa_../../x"):
        error, _ = call(
            srv, "start_listening", payload=prep["payload"], digest=prep["digest"], request_id=rid
        )
        assert error, rid


def test_an_uncertain_start_is_never_retried_and_reconciles_by_reading():
    srv, fake = server()
    _, prep = call(srv, "prepare_listening", preset="radio-basic")
    fake.fail_post = "/api/owner/control/run"
    error, result = call(
        srv,
        "start_listening",
        payload=prep["payload"],
        digest=prep["digest"],
        request_id="agent-arpa_unsure01",
    )
    assert not error and result["outcome"] == "unknown" and "reconcile" in result["next"]
    assert len([p for p, _ in fake.posts() if p == "/api/owner/control/run"]) == 1
    before = len(fake.posts())
    error, rec = call(srv, "reconcile", request_id="agent-arpa_unsure01")
    assert not error and rec["outcome"] == "not_admitted"
    assert len(fake.posts()) == before  # reconciling only reads


# ── the envelope ──────────────────────────────────────────────────────────────


def test_cloud_web_microphone_and_generation_fall_outside_the_envelope():
    srv, _ = server()
    _, cloud = call(srv, "prepare_listening", preset="cloud")
    assert not cloud["envelope"]["inside"]
    reasons = " ".join(cloud["envelope"]["reasons"])
    assert "not local" in reasons and "web" in reasons
    _, mic = call(srv, "prepare_listening", preset="mic")
    assert "microphone" in " ".join(mic["envelope"]["reasons"])
    _, gen = call(srv, "prepare_listening", preset="chain-gen")
    assert "generation" in " ".join(gen["envelope"]["reasons"])


def test_outside_the_envelope_starts_only_when_eme_approved():
    srv, fake = server()
    _, cloud = call(srv, "prepare_listening", preset="cloud")
    error, text = call(
        srv,
        "start_listening",
        payload=cloud["payload"],
        digest=cloud["digest"],
        request_id="agent-arpa_cloud001",
    )
    assert error and "Outside the envelope" in text
    error, started = call(
        srv,
        "start_listening",
        payload=cloud["payload"],
        digest=cloud["digest"],
        request_id="agent-arpa_cloud001",
        envelope="approved_by_owner",
    )
    assert not error and started["envelope"] == "approved_by_owner"


def test_under_the_stub_profile_no_model_listens_so_the_envelope_says_so():
    srv, fake = server(fake=FakeKhipu(profile="stub"))
    _, state = call(srv, "status")
    assert state["oida"]["profile"] == "stub" and state["envelope"]["profile_ok"] is False
    _, prep = call(srv, "prepare_listening", preset="radio-basic")
    assert not prep["envelope"]["inside"] and "stub" in prep["envelope"]["reasons"][0]
    error, _ = call(
        srv,
        "start_listening",
        payload=prep["payload"],
        digest=prep["digest"],
        request_id="agent-arpa_stub0001",
    )
    assert error


def test_programs_are_bounded_in_wall_time_with_a_real_deadline():
    srv, fake = server()
    _, hour = call(srv, "prepare_listening", preset="loop-hour", minutes=60, cycles=3)
    assert hour["envelope"]["inside"], hour["envelope"]
    assert hour["payload"]["plan"]["limits"] == dict(time_seconds=3600, deadline="cancel")
    _, long = call(srv, "prepare_listening", preset="loop-hour", minutes=90)
    assert not long["envelope"]["inside"] and "more than 60" in long["envelope"]["reasons"][0]
    error, started = call(
        srv,
        "start_listening",
        payload=hour["payload"],
        digest=hour["digest"],
        request_id="agent-arpa_loop0001",
    )
    assert not error and [p for p, _ in fake.posts()][-1] == "/api/owner/programs/start"
    # With minutes, a run preset is the same listening repeated in a bounded loop.
    error, looped = call(srv, "prepare_listening", preset="radio-basic", minutes=20)
    plan = looped["payload"]["plan"]
    assert not error and looped["kind"] == "program" and looped["envelope"]["inside"]
    assert plan["kind"] == "loop" and plan["cycles"] == 20 and len(plan["steps"]) == 1
    assert plan["limits"] == dict(time_seconds=1200, max_operations=20, deadline="cancel")
    from khipu.program_contracts import Plan

    step = Plan.model_validate(
        plan | dict(steps=[dict(source=dict(kind="radio", ref="dublab", label="dublab"))])
    )
    assert step.cycles == 20 and step.limits.deadline == "cancel"
    assert call(srv, "prepare_listening", preset="radio-basic", cycles=3)[0]


def test_sources_are_admitted_stations_and_relistening_uses_a_retained_sound():
    srv, _ = server()
    error, text = call(srv, "prepare_listening", preset="radio-basic", station_id="closed")
    assert error and "not admitted for analysis" in text
    error, text = call(srv, "prepare_listening", preset="radio-basic", station_id="nowhere")
    assert error
    error, unread = call(srv, "prepare_listening", preset="radio-basic", station_id="unread")
    assert (
        not error
        and unread["station_terms"]["publication"] is False
        and "publishing" in unread["station_terms"]["note"]
    )
    assert unread["payload"]["options"]["source"]["ref"] == "unread"
    error, prep = call(srv, "prepare_relistening", run_id="agent-arpa_old", preset="radio-basic")
    assert not error
    source = prep["payload"]["options"]["source"]
    assert (
        source["kind"] == "library" and source["ref"] == HEX and source["route_preset"] == "basic"
    )
    # Only the Library clip explicitly linked to the run's record counts: no other digest in the run.
    error, text = call(srv, "prepare_relistening", run_id="agent-arpa_dry", preset="radio-basic")
    assert error and "retained no sound" in text
    error, text = call(srv, "prepare_relistening", run_id="agent-arpa_new", preset="radio-basic")
    assert error and "no listening record" in text


def test_stopping_only_what_this_agent_started():
    srv, fake = server()
    error, _ = call(srv, "stop_listening", id="someone-elses-run")
    assert error
    _, prep = call(srv, "prepare_listening", preset="radio-basic")
    call(
        srv,
        "start_listening",
        payload=prep["payload"],
        digest=prep["digest"],
        request_id="agent-arpa_stopme01",
    )
    error, stopped = call(srv, "stop_listening", id="agent-arpa_stopme01")
    assert not error and stopped["outcome"] == "stop_requested"
    assert fake.posts()[-1] == ("/api/owner/control/stop", {"id": "agent-arpa_stopme01"})


# ── what reaches the agent ────────────────────────────────────────────────────


def test_local_paths_and_addresses_never_reach_the_agent():
    srv, _ = server(profile="read", agent="reader")
    _, value = call(srv, "executions")
    text = json.dumps(value)
    assert "/Users/" not in text and "127.0.0.1" not in text and "<local path>" in text
    # A public URL keeps its path, even when it looks like a local folder name.
    assert value["stream"] == "https://radio.example.org/home/live.mp3"
    assert (
        m.scrub("file:///Users/someone/a.wav and /private/tmp/x") == "<local path> and <local path>"
    )
    _, state = call(srv, "status")
    assert "/Users/" not in json.dumps(state)


def test_a_stopped_khipu_is_a_state_not_an_error():
    fake = FakeKhipu()
    srv, _ = server(fake=fake)
    fake.down = True
    error, state = call(srv, "status")
    assert not error and state["khipu"].startswith("not running") and "owner" in state["advice"]


def test_the_operator_hold_marker_is_only_looked_at_when_configured(tmp_path):
    marker = tmp_path / "STOP"
    srv, _ = server(hold_marker=marker)
    assert call(srv, "status")[1]["operator_hold"] == "absent"
    marker.write_text("")
    assert call(srv, "status")[1]["operator_hold"] == "present"
    srv, _ = server()
    assert call(srv, "status")[1]["operator_hold"] == "not configured"


def test_without_a_named_profile_any_model_profile_fits_and_stub_never_does():
    srv, _ = server(oida_profile=None, fake=FakeKhipu(profile="cuda-server"))
    assert call(srv, "prepare_listening", preset="radio-basic")[1]["envelope"]["inside"]
    assert call(srv, "status")[1]["envelope"]["profile_ok"] is True
    srv, _ = server(oida_profile=None, fake=FakeKhipu(profile="stub"))
    prep = call(srv, "prepare_listening", preset="radio-basic")[1]
    assert not prep["envelope"]["inside"] and "no model hears" in prep["envelope"]["reasons"][0]


def test_json_rpc_over_stdio():
    srv, _ = server(profile="read", agent="reader")
    lines = [
        dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-06-18")),
        dict(jsonrpc="2.0", method="notifications/initialized"),
        dict(jsonrpc="2.0", id=2, method="tools/list"),
        dict(jsonrpc="2.0", id=3, method="nope"),
    ]
    out = io.StringIO()
    m.serve(srv, io.StringIO("\n".join(json.dumps(x) for x in lines) + "\nnot json\n"), out)
    responses = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r.get("id") for r in responses] == [1, 2, 3, None]
    assert responses[0]["result"]["serverInfo"]["name"] == "khipu-read"
    assert len(responses[1]["result"]["tools"]) == len(m.READ)
    assert responses[2]["error"]["code"] == -32601 and responses[3]["error"]["code"] == -32700


def test_initialize_version_sync_and_protocol_validation():
    import khipu

    srv, _ = server(profile="read", agent="reader")
    assert m.VERSION == khipu.__version__
    ok = srv.handle(dict(jsonrpc="2.0", id=1, method="initialize", params={}))
    assert ok["result"]["protocolVersion"] == m.PROTOCOL
    assert ok["result"]["serverInfo"]["version"] == khipu.__version__
    for bad in (123, ["2025-06-18"], {"v": "1"}, "", "   "):
        err = srv.handle(
            dict(jsonrpc="2.0", id=2, method="initialize", params=dict(protocolVersion=bad))
        )
        assert err["error"]["code"] == -32602


def test_reading_follows_the_running_workspace_and_listening_only_arpas_own():
    fake = FakeKhipu()
    reader = m.KhipuAgentServer(
        profile="read", agent="reader", origin="http://127.0.0.1:5288", workspace="", transport=fake
    )
    error, state = call(reader, "status")
    assert not error and state["khipu"] == "running" and state["workspace"] == "ws"
    with pytest.raises(ValueError):
        m.KhipuAgentServer(
            profile="listen",
            agent="arpa",
            origin="http://127.0.0.1:5288",
            workspace="",
            transport=fake,
        )
    arpa = m.KhipuAgentServer(
        profile="listen",
        agent="arpa",
        origin="http://127.0.0.1:5288",
        workspace="ws_arpa",
        transport=fake,
    )
    error, state = call(arpa, "status")
    assert (
        not error and state["khipu"] == "running another workspace" and "owner" in state["advice"]
    )
    assert state["bound_workspace"] == "ws_arpa"
    error, _ = call(arpa, "prepare_listening", preset="radio-basic")
    assert error
    assert fake.posts() == []


def test_a_station_row_is_read_from_the_registry_and_never_its_stream():
    srv, fake = server(profile="read", agent="reader")
    error, row = call(srv, "source", station_id="dublab")
    assert not error and row["id"] == "dublab"
    assert all("/sources/radio/" not in path for _, path, _ in fake.calls)
    error, _ = call(srv, "source", station_id="nowhere")
    assert error


def test_reading_tools_keep_their_arguments_inside_fixed_shapes():
    srv, fake = server(profile="read", agent="reader")
    assert not call(srv, "executions", text="water", kind="loop", limit=5)[0]
    assert (
        fake.calls[-1][1] == "/api/owner/history/executions?limit=5&offset=0&kind=loop&text=water"
    )
    assert not call(srv, "execution", kind="run", id="agent-arpa_old")[0]
    assert fake.calls[-1][1].startswith("/api/owner/history/executions/run/agent-arpa_old?")
    assert not call(srv, "record", record_id="akm-old", view="stack")[0]
    assert fake.calls[-1][1] == "/api/owner/memory/akm-old/stack"
    for name, arguments in (
        ("execution", dict(kind="../owner", id="x")),
        ("execution", dict(kind="run", id="a/b")),
        ("executions", dict(kind="everything")),
        ("record", dict(record_id="../export")),
        ("record", dict(record_id="akm-old", view="export")),
        ("run", dict(id="x?grant=1")),
    ):
        before = len(fake.calls)
        assert call(srv, name, **arguments)[0], (name, arguments)
        assert len(fake.calls) == before


def test_against_the_real_application_and_its_workspace_middleware(tmp_path, monkeypatch):
    """Every read tool through Khipu's own app: real routes, real workspace and generation headers."""
    from fastapi.testclient import TestClient

    from khipu.server import create_app
    from khipu.workspace import WorkspaceRegistry

    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "transport-store"))
    registry = WorkspaceRegistry(tmp_path / "workspaces", tmp_path / "trials")
    registry.ensure_defaults()
    registry.create(slug="arpa", name="Listening agent", kind="project")
    context = registry.publish_active("arpa", generation="g1")
    app = create_app(
        owner_urls={"oida": "http://127.0.0.1:19993"},
        workspace_context=context,
        workspace_registry=registry,
    )
    client = TestClient(app, client=("127.0.0.1", 12345))
    seen = []

    def transport(method, path, payload, headers):
        seen.append((method, path))
        response = client.request(
            method, path, content=payload, headers={**headers, "Content-Type": "application/json"}
        )
        if response.status_code >= 400:
            raise BridgeError("owner_refused", status=response.status_code, outcome="refused")
        return response.json(), dict(response.headers)

    arpa = m.KhipuAgentServer(
        profile="listen",
        agent="arpa",
        origin="http://127.0.0.1:5288",
        workspace=context.id,
        transport=transport,
    )
    error, state = call(arpa, "status")
    assert not error and state["khipu"] == "running" and state["workspace"] == "arpa"
    # Oída is not connected in this fixture: no profile, so nothing fits the envelope.
    assert state["oida"]["profile"] is None and state["envelope"]["profile_ok"] is False
    assert call(arpa, "presets") == (False, dict(program_presets=[], run_presets=[]))
    assert call(arpa, "runs") == (False, dict(programs=[], runs=[]))
    error, sources = call(arpa, "sources")
    stations = sources["stations"]["stations"]
    assert not error and stations and {"id", "state", "analysis", "publication"} <= set(stations[0])
    assert call(arpa, "source", station_id=stations[0]["id"])[1]["id"] == stations[0]["id"]
    assert call(arpa, "executions")[1]["executions"] == []
    assert not call(arpa, "agenda")[0]
    assert call(arpa, "run", id="agent-arpa_nothing0")[0]
    error, text = call(arpa, "prepare_listening", preset="none")
    assert error and "No existing preset" in text
    assert all(method == "GET" for method, _ in seen)
    # The owner makes two presets (as an owner would in Khipu); the agent prepares from them.
    owner = {
        "X-Khipu-Workspace": context.id,
        "X-Khipu-Generation": "g1",
        "Origin": "http://testserver",
    }
    station = next(s for s in stations if s["analysis"])
    refused = next(s for s in stations if s["analysis"] is False)
    source = dict(kind="radio", ref=station["id"], label=station["name"], seconds=30.0)
    assert (
        client.post(
            "/api/owner/control/presets",
            headers=owner,
            json=dict(id="minute", name="Minute", options=dict(source=source)),
        ).status_code
        == 200
    )
    plan = dict(
        kind="loop",
        name="Hour",
        cycles=2,
        limits=dict(time_seconds=600),
        steps=[dict(source=source)],
    )
    assert (
        client.post(
            "/api/owner/programs/presets", headers=owner, json=dict(id="hour", plan=plan)
        ).status_code
        == 200
    )
    seen.clear()
    error, minute = call(arpa, "prepare_listening", preset="minute", seconds=45)
    assert not error and minute["payload"]["options"]["source"]["seconds"] == 45
    assert minute["preview"] and "unknown" in minute["envelope"]["reasons"][0]
    from khipu.program_contracts import Plan

    error, looped = call(arpa, "prepare_listening", preset="minute", minutes=30)
    assert not error and Plan.model_validate(looped["payload"]["plan"]).cycles == 24
    error, hour = call(arpa, "prepare_listening", preset="hour", minutes=60, cycles=4)
    limits = hour["payload"]["plan"]["limits"]
    assert not error and limits["time_seconds"] == 3600 and limits["deadline"] == "cancel"
    error, text = call(arpa, "prepare_listening", preset="minute", station_id=refused["id"])
    assert error and "not admitted for analysis" in text
    # Khipu's own preview accepted both payloads, and nothing but the preview was posted.
    assert {path for method, path in seen if method == "POST"} == {
        "/api/owner/control/plan/preview"
    }
    assert call(arpa, "runs")[1] == dict(programs=[], runs=[])
    assert call(arpa, "reconcile", request_id="agent-arpa_nothing0")[1]["outcome"] == "not_admitted"
    # The reader without a workspace follows the running one; another workspace's agent does not act.
    reader = m.KhipuAgentServer(
        profile="read",
        agent="reader",
        origin="http://127.0.0.1:5288",
        workspace="",
        transport=transport,
    )
    assert call(reader, "status")[1]["workspace"] == "arpa"
    # Khipu moves to another workspace: the owner middleware refuses a mutation with the stale generation.
    registry.publish_active("testing", generation="g2")
    with pytest.raises(BridgeError) as refused:
        arpa.call("POST", "/api/owner/control/plan/preview", dict(source=dict(kind="radio")))
    assert refused.value.status == 409
