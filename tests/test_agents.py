"""Agents: the owner's switches, sessions an agent orders, and the reports it writes.

Each switch is refused by name, to the session service and through khipu-mcp over the app's
real routes; an agent conducts a session from its order to its report on stub owners.
"""

import json

import pytest
import test_sessions
from test_listening_queue import ORIGINS, controls, preset, through

from khipu import agent_access, pools, sessions
from khipu.agent_access import AgentAccess

world = test_sessions.world
order = test_sessions.order
ARPA = "agent:arpa"


def switch(world, **changes):
    store = AgentAccess(world.tmp / "station" / "agents")
    return store.update(changes, store.read()["revision"])


def refused(world, raw, *, agent=ARPA, approved=False):
    with pytest.raises(sessions.SessionError) as caught:
        world.sessions.prepare(raw, agent=agent, approved=approved)
    return caught.value.status, str(caught.value.detail)


# -- the switches ------------------------------------------------------------------------------


def test_the_defaults_and_an_unreadable_file_closes_every_switch(tmp_path, monkeypatch):
    store = AgentAccess(tmp_path / "agents")
    value = store.read()
    assert value["contract"] == "khipu/agent-access/v2" and value["revision"] == 0
    assert value["sources"] == {"radio": True, "pools": True, "inputs": False}
    assert value["deciders"] == {"local": True, "external": False}
    assert (value["generation"], value["discovery"], value["persons_notes"]) == (False,) * 3
    assert value["sessions"] == {"own_word_hours": 3} and value["reports"] is True
    # A v1 file (one switch) reads as v2 with the rest at their defaults.
    (tmp_path / "agents").mkdir()
    store.path.write_text(
        json.dumps(dict(contract="khipu/agent-access/v1", revision=4, persons_notes=True))
    )
    old = store.read()
    assert old["persons_notes"] is True and old["revision"] == 4 and old["sources"]["radio"] is True
    saved = store.update({"sources": {"inputs": True}}, 4)
    assert saved["contract"] == "khipu/agent-access/v2" and saved["persons_notes"] is True
    for wrong in (
        {"sources": {"tv": True}},
        {"sources": {"radio": "yes"}},
        {"sessions": {"own_word_hours": 25}},
        {"sessions": {"own_word_hours": 2.5}},
        {"sessions": {"own_word_hours": 2, "more": 1}},
        {"generation": 1},
        {"anything": True},
    ):
        with pytest.raises(ValueError):
            store.update(wrong, 5)
    with pytest.raises(agent_access.AccessConflict):
        store.update({"reports": False}, 4)
    # With no workspace to read, every switch an agent could use is off.
    monkeypatch.setattr("khipu.state_paths.station_root", lambda: None)
    closed = agent_access.current()
    assert not any(closed["sources"].values()) and not any(closed["deciders"].values())
    assert closed["reports"] is False and closed["sessions"]["own_word_hours"] == 0


def external_decider():
    return dict(
        enabled=True,
        decider="provider:google",
        model_id="fixture",
        allow_external_text=True,
        allow_external_memory=True,
        allow_external_speech=True,
    )


def test_every_switch_refuses_an_agent_by_its_name_and_never_the_owner(world):
    a, _b = world.stations
    radio = order(sources=dict(radio=dict(stations=[a])))
    inputs = order(sources=dict(inputs=[dict(input="0")]))
    local = order(recursion=dict(enabled=True, decider="akouo"))
    external = order(recursion=external_decider())
    # Defaults: radio, pools and local deciders on; inputs and other deciders off.
    for allowed in (order(), radio, local):
        assert world.sessions.prepare(allowed, agent=ARPA)[0]["digest"]
    assert refused(world, inputs) == (
        403,
        "The computer's inputs are off for agents in this workspace (switch sources.inputs)",
    )
    assert refused(world, external)[1].endswith("(switch deciders.external)")
    switch(world, sources={"radio": False, "pools": False, "inputs": True},
           deciders={"local": False, "external": True})  # fmt: skip
    assert refused(world, radio)[1].endswith("(switch sources.radio)")
    assert refused(world, order())[1].endswith("(switch sources.pools)")
    heard_in = order(
        sources=dict(inputs=[dict(input="0")]), recursion=dict(enabled=True, decider="akouo")
    )
    assert refused(world, heard_in)[1].endswith("(switch deciders.local)")
    assert world.sessions.prepare(inputs, agent=ARPA)[0]["digest"]
    # The owner orders what an agent may not.
    for raw in (radio, order(), local):
        assert world.sessions.prepare(raw)[0]["digest"]
    # The report switch, at the session service.
    switch(world, sources={"pools": True}, reports=False)
    for approved in (True, False):
        assert refused(world, external, approved=approved) == (
            403,
            "An agent cannot grant external access",
        )
    preview = world.sessions.prepare(external)[0]
    with pytest.raises(sessions.SessionError, match="local operator"):
        world.sessions.start(external, preview["digest"], origin={"ingress": "tailnet"})
    value = test_sessions.run(world, order(timing=dict(form="bounded", sounds=1)))
    with pytest.raises(sessions.SessionError, match=r"\(switch reports\)"):
        world.sessions.write_report(value["id"], "rep_noted", dict(title="t", text="x"), agent=ARPA)


def test_an_agents_own_word_bounds_its_hours_and_the_owners_approval_lifts_it(world):
    long = order(timing=dict(form="bounded", hours=4))
    status, detail = refused(world, long)
    assert status == 403 and "3 hours an agent listens on its own word" in detail
    assert "(switch sessions.own_word_hours)" in detail
    preview = world.sessions.prepare(long, agent=ARPA, approved=True)[0]
    assert preview["ceiling"]["hours"] != 3
    # An open session an agent starts ends at its own word.
    preview = world.sessions.prepare(order(timing=dict(form="open")), agent=ARPA)[0]
    assert preview["ceiling"]["hours"] == 3
    switch(world, sessions={"own_word_hours": 0})
    status, detail = refused(world, order())
    assert status == 403 and "the owner approves each one" in detail
    assert world.sessions.prepare(order(), agent=ARPA, approved=True)[0]["digest"]


def test_an_open_session_of_an_agent_ends_at_its_own_word_and_says_it(world, monkeypatch):
    switch(world, sessions={"own_word_hours": 1})
    original = world.control.listen

    def listen(source, *, operation_id):
        world.clock.now += 4000  # one window takes longer than the agent's hour
        return original(source, operation_id=operation_id)

    monkeypatch.setattr(world.control, "listen", listen)
    raw = order(timing=dict(form="open"), hearing=dict(file=dict(mode="first")))
    preview = world.sessions.prepare(raw, agent=ARPA)[0]
    started = world.sessions.start(
        raw, preview["digest"], origin=dict(ingress="loopback"), agent=ARPA
    )
    world.sessions.live[started["id"]]["thread"].join(20)
    value = world.sessions.get(started["id"])
    assert value["agent_ceiling_hours"] == 1 and value["origin"]["agent"] == ARPA
    assert "approved_by_owner" not in value["origin"]
    assert value["end"] == "ceiling" and value["windows"] == 1
    assert value["end_reason"] == "The 1 hour an agent listens on its own word"


def test_an_agent_stops_only_its_own_session_and_the_record_says_who(world):
    import threading

    release = threading.Event()
    original = world.control.listen

    def listen(source, *, operation_id):
        release.wait(10)
        return original(source, operation_id=operation_id)

    world.control.listen = listen
    raw = order(timing=dict(form="open"))
    preview = world.sessions.prepare(raw)[0]
    owners = world.sessions.start(raw, preview["digest"], origin=dict(ingress="loopback"))
    with pytest.raises(sessions.SessionError, match="only a session it started"):
        world.sessions.stop(owners["id"], agent=ARPA)
    world.sessions.stop(owners["id"])
    release.set()
    world.sessions.live[owners["id"]]["thread"].join(20)
    assert world.sessions.get(owners["id"])["end_reason"] == "Stopped by its owner"
    release.clear()
    preview = world.sessions.prepare(raw, agent=ARPA)[0]
    mine = world.sessions.start(raw, preview["digest"], origin=dict(ingress="loopback"), agent=ARPA)
    world.sessions.stop(mine["id"], agent=ARPA)
    release.set()
    world.sessions.live[mine["id"]]["thread"].join(20)
    assert world.sessions.get(mine["id"])["end_reason"] == "Stopped by the agent that started it"


def test_an_agent_continues_its_interrupted_session_only_as_the_switches_allow_now(
    world, monkeypatch
):
    raw = order()
    preview = world.sessions.prepare(raw, agent=ARPA)[0]
    launch = world.sessions._launch
    monkeypatch.setattr(world.sessions, "_launch", lambda value: None)
    started = world.sessions.start(raw, preview["digest"], agent=ARPA)
    value = world.sessions.get(started["id"])
    value["state"] = "interrupted"
    world.sessions.save(value)
    world.control.reserved_by = None
    # The owner turned pools off for agents while the session was interrupted.
    switch(world, sources={"pools": False})
    with pytest.raises(sessions.SessionError, match=r"\(switch sources.pools\)"):
        world.sessions.resume(started["id"], agent=ARPA)
    assert world.sessions.get(started["id"])["state"] == "interrupted"
    assert world.control.reserved_by is None
    switch(world, sources={"pools": True})
    monkeypatch.setattr(world.sessions, "_launch", launch)
    world.sessions.resume(started["id"], agent=ARPA)
    world.sessions.live[started["id"]]["thread"].join(20)
    assert world.sessions.get(started["id"])["state"] == "ended"


# -- reports ---------------------------------------------------------------------------------


def test_reports_are_free_text_beside_the_session_with_its_basis_and_their_authors(world):
    value = test_sessions.run(world, order())
    records = [m["record"] for m in value["moves"] if m.get("record")]
    assert records
    write = world.sessions.write_report
    draft = write(value["id"], "rep_arpa-1", dict(title="Night field", text="The *long* tone.",
                                                  cites=records[:1], expected_revision=0), agent=ARPA)  # fmt: skip
    assert draft["contract"] == "khipu/session-report/v1" and draft["state"] == "draft"
    assert draft["authors"] == [{"kind": "agent", "label": "arpa"}] and draft["revision"] == 1
    basis = draft["basis"]
    assert basis["preset"] == "whole" and basis["decider"] == "fixed" and basis["windows"] == 3
    assert basis["session_state"] == "ended" and len(basis["sources"]) == 2
    # Drafts: to their authors and the owner; another agent sees only final reports.
    assert [r["id"] for r in world.sessions.reports(value["id"], agent="agent:other")] == []
    assert [r["id"] for r in world.sessions.reports(value["id"], agent=ARPA)] == ["rep_arpa-1"]
    assert [r["id"] for r in world.sessions.reports(value["id"])] == ["rep_arpa-1"]
    for body, why in (
        (dict(title="t", text="x", cites=["akm_elsewhere"], expected_revision=1), "cites"),
        (dict(title="t", text="x", expected_revision=0), "changed since it was read"),
        (dict(title="", text="x", expected_revision=1), "title"),
        (dict(title="t", text="", expected_revision=1), "text"),
        (dict(title="t", text="x", state="published", expected_revision=1), "state"),
        (
            dict(
                title="t",
                text="x",
                authors=[{"kind": "agent", "label": "arpa"}, {"kind": "person"}],
                expected_revision=1,
            ),
            "names no person",
        ),  # fmt: skip
    ):
        with pytest.raises(sessions.SessionError, match=why):
            write(value["id"], "rep_arpa-1", body, agent=ARPA)
    with pytest.raises(sessions.SessionError, match="only by one of its authors"):
        write(value["id"], "rep_arpa-1", dict(title="t", text="mine now", expected_revision=1),
              agent="agent:other")  # fmt: skip
    final = write(value["id"], "rep_arpa-1", dict(title="Night field", text="The long tone, again.",
                                                  state="final", expected_revision=1), agent=ARPA)  # fmt: skip
    assert final["revision"] == 2 and final["earlier"] == [draft["sha256"]]
    assert world.sessions.get(value["id"])["report"] == "rep_arpa-1"
    assert [r["id"] for r in world.sessions.reports(value["id"], agent="agent:other")] == [
        "rep_arpa-1"
    ]
    # The owner answers it; an answer is to a report on the same session.
    answer = write(value["id"], "rep_reply", dict(title="Reply", text="Yes.", responds_to="rep_arpa-1",
                                                  expected_revision=0))  # fmt: skip
    assert answer["authors"] == [{"kind": "person"}] and answer["responds_to"] == "rep_arpa-1"
    with pytest.raises(sessions.SessionError, match="only by one of its authors"):
        write(value["id"], "rep_arpa-1", dict(title="t", text="x", expected_revision=2))
    # A report adds nothing to a record: the session's moves are as they were.
    assert world.sessions.get(value["id"])["moves"] == value["moves"]


# -- through khipu-mcp, over the app's real routes ---------------------------------------------


@pytest.fixture
def desk(service, tmp_path, monkeypatch):
    """The real app on stub owners: Control borrows the conftest's doubles, the line ticks by hand."""
    from fastapi.testclient import TestClient

    from khipu.server import create_app

    stub, _calls, seen, _record = service
    root = tmp_path / "sounds"
    (root / "field").mkdir(parents=True)
    (root / "field" / "a.wav").write_bytes(test_sessions.tone(20.0))
    (root / "field" / "b.wav").write_bytes(test_sessions.tone(10.0, fill=b"\x02\x00"))
    for name, value in dict(
        KHIPU_FOLDER_ROOTS=root, KHIPU_STATION_ROOT=tmp_path / "ws" / "station",
        AKOUSMATA_PATH=tmp_path / "ws" / "akousmata", KHIPU_WORKSPACE_ID="ws_fixture",
        KHIPU_ARRIVALS_ROOT=tmp_path / "operator" / "arrivals",
    ).items():  # fmt: skip
        monkeypatch.setenv(name, str(value))
    monkeypatch.setattr("khipu.owner_binding.workspace_ready", lambda: True)
    monkeypatch.setattr(
        "khipu.source_inputs._owner_request",
        lambda origin, path, **kw: controls() if path == "/listening/options" else {},
    )
    pool = pools.save_pool(
        "field",
        pools.PoolChanges(name="Field", folders=[pools.FolderChange(path=str(root / "field"))]),
        0,
    )
    pools.read_folder("field", pool["folders"][0]["id"])
    app = create_app(owner_urls=ORIGINS)
    http = TestClient(app, client=("127.0.0.1", 50000))
    control = app.state.transport().control()
    control.listen, control.call, control.situated = stub.listen, stub.call, stub.situated
    saved = http.post("/api/owner/control/presets", json=preset())
    assert saved.status_code == 200, saved.text
    return app, http, seen


def arpa(http):
    from khipu import agent_mcp

    return agent_mcp.KhipuAgentServer(
        profile="listen", agent="arpa", origin="http://127.0.0.1:5388", workspace="ws",
        transport=through(http),
    )  # fmt: skip


def tool(srv, name, **arguments):
    response = srv.handle(dict(jsonrpc="2.0", id=1, method="tools/call",
                               params=dict(name=name, arguments=arguments)))  # fmt: skip
    result = response["result"]
    text = result["content"][0]["text"]
    return result["isError"], (text if result["isError"] else json.loads(text))


def session_order(**changes):
    value = dict(title="Field, twice", sources=dict(pools=[dict(pool="field")]),
                 timing=dict(form="bounded", sounds=2), listening=dict(preset="quiet"))  # fmt: skip
    value.update(changes)
    return value


def test_an_agent_conducts_a_session_from_its_order_to_its_report(desk):
    app, http, seen = desk
    srv = arpa(http)
    error, listing = tool(srv, "pools")
    # The pool remote (what the phone sent) is always there, beside the owner's pools.
    assert not error and {p["id"] for p in listing["pools"]} == {"remote", "field"}
    error, prepared = tool(srv, "prepare_session", order=session_order())
    assert not error, prepared
    digest = prepared["preview"]["digest"]
    error, started = tool(srv, "start_session", order=session_order(), digest=digest,
                          request_id="agent-arpa_session01")  # fmt: skip
    assert not error and started["outcome"] == "queued", started
    session = started["session"]
    app.state.transport().tick()
    service = app.state.sessions()
    service.live[session]["thread"].join(20)
    error, value = tool(srv, "session", session=session)
    assert not error and value["state"] == "ended" and value["end"] == "sounds_heard"
    # Two sounds: the longer file is heard in two windows of the preset.
    assert (
        value["origin"]["agent"] == ARPA
        and value["sounds"] == 2
        and len(seen) == value["windows"] == 3
    )
    error, mine = tool(srv, "session")
    assert [s["id"] for s in mine["sessions"]] == [session]
    error, reconciled = tool(srv, "reconcile", request_id="agent-arpa_session01")
    assert not error and reconciled["outcome"] == "admitted", reconciled
    error, brief = tool(srv, "session_brief", session=session)
    records = [m["record"] for m in brief["moves"] if m.get("record")]
    assert not error and len(brief["moves"]) == 3 and records
    error, written = tool(srv, "write_report", session=session, report="rep_field-twice",
                          title="Field, twice", text="Two files; the second is quieter.",
                          cites=records[:1], state="final")  # fmt: skip
    assert not error and written["authors"] == [{"kind": "agent", "label": "arpa"}], written
    assert written["basis"]["preset"] == "quiet" and written["basis"]["session_state"] == "ended"
    error, reports = tool(srv, "report", session=session)
    assert [r["id"] for r in reports["reports"]] == ["rep_field-twice"]
    # The session's runs are an agent's, admitted as a model's proposal.
    runs = [app.state.transport().control().get(r) for r in value["runs"]]
    assert {r["request_origin"]["agent"] for r in runs} == {ARPA}
    # A second report on the same id needs the revision it read.
    error, text = tool(
        srv, "write_report", session=session, report="rep_field-twice", title="t", text="x"
    )
    assert error and "Refused (409)" in text and "changed since it was read" in text
    # A person's draft is theirs until it is final: the agent's tool reads as the agent, so it
    # sees its own reports and the final ones, never another author's draft.
    drafted = http.put(f"/api/owner/sessions/{session}/reports/rep_persons-draft",
                       json=dict(title="Mine", text="Not ready.", expected_revision=0))  # fmt: skip
    assert drafted.status_code == 200 and drafted.json()["state"] == "draft", drafted.text
    owner_sees = http.get(f"/api/owner/sessions/{session}/reports").json()["reports"]
    assert {r["id"] for r in owner_sees} == {"rep_field-twice", "rep_persons-draft"}
    error, reports = tool(srv, "report", session=session)
    assert not error and [r["id"] for r in reports["reports"]] == ["rep_field-twice"]


def test_through_khipu_mcp_every_switch_refuses_by_its_name(desk):
    _app, http, _seen = desk
    srv = arpa(http)

    def owner_sets(**changes):
        current = http.get("/api/owner/agents/access").json()
        done = http.put("/api/owner/agents/access", json=dict(changes=changes,
                        expected_revision=current["revision"]))  # fmt: skip
        assert done.status_code == 200, done.text

    def prepare(**changes):
        return tool(srv, "prepare_session", order=session_order(**changes))

    # An agent cannot turn a switch on: the route refuses a request that names it.
    asked = http.put("/api/owner/agents/access", headers={"X-Khipu-Agent": "arpa"},
                     json=dict(changes={"sources": {"inputs": True}}, expected_revision=0))  # fmt: skip
    assert asked.status_code == 403
    cases = [
        (dict(sources=dict(inputs=[dict(input="0")])), "sources.inputs", {}),
        (dict(recursion=external_decider()), "deciders.external", {}),
        (dict(), "sources.pools", dict(sources={"pools": False})),
        (
            dict(recursion=dict(enabled=True, decider="akouo")),
            "deciders.local",
            dict(sources={"pools": True}, deciders={"local": False}),
        ),
        (
            dict(timing=dict(form="bounded", hours=5)),
            "sessions.own_word_hours",
            dict(deciders={"local": True}),
        ),
        (dict(), "sessions.own_word_hours", dict(sessions={"own_word_hours": 0})),
    ]
    for changes, name, before in cases:
        if before:
            owner_sets(**before)
        error, text = prepare(**changes)
        assert error and text.startswith("Refused (403)") and f"switch {name}" in text, (name, text)
    # The owner's approval of this one order lifts the own-word bound, and only that.
    error, approved = tool(
        srv, "prepare_session", order=session_order(), envelope="approved_by_owner"
    )
    assert not error and approved["preview"]["digest"]
    owner_sets(sessions={"own_word_hours": 3}, sources={"radio": False})
    stations = test_sessions.stations_two()
    error, text = prepare(sources=dict(radio=dict(stations=stations[:1])))
    assert error and "switch sources.radio" in text
    owner_sets(reports=False)
    error, text = tool(srv, "write_report", session="ses_" + "0" * 24, report="rep_none",
                       title="t", text="x")  # fmt: skip
    assert error and text.startswith("Refused (403)") and "switch reports" in text


def test_a_session_for_another_workspace_says_which_and_starts_nothing(desk):
    _app, http, seen = desk
    srv = arpa(http)
    error, text = tool(srv, "prepare_session", order=session_order(workspace="field-notes"))
    assert error and "field-notes" in text and "ws" in text and "switching is theirs" in text
    error, text = tool(srv, "start_session", order=session_order(workspace="field-notes"),
                       digest="sha256:" + "0" * 64, request_id="agent-arpa_elsewhere1")  # fmt: skip
    assert error and "field-notes" in text
    assert http.get("/api/owner/line").json()["waiting"] == [] and seen == []


def test_a_switch_turned_off_while_the_order_waits_refuses_it_at_the_line(desk):
    app, http, seen = desk
    srv = arpa(http)
    error, prepared = tool(srv, "prepare_session", order=session_order())
    error, started = tool(srv, "start_session", order=session_order(),
                          digest=prepared["preview"]["digest"], request_id="agent-arpa_waiting01")  # fmt: skip
    assert not error and started["outcome"] == "queued"
    current = http.get("/api/owner/agents/access").json()
    http.put("/api/owner/agents/access", json=dict(changes={"sources": {"pools": False}},
             expected_revision=current["revision"]))  # fmt: skip
    transport = app.state.transport()
    transport.tick()
    item = transport.queue.get(started["item"])
    assert item["status"] == "refused" and "(switch sources.pools)" in item["error"]
    assert seen == []
    with pytest.raises(sessions.SessionError, match="No session has that id"):
        app.state.sessions().get(started["session"])
    error, reconciled = tool(srv, "reconcile", request_id="agent-arpa_waiting01")
    assert not error and reconciled["outcome"] == "not_started", reconciled


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "{}",
        "null",
        '{"contract":"other"}',
        '{"contract":"khipu/agent-access/v2","revision":2,"sources":{"radio":"true"}}',
    ],
)
def test_invalid_stored_permissions_never_restore_defaults(tmp_path, text):
    store = AgentAccess(tmp_path)
    store.path.write_text(text)
    value = store.read()
    assert not any(value["sources"].values()) and not any(value["deciders"].values())
    assert not value["reports"] and not value["sessions"]["own_word_hours"]
    assert value.get("unreadable")
