"""The line: one thing heard at a time, and what yields to what, at a boundary."""

import json
import threading
import time
from types import SimpleNamespace

import pytest
from conftest import options

from khipu import sessions
from khipu.transport import Transport, session_id_of


@pytest.fixture
def line(service, tmp_path, monkeypatch):
    from khipu.programs import ProgramService

    control, _calls, seen, _record = service
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    preset = options()
    preset.source.seconds = 10.0
    with control.db() as db:
        db.execute(
            "INSERT INTO presets VALUES (?, ?)",
            (
                "plain",
                json.dumps(dict(id="plain", name="Plain", options=preset.model_dump(mode="json"))),
            ),
        )
    previous = control.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/sources/capture":
            return {"sources": []}
        return previous(owner, path, payload, **kwargs)

    control.call = call
    gate = SimpleNamespace(event=threading.Event(), entered=threading.Semaphore(0), hold=False)
    original = control.listen

    def listen(source, *, operation_id):
        # A session's windows can be held at the gate, one at a time, to step the line.
        if gate.hold and source.ref.startswith("input-"):
            pass
        if gate.hold and getattr(source, "label", "") == "Session sound":
            gate.entered.release()
            gate.event.wait(10)
            gate.event.clear()
        return original(source, operation_id=operation_id)

    control.listen = listen
    service_ = sessions.SessionService(
        control, free=lambda _p: 500 * 1024**3, pressure=lambda: "normal"
    )
    participant = sessions._Participant(lambda: service_)
    programs = ProgramService(control)
    discovery = SimpleNamespace(thread=None, active=None)
    situated = SimpleNamespace(live={})
    transport = Transport(
        tmp_path / "transport", {}, lambda: control, lambda: programs, lambda: discovery,
        situated, participants=[participant],
    )  # fmt: skip
    transport.mode = "running"
    monkeypatch.setattr("khipu.owner_binding.workspace_ready", lambda: True)
    return SimpleNamespace(control=control, seen=seen, sessions=service_, transport=transport,
                           gate=gate, programs=programs)  # fmt: skip


def library_order(label="Session sound", **changes):
    """A session over Library sound is not possible: sessions hear stations, pools and inputs.
    Tests use the computer's input, which the stub Control hears as a ring."""
    value = dict(
        title="Session", sources=dict(inputs=[dict(input="0")]),
        timing=dict(form="open"), listening=dict(preset="plain"),
    )  # fmt: skip
    value.update(changes)
    return value


def item(line, label, **extra):
    opts = options()
    opts.source.label = label
    queued, _created, _expired = line.transport.queue.enqueue(
        request_id=None, kind="run", body=dict(options=opts.model_dump(mode="json")),
        preset="plain", origin=dict(ingress="loopback"), summary=dict(label=label),
    )  # fmt: skip
    return queued


def wait_for(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def labels(line):
    return [s.label for s in line.seen]


def start_session(line, **changes):
    raw = library_order(**changes)
    preview = line.sessions.prepare(raw)[0]
    return line.sessions.start(raw, preview["digest"])


def settle(line):
    """Wait until nothing runs: no session thread, no run."""
    return wait_for(
        lambda: (
            not line.sessions.running()
            and not any(t.is_alive() for t in line.control.threads.values())
        )
    )


@pytest.fixture(autouse=True)
def session_label(monkeypatch):
    """Session windows from the stub input are labelled so the gate can recognise them."""
    original = sessions.SessionService._next

    def labelled(self, value, files):
        chosen = original(self, value, files)
        if chosen:
            slot, selection = chosen
            selection = dict(selection, label="Session sound")
            return slot, selection
        return chosen

    monkeypatch.setattr(sessions.SessionService, "_next", labelled)


def test_the_background_gives_way_at_its_boundary_and_returns_when_nothing_waits(line):
    line.gate.hold = True
    started = start_session(line, background=True)
    assert line.gate.entered.acquire(timeout=10)  # the first window is being heard
    waiting = item(line, "From the phone")
    line.transport.tick()  # something entered: the background is asked to give way
    assert line.sessions.running()["yielding"] is True
    # Nothing is cut: the window in progress finishes, then the session yields.
    line.gate.hold = False
    line.gate.event.set()
    assert wait_for(lambda: line.sessions.get(started["id"])["state"] == "yielded")
    assert line.control.reserved_by is None
    line.transport.tick()  # the item is heard
    assert settle(line)
    assert line.transport.queue.get(waiting["id"])["status"] == "dispatched"
    line.gate.hold = True
    line.transport.tick()  # nothing waits: the background returns, with its memory
    assert line.gate.entered.acquire(timeout=10)
    value = line.sessions.get(started["id"])
    assert value["state"] == "listening" and value.get("yielded_seconds", 0) >= 0
    assert [m["reason"] for m in value["marks"]][-2:] == ["yielded", "returned"]
    line.sessions.stop(started["id"])
    line.gate.hold = False
    line.gate.event.set()
    assert settle(line)
    assert labels(line)[:3] == ["Session sound", "From the phone", "Session sound"]
    assert line.sessions.get(started["id"])["end"] == "stopped"


def test_a_directed_session_keeps_the_line_and_what_arrives_waits_behind_it(line):
    started = start_session(line, timing=dict(form="bounded", sounds=3))
    behind = item(line, "Waits behind")
    line.transport.tick()
    assert line.sessions.running() is None or line.sessions.running()["yielding"] is False
    assert settle(line)
    assert line.sessions.get(started["id"])["end"] == "sounds_heard"
    assert line.transport.queue.get(behind["id"])["status"] == "queued"
    line.transport.tick()
    assert settle(line)
    assert labels(line) == ["Session sound"] * 3 + ["Waits behind"]


def test_next_interrupts_a_directed_session_which_returns_before_the_other_waiting_items(line):
    line.gate.hold = True
    started = start_session(line, timing=dict(form="bounded", sounds=3))
    assert line.gate.entered.acquire(timeout=10)
    later = item(line, "Waits its turn")
    first = item(line, "Next")
    line.transport.queue.mark_next(first["id"])
    line.transport.tick()  # "next": the directed session gives way at its boundary
    line.gate.hold = False
    line.gate.event.set()
    assert wait_for(lambda: line.sessions.get(started["id"])["state"] == "yielded")
    line.transport.tick()  # the next item
    assert settle(line)
    line.transport.tick()  # the directed session returns before the other waiting item
    assert wait_for(lambda: line.sessions.get(started["id"])["state"] == "ended")
    assert settle(line)
    line.transport.tick()  # then the item that waited its turn
    assert settle(line)
    assert labels(line) == [
        "Session sound",
        "Next",
        "Session sound",
        "Session sound",
        "Waits its turn",
    ]
    assert line.transport.queue.get(later["id"])["status"] == "dispatched"


@pytest.mark.parametrize("owner_fails", [False, True])
def test_cancel_during_session_preparation_never_starts_or_requeues(line, monkeypatch, owner_fails):
    raw = library_order(timing=dict(form="bounded", sounds=1))
    original = line.sessions.prepare
    preview = original(raw)[0]
    queued, *_ = line.transport.queue.enqueue(
        request_id=None,
        kind="session",
        body=dict(order=preview["order"], digest=preview["digest"]),
        preset=None,
        origin=dict(ingress="tailnet", device_label="pocket"),
        summary=dict(label="Session"),
    )

    def cancel(*args, **kwargs):
        line.transport.queue.cancel(queued["id"])
        if owner_fails:
            raise sessions.SessionError(503, "Temporarily offline")
        return original(*args, **kwargs)

    monkeypatch.setattr(line.sessions, "prepare", cancel)
    monkeypatch.setattr(
        line.sessions, "start", lambda *a, **kw: pytest.fail("started cancelled session")
    )
    line.transport.dispatch_queued()
    assert line.transport.queue.get(queued["id"])["status"] == "cancelled"
    assert line.sessions.running() is None


def test_a_session_item_of_the_line_starts_once_under_the_items_own_id(line):
    raw = library_order(timing=dict(form="bounded", sounds=1))
    preview = line.sessions.prepare(raw)[0]
    queued, _c, _e = line.transport.queue.enqueue(
        request_id=None, kind="session", body=dict(order=preview["order"], digest=preview["digest"]),
        preset=None, origin=dict(ingress="tailnet", device_label="pocket"), summary=dict(label="Session"),
    )  # fmt: skip
    line.transport.tick()
    assert settle(line)
    settled = line.transport.queue.get(queued["id"])
    assert settled["status"] == "dispatched" and settled["execution_id"] == session_id_of(queued)
    value = line.sessions.get(session_id_of(queued))
    assert value["end"] == "sounds_heard" and value["origin"]["queue_item"] == queued["id"]
    assert value["origin"]["device_label"] == "pocket"
    # The same id cannot start twice.
    with pytest.raises(sessions.SessionError, match="already started"):
        line.sessions.start(raw, preview["digest"], session_id=session_id_of(queued))
    # A changed order is refused at dispatch, with the reason, and starts nothing.
    stale = dict(preview["order"], title="Changed after it was prepared")
    other, _c, _e = line.transport.queue.enqueue(
        request_id=None, kind="session", body=dict(order=stale, digest=preview["digest"]),
        preset=None, origin=dict(ingress="loopback"), summary=dict(label="Stale"),
    )  # fmt: skip
    line.transport.tick()
    refused = line.transport.queue.get(other["id"])
    assert refused["status"] == "refused" and "prepares differently" in refused["error"]


def test_skip_ends_the_window_now_and_the_session_goes_on_to_the_next_sound(line, monkeypatch):
    line.gate.hold = True
    started = start_session(line, timing=dict(form="bounded", sounds=2))
    assert line.gate.entered.acquire(timeout=10)
    target = line.sessions.running()
    assert line.sessions.skip(expected_session=started["id"], expected_run="old") is None
    assert line.sessions.skip(expected_session="old", expected_run=target["run"]) is None
    skipped = line.sessions.skip(expected_session=started["id"], expected_run=target["run"])
    assert skipped["session"] == started["id"]
    line.gate.hold = False
    line.gate.event.set()
    assert settle(line)
    value = line.sessions.get(started["id"])
    statuses = [m["status"] for m in line.sessions.brief(started["id"])["moves"]]
    assert statuses[0] == "skipped" and value["skipped"] == 1
    assert value["end"] == "sounds_heard" and value["windows"] == 2


def test_the_agenda_due_during_a_session_asks_it_to_give_way(line, monkeypatch):
    line.gate.hold = True
    start_session(line, background=True)
    assert line.gate.entered.acquire(timeout=10)
    asked = []
    monkeypatch.setattr(line.transport.store, "pending", lambda: 1)
    monkeypatch.setattr(
        line.transport.store,
        "claim_due",
        lambda busy, claim=True: asked.append((busy, claim)) or [],
    )
    line.transport.tick()
    assert asked == [(False, False)]  # recorded as due, not claimed while the session listens
    assert line.sessions.running()["yielding"] is True
    line.gate.hold = False
    line.gate.event.set()
    assert settle(line)


def test_the_routes_of_the_line(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from khipu.server import create_app

    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "ws" / "station"))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "ws" / "akousmata"))
    app = create_app(owner_urls={"oida": "http://127.0.0.1:19991"})
    http = TestClient(app, client=("127.0.0.1", 50000))
    value = http.get("/api/owner/line").json()
    assert value["contract"] == "khipu/listening-line/v1" and value["current"] is None
    assert value["waiting"] == [] and value["background"] is None
    agent = {"X-Khipu-Agent": "listener"}
    assert http.post("/api/owner/line/skip", headers=agent).status_code == 403
    assert http.post("/api/owner/line/skip").status_code == 409
    assert http.post("/api/owner/line", json=dict(kind="dance")).status_code == 422
    refused = http.post("/api/owner/line", json=dict(kind="session", order=dict(title="x")))
    assert refused.status_code == 422 and refused.json()["detail"].startswith("order.")
    assert http.post("/api/owner/line/lq_" + "0" * 24 + "/next", headers=agent).status_code in {
        403,
        404,
    }


def test_an_order_for_a_workspace_that_is_not_open_waits_in_that_workspaces_line(
    tmp_path, monkeypatch
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu.line import build_router
    from khipu.listening_queue import ListeningQueue
    from khipu.workspace import WorkspaceRegistry

    monkeypatch.setenv("KHIPU_WORKSPACES", str(tmp_path / "operator"))
    registry = WorkspaceRegistry()
    home = registry.create(slug="home", name="Home", kind="project")
    field = registry.create(slug="field", name="Field", kind="project")
    here = ListeningQueue(tmp_path / "here")
    clock = SimpleNamespace(clock=lambda: 1_800_000_000.0)
    transport = SimpleNamespace(
        queue=here, mode="running", store=SimpleNamespace(entries=lambda: [], clock=clock.clock)
    )
    quiet = SimpleNamespace(running=lambda: None, yielded=lambda: [])
    control = SimpleNamespace(threads={}, reserved_by=None)
    programs = SimpleNamespace(live={})
    queue_router = SimpleNamespace(queue=lambda: here)
    app = FastAPI()
    app.include_router(build_router(queue_router, lambda: quiet, lambda: transport, lambda: control,
                                    lambda: programs, workspace=SimpleNamespace(id=home["id"], slug="home")))  # fmt: skip
    http = TestClient(app)
    order = dict(
        title="Field night", workspace="field", sources=dict(inputs=[dict(input="0")]),
        timing=dict(form="open"), listening=dict(preset="plain"),
    )  # fmt: skip
    placed = http.post("/api/owner/line", json=dict(kind="session", order=order))
    assert placed.status_code == 201, placed.text
    value = placed.json()
    assert value["state"] == "waiting_workspace" and value["workspace"] == "field"
    assert here.items()[0] == []  # never in the open workspace's line
    theirs = ListeningQueue(registry.workspaces / "field" / "station" / "control")
    assert [i["kind"] for i in theirs.items()[0]] == ["session"]
    listing = http.get("/api/owner/line").json()
    assert listing["elsewhere"] == [dict(workspace="field", waiting=1)]
    unknown = http.post(
        "/api/owner/line", json=dict(kind="session", order=dict(order, workspace="nowhere"))
    )
    assert unknown.status_code == 404
    assert field["id"] != home["id"]
    agents = http.post(
        "/api/owner/line",
        headers={"X-Khipu-Agent": "arpa"},
        json=dict(kind="session", order=dict(order, title="Arpa's field night"),
                  approved_by_owner=True),
    )  # fmt: skip
    assert agents.status_code == 201, agents.text
    held = [i for i in theirs.items()[0] if i["summary"]["label"] == "Arpa's field night"][0]
    # Held there as it would be here: the owner's approval and the order's class travel with it.
    assert held["body"]["approved_by_owner"] is True
    assert held["initiator_class"] == "model_proposed_admitted"
    assert held["origin"]["agent"] == "agent:arpa"
    assert "archived-free" not in unknown.json()["detail"]


def test_elsewhere_isolates_corrupt_sibling_and_caches_unchanged_queues(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from khipu import sqlite_util
    from khipu.line import build_router
    from khipu.listening_queue import ListeningQueue
    from khipu.workspace import WorkspaceRegistry

    monkeypatch.setenv("KHIPU_WORKSPACES", str(tmp_path / "operator"))
    registry = WorkspaceRegistry()
    home = registry.create(slug="home", name="Home", kind="project")
    registry.create(slug="broken", name="Broken", kind="project")
    registry.create(slug="healthy", name="Healthy", kind="project")
    bad_db = registry.workspaces / "broken" / "station" / "control" / "listening-queue.sqlite3"
    bad_db.parent.mkdir(parents=True, exist_ok=True)
    bad_db.write_bytes(b"not a valid sqlite database")
    healthy_q = ListeningQueue(registry.workspaces / "healthy" / "station" / "control")
    healthy_q.enqueue(
        request_id=None,
        kind="session",
        body=dict(order=dict(title="Wait")),
        preset=None,
        origin=dict(ingress="loopback"),
        summary=dict(label="Wait"),
    )

    opens = []
    real_readonly = sqlite_util.readonly

    def counted_readonly(path, *args, **kwargs):
        opens.append(str(path))
        return real_readonly(path, *args, **kwargs)

    monkeypatch.setattr(sqlite_util, "readonly", counted_readonly)
    here = ListeningQueue(tmp_path / "here")
    clock = SimpleNamespace(clock=lambda: 1_800_000_000.0)
    transport = SimpleNamespace(
        queue=here, mode="running", store=SimpleNamespace(entries=lambda: [], clock=clock.clock)
    )
    quiet = SimpleNamespace(running=lambda: None, yielded=lambda: [])
    control = SimpleNamespace(threads={}, reserved_by=None)
    programs = SimpleNamespace(live={})
    queue_router = SimpleNamespace(queue=lambda: here)
    app = FastAPI()
    app.include_router(
        build_router(
            queue_router,
            lambda: quiet,
            lambda: transport,
            lambda: control,
            lambda: programs,
            workspace=SimpleNamespace(id=home["id"], slug="home"),
        )
    )
    http = TestClient(app)

    first = http.get("/api/owner/line").json()
    assert first["elsewhere"] == [dict(workspace="healthy", waiting=1)]
    healthy_opens_after_first = sum(1 for p in opens if "healthy" in p)
    assert healthy_opens_after_first == 1

    # Unchanged healthy DB is served from stat-keyed cache without reopening SQLite.
    second = http.get("/api/owner/line").json()
    assert second["elsewhere"] == [dict(workspace="healthy", waiting=1)]
    assert sum(1 for p in opens if "healthy" in p) == 1

    # Updating healthy sibling queue immediately invalidates the stat fingerprint.
    healthy_q.enqueue(
        request_id=None,
        kind="session",
        body=dict(order=dict(title="Wait 2")),
        preset=None,
        origin=dict(ingress="loopback"),
        summary=dict(label="Wait 2"),
    )
    third = http.get("/api/owner/line").json()
    assert third["elsewhere"] == [dict(workspace="healthy", waiting=2)]
    assert sum(1 for p in opens if "healthy" in p) == 2
