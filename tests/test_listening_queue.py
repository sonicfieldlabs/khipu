"""The listening queue: held preparations, dispatched from the transport's tick, once at most."""

import io
import json
import threading
import time
import wave
from types import SimpleNamespace

import pytest
from conftest import options
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu import arrivals, listening_queue, preparation
from khipu.control import RunService, Start
from khipu.listening_queue import ListeningQueue, Order, QueueError, prepare_order
from khipu.operation_policy import operation_for
from khipu.server import create_app
from khipu.transport import Transport

ORIGINS = {
    "oida": "http://127.0.0.1:19991",
    "germ": "http://127.0.0.1:19992",
    "akousmata": "http://127.0.0.1:19993",
}
TAILNET = "https://fixture.example.ts.net"


def tone(seconds=1.0, fill=b"\x01\x00", rate=8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(fill * int(rate * seconds))
    return buffer.getvalue()


def controls():
    return dict(
        models=[dict(id="instruct", available=True)],
        route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=[])],
        controls=dict(modes=[]),
    )


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("KHIPU_ARRIVALS_ROOT", str(tmp_path / "operator" / "arrivals"))
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "ws" / "station"))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "ws" / "akousmata"))
    monkeypatch.setenv("KHIPU_WORKSPACE_ID", "ws_fixture")
    return tmp_path / "ws" / "station" / "control"


@pytest.fixture
def world(paths, monkeypatch):
    """A real Control with a listening that can be held open, a program double, and a transport
    whose tick is called by hand."""
    gate = threading.Event()
    gate.set()
    heard = []

    def listen(source, *, operation_id):
        heard.append(source.ref)
        assert gate.wait(10)
        return {"result": {"listening_event": {"akousma_id": f"akm_{len(heard)}"}}}

    control = RunService(paths, {}, listen)
    control.situated = SimpleNamespace(policy=lambda: dict(enabled=False, rules={}))
    owner = SimpleNamespace(fail=None)

    def call(owner_name, path, payload=None, **kwargs):
        if owner.fail is not None:
            raise owner.fail
        if path == "/listening/options":
            return controls()
        if path.startswith("/api/records/"):
            return {"record": {"akousma_id": path.rsplit("/", 1)[1], "auditum": {"listenings": []}}}
        if path.startswith("/workspace/library"):
            return {"items": [], "count": 0}
        if path.endswith("/resolve"):
            return {
                "sound_id": "source",
                "path": "/audio.wav",
                "sha256": "d" * 64,
                "duration": 10.0,
            }
        raise AssertionError(path)

    monkeypatch.setattr(control, "call", call)
    started = []

    def start_program(request, *, request_origin=None):
        started.append((request.request_id, request_origin))
        programs.stored[request.request_id] = dict(
            id=request.request_id, request_origin=request_origin
        )
        return programs.stored[request.request_id]

    def get_program(identifier):
        if identifier not in programs.stored:
            raise HTTPException(404, "Program not found")
        return programs.stored[identifier]

    programs = SimpleNamespace(live={}, stored={}, start=start_program, get=get_program)
    discovery = SimpleNamespace(thread=None, active=None)
    clock = SimpleNamespace(now=1_800_000_000.0)
    transport = Transport(
        paths, {}, lambda: control, lambda: programs, lambda: discovery,
        SimpleNamespace(live={}), clock=lambda: clock.now,
    )  # fmt: skip
    return SimpleNamespace(
        control=control, programs=programs, transport=transport, queue=transport.queue,
        gate=gate, heard=heard, owner=owner, clock=clock, started=started,
    )  # fmt: skip


def body(**source):
    chosen = options(memory="record")
    chosen = chosen.model_copy(update={"source": chosen.source.model_copy(update=source)})
    return {"options": chosen.model_dump(mode="json")}


def order(world, request_id, **source):
    arrival_id = source.pop("arrival_id", None)
    item, created, _ = world.queue.enqueue(
        request_id=request_id, kind="run", body=body(**source), preset="p",
        origin=dict(ingress="loopback", **({"arrival_id": arrival_id} if arrival_id else {})),
        arrival_id=arrival_id,
    )  # fmt: skip
    if arrival_id and created:
        arrivals.store().queue(arrival_id, item["id"])
    return item


def settle(world, request_id):
    """Wait for a run to end. Control forgets a worker once it is done."""
    worker = world.control.threads.get(request_id)
    if worker is not None:
        worker.join(10)
        assert not worker.is_alive()
    assert world.control.get(request_id)["status"] not in {"running", "stopping"}


def arrival(fill=b"\x01\x00", key="delivery-key-0001", seconds=1.0):
    reception = arrivals.store().begin(key, arrivals.Declared(name=f"take {key[-1]}.wav"))
    reception.write(tone(seconds, fill))
    return reception.commit()[0]


def heard_at_least(world, count, timeout=10.0):
    """Wait for the run's worker thread to reach its listening; a tick only starts it."""
    deadline = time.monotonic() + timeout
    while len(world.heard) < count and time.monotonic() < deadline:
        time.sleep(0.01)
    return len(world.heard)


def statuses(world):
    waiting, done, _ = world.queue.items()
    return {item["request_id"]: item["status"] for item in waiting + done}


def test_three_arrivals_wait_for_a_run_and_are_heard_in_order_with_a_pause_between(world):
    """With a run active, three arrivals are queued; they are heard in order once Khipu is
    free, and a pause in the middle holds the rest without losing any."""
    taken = [arrival(bytes([n, 0]), f"delivery-key-000{n}") for n in (1, 2, 3)]
    world.gate.clear()
    world.control.start(Start(request_id="desk_run_1", options=options(memory="record")))
    for index, receipt in enumerate(taken):
        order(world, f"queued_take_{index}", kind="file", ref="arrival:" + receipt["id"],
              label=receipt["name"], arrival_id=receipt["id"])  # fmt: skip
        assert arrivals.store().get(receipt["id"])["state"] == "queued"
    for _ in range(3):
        world.transport.tick()
    assert heard_at_least(world, 1) == 1
    assert set(statuses(world).values()) == {"queued"}
    world.gate.set()
    settle(world, "desk_run_1")
    world.transport.tick()
    assert statuses(world)["queued_take_0"] == "dispatched"
    settle(world, "queued_take_0")
    world.transport.command("pause")
    for _ in range(3):
        world.transport.tick()
    assert [statuses(world)[f"queued_take_{n}"] for n in (1, 2)] == ["queued", "queued"]
    assert arrivals.store().get(taken[1]["id"])["state"] == "queued"
    world.transport.command("resume")
    for index in (1, 2):
        world.transport.tick()
        settle(world, f"queued_take_{index}")
    assert world.heard[1:] == ["arrival:" + receipt["id"] for receipt in taken]
    assert set(statuses(world).values()) == {"dispatched"}
    run = world.control.get("queued_take_2")
    assert run["status"] == "complete" and run["initiator_class"] == "operator_manual"
    origin = run["request_origin"]
    assert origin["ingress"] == "loopback" and origin["arrival_id"] == taken[2]["id"]
    assert (
        origin["queue_item"].startswith("lq_") and origin["queued_at"] and origin["dispatched_at"]
    )
    # Once dispatched, the arrival is no longer held as queued.
    assert "queued" not in arrivals.store().get(taken[2]["id"])
    for _ in range(3):
        world.transport.tick()
    assert len(world.heard) == 4 and world.transport.requests == 0


def test_an_item_is_dispatched_once_even_when_its_dispatch_is_offered_twice(world):
    item = order(world, "queued_once_1")
    world.transport.tick()
    settle(world, "queued_once_1")
    assert len(world.heard) == 1
    # The same item put back as queued (a lost acknowledgement) starts nothing new: Control
    # admits the request id a single time and answers with the run it already made.
    world.queue.settle(item["id"], "queued")
    world.transport.tick()
    assert len(world.heard) == 1 and statuses(world)["queued_once_1"] == "dispatched"
    assert [run["id"] for run in world.control.state()["runs"]] == ["queued_once_1"]


def test_a_stopped_transport_keeps_the_queue_and_a_restart_keeps_it_too(world, paths):
    order(world, "queued_keep_1")
    world.transport.command("stop")
    for _ in range(3):
        world.transport.tick()
    assert statuses(world) == {"queued_keep_1": "queued"} and world.heard == []
    restarted = ListeningQueue(paths, clock=lambda: world.clock.now)
    assert restarted.recover() == []
    assert [item["request_id"] for item in restarted.items()[0]] == ["queued_keep_1"]
    world.transport.command("resume")
    world.transport.tick()
    settle(world, "queued_keep_1")
    assert statuses(world) == {"queued_keep_1": "dispatched"}


def test_a_restart_during_a_dispatch_holds_the_item_for_review_and_stops_admission(world):
    item = order(world, "queued_cut_1")
    world.queue.settle(item["id"], "dispatching")
    # The process ended here. A new one owns the same folder.
    world.transport.start()
    try:
        after = world.queue.get(item["id"])
        assert after["status"] == "needs_review" and "restarted" in after["error"]
        state = world.transport.state()
        assert state["admission"] == "stopped" and state["mode"] == "needs_review"
        assert [a["id"] for a in state["actions"]] == ["queue-" + item["id"]]
        with pytest.raises(HTTPException) as held:
            world.transport.command("resume")
        assert held.value.status_code == 409
        for _ in range(3):
            world.transport.tick()
        assert world.heard == [] and world.queue.get(item["id"])["status"] == "needs_review"
    finally:
        world.transport.closed.set()
        world.transport.thread.join(5)


def test_an_item_expires_unheard_and_releases_its_arrival(world):
    receipt = arrival()
    order(world, "queued_late_1", kind="file", ref="arrival:" + receipt["id"],
          label="x", arrival_id=receipt["id"])  # fmt: skip
    world.transport.command("pause")
    world.clock.now += listening_queue.EXPIRES_SECONDS + 1
    world.transport.command("resume")
    world.transport.tick()
    assert statuses(world) == {"queued_late_1": "expired"} and world.heard == []
    assert arrivals.store().get(receipt["id"])["state"] == "received"


def test_what_the_owner_refuses_is_refused_and_an_owner_that_is_away_is_waited_for(world):
    order(world, "queued_away_1")
    world.owner.fail = HTTPException(503, "Source service unavailable")
    world.transport.tick()
    waiting = world.queue.items()[0][0]
    assert waiting["status"] == "queued" and "unavailable" in waiting["deferred"]
    world.owner.fail = None
    world.transport.tick()  # still inside the wait: the owner is not asked every second
    assert statuses(world)["queued_away_1"] == "queued"
    world.clock.now += 16
    world.transport.tick()
    settle(world, "queued_away_1")
    assert statuses(world)["queued_away_1"] == "dispatched"
    order(world, "queued_refused_1", route_preset="no-such-route")
    world.transport.tick()
    refused = next(i for i in world.queue.items()[1] if i["request_id"] == "queued_refused_1")
    assert refused["status"] == "refused" and "listening model and route" in refused["error"]
    assert world.transport.state()["admission"] == "running" and len(world.heard) == 1


def test_an_arrival_gone_after_it_was_queued_refuses_its_item_and_the_queue_goes_on(world):
    receipt = arrival()
    order(world, "queued_gone_1", kind="file", ref="arrival:" + receipt["id"],
          label="x", arrival_id=receipt["id"])  # fmt: skip
    order(world, "queued_next_1")
    store = arrivals.store()
    with pytest.raises(arrivals.ArrivalError):
        store.dismiss(receipt["id"])  # a queued arrival is not dismissed from under its item
    store.unqueue(receipt["id"], world.queue.items()[0][0]["id"])
    store.dismiss(receipt["id"])
    world.transport.tick()
    assert statuses(world)["queued_gone_1"] == "refused"
    world.transport.tick()
    settle(world, "queued_next_1")
    assert statuses(world)["queued_next_1"] == "dispatched"
    assert world.heard == ["a" * 64]


def test_a_changed_payload_is_refused_and_never_dispatched(world):
    item = order(world, "queued_edit_1")
    changed = dict(item["body"], options=dict(item["body"]["options"], reasoning=True))
    world.queue.settle(item["id"], "queued", body=changed)
    world.transport.tick()
    refused = world.queue.get(item["id"])
    assert refused["status"] == "refused" and "changed after it was queued" in refused["error"]
    assert world.heard == []


def test_an_unknown_outcome_holds_for_review_and_a_known_one_does_not(world):
    first = order(world, "queued_known_1")
    start, get = world.control.start, world.control.get

    def occupied(*args, **kwargs):
        raise HTTPException(409, "The available Control lanes are occupied")

    world.control.start = occupied
    for expected in (1, 2, 3):
        world.transport.tick()
        assert world.queue.get(first["id"])["deferrals"] == expected
        assert world.queue.get(first["id"])["status"] == "queued"
    world.transport.tick()
    assert world.queue.get(first["id"])["status"] == "refused"
    assert world.transport.state()["admission"] == "running"

    second = order(world, "queued_unknown_1")

    def broken(*args, **kwargs):
        raise RuntimeError("connection reset")

    def locked(identifier):
        raise HTTPException(423, "Execution storage is locked or unreadable")

    world.control.start, world.control.get = broken, locked
    world.transport.tick()
    world.control.get = get
    held = world.queue.get(second["id"])
    assert held["status"] == "needs_review" and held["error"] == "connection reset"
    assert world.transport.state()["admission"] == "stopped"
    (action,) = world.transport.state()["actions"]
    assert action["status"] == "needs_review" and action["id"] == "queue-" + second["id"]
    with pytest.raises(HTTPException):
        world.transport.command("resume")

    # The start raised after the run was made: the run exists and names this item, so it ran.
    world.transport.save_action({k: v for k, v in action.items() if k != "status"}, "reviewed")
    world.transport.command("resume")
    third = order(world, "queued_made_1")

    def made_then_failed(req, **kwargs):
        start(req, **kwargs)
        raise RuntimeError("the answer was lost")

    world.control.start = made_then_failed
    world.transport.tick()
    world.control.start = start
    settle(world, "queued_made_1")
    assert world.queue.get(third["id"])["status"] == "dispatched"
    assert world.transport.state()["admission"] == "running" and len(world.heard) == 1


def test_the_queue_holds_thirty_two_and_a_request_id_names_one_listening(world):
    first = order(world, "queued_same_1")
    again = order(world, "queued_same_1")
    assert again["id"] == first["id"] and len(world.queue.items()[0]) == 1
    with pytest.raises(QueueError) as other:
        order(world, "queued_same_1", label="another sound")
    assert other.value.status == 409
    for index in range(1, listening_queue.LIMIT):
        order(world, f"queued_fill_{index:02d}")
    with pytest.raises(QueueError) as full:
        order(world, "queued_overflow")
    assert full.value.status == 409 and "32" in full.value.detail
    with pytest.raises(QueueError):
        world.queue.enqueue(request_id="short", kind="run", body={}, preset=None, origin={})


def test_cancel_and_first_apply_to_queued_items_only(world):
    one, two, three = (order(world, f"queued_move_{n}", label=f"sound {n}") for n in (1, 2, 3))
    world.queue.first(three["id"])
    assert [i["request_id"] for i in world.queue.items()[0]] == [
        "queued_move_3", "queued_move_1", "queued_move_2",
    ]  # fmt: skip
    assert world.queue.cancel(one["id"])["status"] == "cancelled"
    world.transport.tick()
    settle(world, "queued_move_3")
    for refused in (lambda: world.queue.cancel(three["id"]), lambda: world.queue.first(one["id"])):
        with pytest.raises(QueueError) as late:
            refused()
        assert late.value.status == 409
    with pytest.raises(QueueError) as missing:
        world.queue.cancel("lq_" + "0" * 24)
    assert missing.value.status == 404
    world.transport.tick()
    settle(world, "queued_move_2")
    assert world.heard == ["a" * 64, "a" * 64] and statuses(world)["queued_move_1"] == "cancelled"


def test_the_agenda_goes_first_and_the_queue_waits_for_it(world):
    from datetime import UTC, datetime

    snapshot = world.transport.store.save_snapshot(
        "Scheduled listening",
        dict(target="quick", options=options(memory="record").model_dump(mode="json")),
    )
    world.transport.store.add_entry(
        dict(
            name="Scheduled", snapshot_id=snapshot["id"], snapshot_hash=snapshot["sha256"],
            revision=snapshot["revision"], target="quick", timezone="UTC", enabled=True,
            schedule=dict(kind="once", at=datetime.fromtimestamp(world.clock.now + 5, UTC).isoformat()),
        )
    )  # fmt: skip
    world.clock.now += 10
    order(world, "queued_after_agenda", label="queued sound")
    world.gate.clear()
    world.transport.tick()
    scheduled = [i for i in world.control.threads if i != "queued_after_agenda"]
    assert len(scheduled) == 1 and statuses(world)["queued_after_agenda"] == "queued"
    assert world.control.get(scheduled[0])["initiator_class"] == "schedule_program_dispatch"
    world.transport.tick()
    assert statuses(world)["queued_after_agenda"] == "queued"
    world.gate.set()
    settle(world, scheduled[0])
    world.transport.tick()
    settle(world, "queued_after_agenda")
    assert statuses(world)["queued_after_agenda"] == "dispatched" and len(world.heard) == 2


def test_a_program_item_starts_a_program_with_its_origin(world):
    plan = dict(kind="chain", name="Two windows", steps=[body()["options"], body()["options"]])
    item, _, _ = world.queue.enqueue(
        request_id="queued_chain_1", kind="program", body=dict(plan=plan), preset="p",
        origin=dict(ingress="tailnet", device_label="pocket"),
    )  # fmt: skip
    world.transport.tick()
    assert world.queue.get(item["id"])["status"] == "dispatched"
    ((request_id, origin),) = world.started
    assert request_id == "queued_chain_1" and origin["ingress"] == "tailnet"
    assert origin["device_label"] == "pocket" and origin["queue_item"] == item["id"]


def preset(identifier="quiet", **changes):
    return dict(id=identifier, name="Quiet room", options=body(**changes)["options"])


def take(duration, name="long take.wav"):
    return dict(id="arr_" + "1" * 24, name=name, measured=dict(duration_seconds=duration))


def test_an_order_launches_a_preset_as_it_is_with_the_arrival_as_its_source():
    kind, prepared, summary, problems = prepare_order(
        Order(preset="quiet", arrival_id="arr_" + "1" * 24), [preset(seconds=20.0)], [], take(45.0)
    )
    source = prepared["options"]["source"]
    assert kind == "run" and problems == []
    assert (source["kind"], source["ref"], source["label"]) == (
        "file", "arr_".join(["arrival:", "1" * 24]), "long take.wav",
    )  # fmt: skip
    assert source["seconds"] == 20.0 and source["start_seconds"] == 0
    assert source["route_preset"] == "basic" and source["model_id"] == "instruct"
    assert summary == dict(
        preset="quiet", preset_name="Quiet room", label="long take.wav", source_kind="file",
        window="first", start_seconds=0, seconds=20.0, passes=1, outside=[],
    )  # fmt: skip
    _, at, _, _ = prepare_order(
        Order(preset="quiet", arrival_id="arr_" + "1" * 24,
              window=dict(mode="at", start_seconds=30, seconds=10)),
        [preset()], [], take(45.0),
    )  # fmt: skip
    assert (at["options"]["source"]["start_seconds"], at["options"]["source"]["seconds"]) == (
        30,
        10,
    )
    # Without an arrival the preset keeps its own source.
    _, own, summary, _ = prepare_order(Order(preset="quiet"), [preset()], [], None)
    assert own["options"]["source"]["ref"] == "a" * 64 and summary["source_kind"] == "library"
    with pytest.raises(preparation.PreparationError, match="No existing preset"):
        prepare_order(Order(preset="absent"), [preset()], [], None)


def test_a_whole_sound_is_a_chain_of_windows_and_says_how_many():
    order_whole = Order(preset="quiet", arrival_id="arr_" + "1" * 24,
                        window=dict(mode="whole", seconds=60))  # fmt: skip
    kind, prepared, summary, _ = prepare_order(order_whole, [preset()], [], take(200.0))
    steps = prepared["plan"]["steps"]
    assert kind == "program" and prepared["plan"]["kind"] == "chain" and summary["passes"] == 4
    assert [s["source"]["start_seconds"] for s in steps] == [0, 60, 120, 180]
    assert {s["source"]["seconds"] for s in steps} == {60}
    assert {s["source"]["ref"] for s in steps} == {"arrival:arr_" + "1" * 24}
    assert prepared["plan"]["limits"]["stop_when_stagnant"] is False
    assert prepared["plan"]["name"] == "long take.wav · 4 windows"
    from khipu.programs import Plan

    Plan.model_validate(prepared["plan"])
    # A sound that fits in one window is a plain run.
    kind, _, summary, _ = prepare_order(order_whole, [preset()], [], take(59.5))
    assert kind == "run" and summary["passes"] == 1
    assert preparation.window_count(120.0, 60) == 2 and preparation.window_count(120.1, 60) == 3
    with pytest.raises(preparation.PreparationError, match="takes 25 windows of 60 seconds"):
        prepare_order(order_whole, [preset()], [], take(24 * 60 + 1.0))
    with pytest.raises(preparation.PreparationError, match="applies to an arrival"):
        prepare_order(Order(preset="quiet", window=dict(mode="whole")), [preset()], [], None)


def test_what_leaves_the_local_envelope_is_named_for_the_operator_too():
    outside = dict(preset("wide")["options"], reasoning=True, provider_id="google",
                   reasoning_context="memory_web", generation="listening")  # fmt: skip
    outside["source"] = dict(outside["source"], allow_external_audio=True)
    _, _, summary, problems = prepare_order(
        Order(preset="wide"), [dict(id="wide", name="Wide", options=outside)], [], None
    )
    assert (
        problems
        == summary["outside"]
        == [
            "reasoning provider 'google' is not local",
            "reasoning context 'memory_web' reads the web",
            "external audio is allowed",
            "generation is on",
        ]
    )
    # What bounds an agent alone is not asked of the operator: no profile, no time bound.
    plan = dict(kind="loop", steps=[preset()["options"]], cycles=2, limits=dict(time_seconds=7200))
    assert (
        preparation.envelope_problems(dict(kind="program", plan=plan), None, None, 0, bounds=False)
        == []
    )
    assert len(preparation.envelope_problems(dict(kind="program", plan=plan), None, None, 60)) == 3


# -- the owner routes -------------------------------------------------------------------------


@pytest.fixture
def desk(paths, monkeypatch):
    def owner(origin, path, **kwargs):
        if path == "/listening/options":
            return controls()
        if path.endswith("/resolve"):
            return {
                "sound_id": "source",
                "path": "/audio.wav",
                "sha256": "d" * 64,
                "duration": 10.0,
            }
        if path == "/reasoning/workspace/situated/config":
            return dict(enabled=False, rules={})
        raise HTTPException(503, "owner double has no answer for " + path)

    monkeypatch.setattr("khipu.source_inputs._owner_request", owner)
    app = create_app(owner_urls=ORIGINS, tailnet_origins=(TAILNET,))
    http = TestClient(app, client=("127.0.0.1", 50000))
    saved = http.post("/api/owner/control/presets", json=preset())
    assert saved.status_code == 200, saved.text
    return app, http


def test_an_order_is_held_while_the_transport_is_held_and_the_routes_say_what_waits(desk):
    app, http = desk
    delivered = http.post(
        "/api/owner/arrivals", content=tone(3.0), headers={"Idempotency-Key": "delivery-key-0001"}
    ).json()
    app.state.transport().command("stop")
    assert http.post("/api/owner/control/run", json={}).status_code == 409
    asked = dict(preset="quiet", arrival_id=delivered["id"], request_id="remote_order_0001",
                 device_label="pocket", window=dict(mode="first", seconds=2))  # fmt: skip
    looked = http.post("/api/owner/queue", json=dict(asked, dry_run=True))
    assert looked.status_code == 200 and looked.json()["status"] == "prepared_not_queued"
    assert looked.json()["passes"] == 1 and http.get("/api/owner/queue").json()["items"] == []
    placed = http.post("/api/owner/queue", json=asked)
    assert placed.status_code == 201, placed.text
    item = placed.json()
    assert item["status"] == "queued" and item["request_id"] == "remote_order_0001"
    assert item["origin"]["ingress"] == "loopback" and item["origin"]["device_label"] == "pocket"
    assert item["summary"]["label"] == delivered["name"] and "body" not in item
    assert http.post("/api/owner/queue", json=asked).status_code == 200
    assert http.post("/api/owner/queue", json=dict(asked, question="other")).status_code == 409
    listed = http.get("/api/owner/queue").json()
    assert listed["contract"] == "khipu/listening-queue/v1" and listed["transport"] == "stopped"
    assert [i["id"] for i in listed["items"]] == [item["id"]]
    assert http.get(f"/api/owner/arrivals/{delivered['id']}").json()["state"] == "queued"
    assert http.post(f"/api/owner/arrivals/{delivered['id']}/dismiss").status_code == 409
    # Deleting the preset afterwards changes nothing: the item holds the exact preparation.
    with app.state.transport().control().db() as db:
        db.execute("DELETE FROM presets")
    assert app.state.transport().queue.get(item["id"])["body"]["options"]["source"]["seconds"] == 2
    assert (
        http.post("/api/owner/queue", json=dict(asked, request_id="remote_order_0002")).status_code
        == 422
    )
    second = http.post(f"/api/owner/queue/{item['id']}/first")
    assert second.status_code == 200
    assert http.post(f"/api/owner/queue/{item['id']}/cancel").json()["status"] == "cancelled"
    assert http.post(f"/api/owner/queue/{item['id']}/cancel").status_code == 409
    assert http.post(f"/api/owner/queue/{item['id']}/again").status_code == 404
    assert http.get(f"/api/owner/arrivals/{delivered['id']}").json()["state"] == "received"
    assert [i["status"] for i in http.get("/api/owner/queue").json()["settled"]] == ["cancelled"]
    assert app.state.transport().requests == 0


def test_the_arrival_is_held_before_its_item_exists_and_let_go_when_no_item_is_made(
    desk, monkeypatch
):
    """The transport may dispatch an item the moment it exists. The arrival is held first, so
    a dispatch can never release it before the hold is written and leave it held by nothing."""
    app, http = desk
    delivered = http.post(
        "/api/owner/arrivals", content=tone(3.0), headers={"Idempotency-Key": "delivery-key-0002"}
    ).json()
    app.state.transport().command("stop")
    queue = app.state.transport().queue
    real, seen = queue.enqueue, []

    def enqueue(**kwargs):
        seen.append(arrivals.store().get(delivered["id"])["state"])
        if kwargs["request_id"] == "remote_order_full":
            raise QueueError(409, "The listening queue holds 32 items at most")
        return real(**kwargs)

    monkeypatch.setattr(queue, "enqueue", enqueue)
    asked = dict(preset="quiet", arrival_id=delivered["id"], request_id="remote_order_full")
    assert http.post("/api/owner/queue", json=asked).status_code == 409
    assert seen == ["queued"]
    assert http.get(f"/api/owner/arrivals/{delivered['id']}").json()["state"] == "received"
    placed = http.post("/api/owner/queue", json=dict(asked, request_id="remote_order_kept"))
    assert placed.status_code == 201 and seen[-1] == "queued"
    # The same order again makes no item; the first one still holds the arrival.
    again = http.post("/api/owner/queue", json=dict(asked, request_id="remote_order_kept"))
    assert again.status_code == 200 and again.json()["id"] == placed.json()["id"]
    # The hold says whose queue it is and ends when the item would expire.
    assert arrivals.store().get(delivered["id"])["queued"] == [
        dict(item=placed.json()["id"], workspace_id="ws_fixture", until=placed.json()["expires_at"])
    ]


def test_an_order_through_the_tailnet_says_so_and_bad_orders_are_refused(desk):
    _, http = desk
    headers = {"host": "fixture.example.ts.net", "origin": TAILNET}
    placed = http.post("/api/owner/queue", json=dict(preset="quiet"), headers=headers)
    assert placed.status_code == 201 and placed.json()["origin"]["ingress"] == "tailnet"
    assert placed.json()["request_id"] == placed.json()["id"]
    for bad in (
        dict(preset="absent"),
        dict(preset="quiet", options={"reasoning": True}),
        dict(preset="quiet", window=dict(mode="sideways")),
        dict(preset="quiet", arrival_id="arr_" + "0" * 24),
        dict(preset="quiet", request_id="x"),
        dict(preset="quiet", window=dict(mode="whole")),
    ):
        refused = http.post("/api/owner/queue", json=bad)
        assert refused.status_code in {404, 422}, (bad, refused.text)
    assert len(http.get("/api/owner/queue").json()["items"]) == 1


def test_an_order_outside_the_envelope_needs_its_own_confirmation(desk):
    _, http = desk
    wide = preset("wide", allow_external_audio=True)
    assert http.post("/api/owner/control/presets", json=wide).status_code == 200
    refused = http.post("/api/owner/queue", json=dict(preset="wide"))
    assert refused.status_code == 409
    assert refused.json()["detail"] == (
        "Outside the local envelope: external audio is allowed. Confirm this order to queue it."
    )
    looked = http.post("/api/owner/queue", json=dict(preset="wide", dry_run=True)).json()
    assert looked["outside"] == ["external audio is allowed"]
    confirmed = http.post("/api/owner/queue", json=dict(preset="wide", confirm_outside=True))
    assert confirmed.status_code == 201
    assert confirmed.json()["summary"]["outside"] == ["external audio is allowed"]


def test_ordering_is_configuration_and_the_brief_is_a_read():
    assert operation_for("POST", "/api/owner/queue").effect == "configure"
    for action in ("cancel", "first"):
        assert operation_for("POST", f"/api/owner/queue/lq_x/{action}").effect == "configure"
    assert operation_for("POST", "/api/owner/queue/lq_x/dispatch") is None
    for path in ("queue", "monitoring/brief"):
        chosen = operation_for("GET", "/api/owner/" + path)
        assert chosen.effect == "read" and not chosen.local_only


SECRETS = ("SENTINEL-ACCOUNT the river is louder than the road", "SENTINEL-REASONING")


def test_the_brief_says_what_runs_and_what_waits_without_any_listening_text(desk):
    app, http = desk
    transport = app.state.transport()
    control = transport.control()
    gate = threading.Event()

    def listen(source, *, operation_id):
        assert gate.wait(10)
        return {"result": {"listening_event": {"akousma_id": "akm_brief", "summary": SECRETS[0]}}}

    control.listen = listen
    control.call = lambda owner, path, payload=None, **kw: (
        controls()
        if path == "/listening/options"
        else {
            "record": {
                "akousma_id": "akm_brief",
                "summary": SECRETS[0],
                "auditum": {"listenings": []},
            }
        }
        if path.startswith("/api/records/")
        else {"items": [], "count": 0}
        if path.startswith("/workspace/library")
        else {"sound_id": "s", "path": "/a.wav", "sha256": "d" * 64, "duration": 10.0}
    )
    started = http.post(
        "/api/owner/control/run",
        json=dict(request_id="desk_brief_1", options=json.loads(json.dumps(body()["options"]))),
    )
    assert started.status_code == 200, started.text
    assert control.get("desk_brief_1")["request_origin"] == {"ingress": "loopback"}
    delivered = http.post(
        "/api/owner/arrivals", content=tone(), headers={"Idempotency-Key": "delivery-key-0001"}
    ).json()
    http.post("/api/owner/queue", json=dict(preset="quiet", arrival_id=delivered["id"]))
    during = http.get("/api/owner/monitoring/brief")
    assert during.status_code == 200
    brief = during.json()
    assert brief["contract"] == "khipu/monitoring-brief/v1"
    assert brief["transport"]["mode"] == "running" and brief["transport"]["needs_review"] is False
    (running,) = brief["running"]
    assert running["id"] == "desk_brief_1" and running["label"] == "Rain"
    assert running["stage"] == "listening" and running["ingress"] == "loopback"
    assert brief["queue"]["queued"] == 1 and brief["queue"]["next"][0]["label"] == delivered["name"]
    assert brief["arrivals"]["unheard"] == 1 and brief["arrivals"]["by_state"] == {"queued": 1}
    assert brief["recent"] == [] and brief["program"] is None and brief["programs"] == []
    gate.set()
    settle(SimpleNamespace(control=control), "desk_brief_1")
    run = control.get("desk_brief_1")
    run["results"]["reasoning_answer"] = SECRETS[1]
    control.save(run)
    after = http.get("/api/owner/monitoring/brief")
    assert [r["id"] for r in after.json()["recent"]] == ["desk_brief_1"]
    assert after.json()["recent"][0]["status"] == "complete" and after.json()["running"] == []
    assert len(after.content) < 4096
    for secret in SECRETS:
        assert secret not in during.text and secret not in after.text
    assert "/" not in json.dumps(after.json()["queue"]) and str(control.root) not in after.text


def test_a_queued_order_keeps_its_device_out_of_the_exports(world):
    """The order's origin is kept on the run. The history export and the Station feed read
    runs through their own allowlists, and neither carries it."""
    import runpy
    from pathlib import Path

    from khipu.station_feed import read_stores

    item, _, _ = world.queue.enqueue(
        request_id="queued_label_1", kind="run", body=body(), preset="p",
        origin=dict(ingress="tailnet", device_label="SENTINEL-DEVICE-kestrel"),
    )  # fmt: skip
    world.transport.tick()
    settle(world, "queued_label_1")
    run = world.control.get("queued_label_1")
    assert run["request_origin"]["device_label"] == "SENTINEL-DEVICE-kestrel"
    export = runpy.run_path(str(Path(__file__).parents[1] / "scripts/export_history.py"))
    assert "SENTINEL" not in json.dumps(export["_from_payload"]("runs", run))
    workspace = world.control.root.parents[1]
    feed = read_stores(workspace, {})
    assert [r["id"] for r in feed["runs"]] == ["queued_label_1"]
    from khipu import station_projection

    # The Station projects a run through named fields; the order's origin is not one of them.
    source = Path(station_projection.__file__).read_text()
    assert "request_origin" not in source and "device_label" not in source


def test_an_agents_queued_order_starts_as_model_proposed_and_names_its_agent(world):
    item, _, _ = world.queue.enqueue(
        request_id="agent-arpa_queued01", kind="run", body=body(), preset=None,
        origin=dict(ingress="loopback", agent="agent:arpa"),
        initiator_class="model_proposed_admitted",
    )  # fmt: skip
    world.transport.tick()
    settle(world, "agent-arpa_queued01")
    run = world.control.get("agent-arpa_queued01")
    assert run["initiator_class"] == "model_proposed_admitted"
    assert run["request_origin"]["agent"] == "agent:arpa"
    assert world.queue.get(item["id"])["status"] == "dispatched"


def through(http, generation="g1"):
    """khipu-mcp's loopback transport, in process: the real routes, JSON unless told otherwise."""
    from khipu.eco_bridge import BridgeError

    def transport(method, path, payload, headers):
        if path == "/runtime.json":
            return dict(owner_controls=True, workspace=dict(id="ws", generation=generation)), {}
        sent = {"Content-Type": "application/json", **headers}
        answer = http.request(method, path, content=payload, headers=sent)
        if answer.status_code >= 400:
            # As the bridge does: a short reason from the owner's answer comes with the refusal.
            try:
                detail = answer.json().get("detail")
            except ValueError:
                detail = None
            raise BridgeError(
                "owner_refused", status=answer.status_code, outcome="refused",
                detail=detail[:300] if isinstance(detail, str) else None,
            )  # fmt: skip
        # The real app here runs without a workspace; the headers it would echo are echoed.
        return answer.json(), {
            "X-Khipu-Workspace": headers["X-Khipu-Workspace"],
            "X-Khipu-Generation": headers["X-Khipu-Generation"],
        }

    return transport


def agent(http, folder=None, profile="listen"):
    from khipu import agent_mcp

    return agent_mcp.KhipuAgentServer(
        profile=profile, agent="arpa", origin="http://127.0.0.1:5388", workspace="ws",
        transport=through(http), arrivals_from=folder,
    )  # fmt: skip


def test_an_agent_delivers_only_audio_files_from_its_own_folder(desk, tmp_path):
    from khipu.agent_mcp import ToolError

    _, http = desk
    inbox, elsewhere = tmp_path / "inbox", tmp_path / "elsewhere"
    inbox.mkdir()
    elsewhere.mkdir()
    (inbox / "take one.wav").write_bytes(tone(2.0))
    (elsewhere / "secret.wav").write_bytes(tone(1.0, b"\x05\x00"))
    (inbox / "link.wav").symlink_to(elsewhere / "secret.wav")
    (inbox / "notes.txt").write_text("not a sound")
    (inbox / "nested").mkdir()
    arpa = agent(http, inbox)
    # The note of a sound is its listener's own: an agent's delivery carries none.
    with pytest.raises(ToolError, match="carries no note"):
        arpa.t_send_arrival({"file": "take one.wav", "note": "a model's words"})
    first = arpa.t_send_arrival({"file": "take one.wav"})
    receipt = first["arrival"]
    assert first["outcome"] == "received" and receipt["delivered_by"] == "agent:arpa"
    assert receipt["declared"]["device_label"] == "agent:arpa"
    assert receipt["declared"]["note_attached"] is False and "note" not in receipt["declared"]
    # What the listener writes on it later stays with Khipu: the agent learns only that it is
    # there, and nothing of the account it becomes.
    written = http.put(f"/api/owner/arrivals/{receipt['id']}/note", json=dict(note="my words"))
    assert written.status_code == 200
    seen = arpa.t_arrivals(dict(arrival_id=receipt["id"]))
    assert seen["declared"]["note_attached"] is True and "note" not in seen
    assert "my words" not in json.dumps(seen)
    again = arpa.t_send_arrival({"file": "take one.wav"})
    assert again["arrival"]["id"] == receipt["id"]
    for name in (
        "link.wav",
        "notes.txt",
        "../elsewhere/secret.wav",
        "nested",
        ".hidden.wav",
        "absent.wav",
    ):
        with pytest.raises(ToolError):
            arpa.t_send_arrival({"file": name})
    with pytest.raises(ToolError):
        agent(http).t_send_arrival({"file": "take one.wav"})
    with pytest.raises(ValueError):
        agent(http, inbox, profile="read")
    listed = arpa.t_arrivals({})["arrivals"]
    assert [a["id"] for a in listed] == [receipt["id"]]
    assert all("location" not in a["declared"] for a in listed)


def test_an_agent_prepares_an_arrival_queues_it_and_reads_what_khipu_does(
    desk, tmp_path, monkeypatch
):
    app, http = desk
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "take.wav").write_bytes(tone(3.0))
    arpa = agent(http, inbox)
    # The desk's Oída double names no profile; a real one does, and the envelope reads it.
    monkeypatch.setattr(arpa, "_oida_profile", lambda: "mac-mps")
    arrival = arpa.t_send_arrival({"file": "take.wav"})["arrival"]
    app.state.transport().command("stop")
    prepared = arpa.t_prepare_listening(dict(preset="quiet", arrival_id=arrival["id"], seconds=2))
    assert prepared["payload"]["options"]["source"]["ref"] == "arrival:" + arrival["id"]
    assert prepared["envelope"]["inside"] is True, prepared["envelope"]
    started = arpa.t_start_listening(
        dict(payload=prepared["payload"], digest=prepared["digest"],
             request_id="agent-arpa_queued02", enqueue=True)
    )  # fmt: skip
    assert started["outcome"] == "queued" and started["status"] == "queued"
    queued = arpa.t_queue({})
    (item,) = queued["items"]
    assert queued["transport"] == "stopped" and item["request_id"] == "agent-arpa_queued02"
    assert item["origin"]["agent"] == "agent:arpa" and item["origin"]["arrival_id"] == arrival["id"]
    stored = app.state.transport().queue.get(item["id"])
    assert stored["initiator_class"] == "model_proposed_admitted"
    assert stored["body"]["options"] == prepared["payload"]["options"]
    assert arpa.t_arrivals(dict(arrival_id=arrival["id"]))["state"] == "queued"
    now = arpa.t_now({})
    assert now["contract"] == "khipu/monitoring-brief/v1" and now["queue"]["queued"] == 1
    # The same start again finds the same order; another id for it is a new order only if new.
    again = arpa.t_start_listening(
        dict(payload=prepared["payload"], digest=prepared["digest"],
             request_id="agent-arpa_queued02", enqueue=True)
    )  # fmt: skip
    assert again["item"] == item["id"]


def test_a_prepared_listening_is_queued_only_for_an_agent_and_as_prepared(desk):
    _, http = desk
    prepared = dict(kind="run", options=body()["options"])
    order = dict(prepared=prepared, request_id="agent-arpa_queued03")
    assert http.post("/api/owner/queue", json=order).status_code == 422
    bad = {"X-Khipu-Agent": "Arpa!"}
    assert http.post("/api/owner/queue", json=order, headers=bad).status_code == 422
    agent_header = {"X-Khipu-Agent": "arpa"}
    for wrong in (
        dict(order, preset="quiet"),
        dict(order, prepared=dict(prepared, extra=1)),
        dict(order, prepared=dict(kind="run")),
        dict(order, window=dict(mode="whole")),
    ):
        assert http.post("/api/owner/queue", json=wrong, headers=agent_header).status_code == 422
    placed = http.post("/api/owner/queue", json=order, headers=agent_header)
    assert placed.status_code == 201, placed.text
    assert placed.json()["summary"]["preset_name"] == "Prepared by the agent"


# -- holds that end, orders that fit, and what a lost answer can ask ------------------------------


def test_an_expiry_that_only_the_brief_notices_lets_the_arrival_go(desk):
    """Sent with the transport stopped and looked at a day later: the brief is the first to read
    the queue, so it is the one that finds the order expired. The arrival is free again."""
    import time

    app, http = desk
    delivered = http.post(
        "/api/owner/arrivals", content=tone(), headers={"Idempotency-Key": "delivery-key-0001"}
    ).json()
    app.state.transport().command("stop")
    placed = http.post("/api/owner/queue", json=dict(preset="quiet", arrival_id=delivered["id"]))
    assert placed.status_code == 201
    assert http.post(f"/api/owner/arrivals/{delivered['id']}/dismiss").status_code == 409
    queue = app.state.transport().queue
    queue.clock = lambda: time.time() + listening_queue.EXPIRES_SECONDS + 1
    brief = http.get("/api/owner/monitoring/brief").json()
    assert brief["queue"]["queued"] == 0 and brief["arrivals"]["by_state"] == {"received": 1}
    assert queue.get(placed.json()["id"])["status"] == "expired"
    after = http.get(f"/api/owner/arrivals/{delivered['id']}").json()
    assert after["state"] == "received" and "queued" not in after
    assert http.post(f"/api/owner/arrivals/{delivered['id']}/dismiss").status_code == 200


def test_an_order_held_in_another_workspace_says_where_and_ends_with_its_date(desk, monkeypatch):
    """The queue is each workspace's and the arrival is the operator's. From another workspace
    the arrival still says it is queued, where, and until when; and it can be ordered there."""
    app, http = desk
    delivered = http.post(
        "/api/owner/arrivals", content=tone(), headers={"Idempotency-Key": "delivery-key-0001"}
    ).json()
    app.state.transport().command("stop")
    first = http.post("/api/owner/queue", json=dict(preset="quiet", arrival_id=delivered["id"]))
    monkeypatch.setenv("KHIPU_WORKSPACE_ID", "ws_other")
    second = http.post("/api/owner/queue", json=dict(preset="quiet", arrival_id=delivered["id"]))
    assert first.status_code == second.status_code == 201
    receipt = http.get(f"/api/owner/arrivals/{delivered['id']}").json()
    assert receipt["state"] == "queued"
    assert sorted((h["workspace_id"], h["until"]) for h in receipt["queued"]) == sorted(
        [("ws_fixture", first.json()["expires_at"]), ("ws_other", second.json()["expires_at"])]
    )
    refused = http.post(f"/api/owner/arrivals/{delivered['id']}/dismiss")
    assert refused.status_code == 409 and "queued in workspace ws_" in refused.json()["detail"]
    for item in (first, second):
        assert http.post(f"/api/owner/queue/{item.json()['id']}/cancel").status_code == 200
    assert http.get(f"/api/owner/arrivals/{delivered['id']}").json()["state"] == "received"


def chain(steps):
    payload, count = preparation.window_chain(
        "quiet", body()["options"], duration=steps * 60.0, seconds=60, name="a long take"
    )
    assert count == steps
    return dict(kind="program", plan=payload["plan"])


def test_an_agents_order_has_room_for_a_whole_program_and_a_page_order_stays_small(desk):
    app, http = desk
    app.state.transport().command("stop")
    agent_header = {"X-Khipu-Agent": "arpa"}
    for steps, request_id in ((5, "agent-arpa_program05"), (24, "agent-arpa_program24")):
        order = dict(prepared=chain(steps), request_id=request_id)
        sent = json.dumps(order).encode()
        assert len(sent) > listening_queue.ORDER_BYTES
        placed = http.post("/api/owner/queue", content=sent, headers=agent_header)
        assert placed.status_code == 201, placed.text
        assert placed.json()["kind"] == "program" and placed.json()["summary"]["passes"] == steps
    assert len(sent) < listening_queue.PREPARED_ORDER_BYTES // 4
    # Without its agent an order keeps the small bound, whatever it carries.
    assert http.post("/api/owner/queue", content=sent).status_code == 413
    padded = json.dumps(dict(preset="quiet", question="?" * 9000)).encode()
    assert http.post("/api/owner/queue", content=padded).status_code == 413
    huge = b"{" + b" " * listening_queue.PREPARED_ORDER_BYTES + b"}"
    assert http.post("/api/owner/queue", content=huge, headers=agent_header).status_code == 413


def test_the_queue_says_what_became_of_one_order_and_reconcile_reads_it(desk, monkeypatch):
    """An agent that lost the answer to an enqueued start asks before it orders again."""
    app, http = desk
    arpa = agent(http)
    monkeypatch.setattr(arpa, "_oida_profile", lambda: "mac-mps")
    app.state.transport().command("stop")
    prepared = arpa.t_prepare_listening(dict(preset="quiet"))
    start = dict(payload=prepared["payload"], digest=prepared["digest"], enqueue=True)
    queued = arpa.t_start_listening(dict(start, request_id="agent-arpa_waiting01"))
    assert queued["outcome"] == "queued"
    asked = http.get("/api/owner/queue", params=dict(request_id="agent-arpa_waiting01")).json()
    assert asked["requested"]["id"] == queued["item"] and "body" not in asked["requested"]
    assert (
        http.get("/api/owner/queue", params=dict(request_id="agent-arpa_absent01")).json()[
            "requested"
        ]
        is None
    )
    assert http.get("/api/owner/queue", params=dict(request_id="x y")).status_code == 422
    assert "requested" not in http.get("/api/owner/queue").json()
    waiting = arpa.t_reconcile(dict(request_id="agent-arpa_waiting01"))
    assert waiting["outcome"] == "queued" and waiting["status"] == "queued"
    assert waiting["item"] == queued["item"] and waiting["expires_at"]
    assert "do not order it again" in waiting["note"]
    assert http.post(f"/api/owner/queue/{queued['item']}/cancel").status_code == 200
    cancelled = arpa.t_reconcile(dict(request_id="agent-arpa_waiting01"))
    assert cancelled["outcome"] == "not_started" and cancelled["status"] == "cancelled"
    # An order whose dispatch could not be settled says that the owner reviews it first.
    review = arpa.t_start_listening(dict(start, request_id="agent-arpa_review01"))
    transport = app.state.transport()
    transport.queue.settle(review["item"], "dispatching")
    transport.hold_for_review(transport.queue.get(review["item"]), "connection reset")
    held = arpa.t_reconcile(dict(request_id="agent-arpa_review01"))
    assert held["outcome"] == "not_started" and held["status"] == "needs_review"
    assert held["error"] == "connection reset" and "owner reviews it" in held["note"]
    absent = arpa.t_reconcile(dict(request_id="agent-arpa_absent01"))
    assert absent["outcome"] == "not_admitted"
    # An id the queue could never hold is answered without asking it.
    assert arpa.t_reconcile(dict(request_id="a.b:c"))["outcome"] == "not_admitted"


def test_a_start_that_names_its_agent_is_model_proposed_and_says_who(desk):
    """The same order, queued or started at once, carries the same attribution."""
    app, http = desk
    control = app.state.transport().control()
    control.listen = lambda source, *, operation_id: {
        "result": {"listening_event": {"akousma_id": "akm_agent"}}
    }
    control.call = lambda owner, path, payload=None, **kw: (
        controls()
        if path == "/listening/options"
        else {"record": {"akousma_id": "akm_agent", "auditum": {"listenings": []}}}
        if path.startswith("/api/records/")
        else {"items": [], "count": 0}
        if path.startswith("/workspace/library")
        else {"sound_id": "s", "path": "/a.wav", "sha256": "d" * 64, "duration": 10.0}
    )
    asked = dict(options=json.loads(json.dumps(body()["options"])))
    headers = {"X-Khipu-Agent": "arpa"}
    claimed = dict(asked, request_id="agent-arpa_direct01", initiator_class="operator_manual")
    assert http.post("/api/owner/control/run", json=claimed, headers=headers).status_code == 200
    settle(SimpleNamespace(control=control), "agent-arpa_direct01")
    run = control.get("agent-arpa_direct01")
    assert run["initiator_class"] == "model_proposed_admitted"
    assert run["request_origin"] == {"ingress": "loopback", "agent": "agent:arpa"}
    # The desk's own start says nothing of an agent and stays the operator's.
    assert (
        http.post("/api/owner/control/run", json=dict(asked, request_id="desk_direct_01"))
    ).status_code == 200
    settle(SimpleNamespace(control=control), "desk_direct_01")
    own = control.get("desk_direct_01")
    assert own["initiator_class"] == "operator_manual"
    assert own["request_origin"] == {"ingress": "loopback"}
    bad = http.post(
        "/api/owner/control/run",
        json=dict(asked, request_id="agent-arpa_direct02"),
        headers={"X-Khipu-Agent": "Arpa!"},
    )
    assert bad.status_code == 422
    # A program has no initiator class of its own: it carries the agent in its origin.
    seen = {}

    def start_program(value, *, request_origin=None):
        seen.update(request_origin)
        return dict(id=value.request_id, status="running")

    app.state.transport().programs().start = start_program
    plan = chain(2)["plan"]
    started = http.post(
        "/api/owner/programs/start",
        json=dict(request_id="agent-arpa_program01", plan=plan),
        headers=headers,
    )
    assert started.status_code == 200, started.text
    assert seen == {"ingress": "loopback", "agent": "agent:arpa"}


def test_an_agents_direct_start_sends_its_name(desk, monkeypatch):
    app, http = desk
    arpa = agent(http)
    monkeypatch.setattr(arpa, "_oida_profile", lambda: "mac-mps")
    sent = []
    real = arpa._transport

    def watching(method, path, payload, headers):
        sent.append((method, path, headers.get("X-Khipu-Agent")))
        return real(method, path, payload, headers)

    arpa._transport = watching
    prepared = arpa.t_prepare_listening(dict(preset="quiet"))
    control = app.state.transport().control()
    monkeypatch.setattr(
        control, "start", lambda req, **kw: dict(id=req.request_id, status="running")
    )
    started = arpa.t_start_listening(
        dict(payload=prepared["payload"], digest=prepared["digest"],
             request_id="agent-arpa_direct03")
    )  # fmt: skip
    assert started["outcome"] == "started"
    assert ("POST", "/api/owner/control/run", "arpa") in sent


def test_a_queue_action_held_for_review_is_resolved_and_the_queue_goes_on(desk):
    """An unknown dispatch stops admission. The operator checks the owner, records how, and
    resumes: the held item is never dispatched again, and the next one is."""
    app, http = desk
    transport = app.state.transport()
    control = transport.control()
    heard = []

    def listen(source, *, operation_id):
        heard.append(operation_id)
        return {"result": {"listening_event": {"akousma_id": "akm_review"}}}

    control.listen = listen
    control.call = lambda owner, path, payload=None, **kw: (
        controls()
        if path == "/listening/options"
        else {"record": {"akousma_id": "akm_review", "auditum": {"listenings": []}}}
        if path.startswith("/api/records/")
        else {"items": [], "count": 0}
        if path.startswith("/workspace/library")
        else {"sound_id": "s", "path": "/a.wav", "sha256": "d" * 64, "duration": 10.0}
    )
    transport.command("stop")
    delivered = http.post(
        "/api/owner/arrivals", content=tone(), headers={"Idempotency-Key": "delivery-key-0001"}
    ).json()
    lost = http.post(
        "/api/owner/queue",
        json=dict(preset="quiet", arrival_id=delivered["id"], request_id="remote_order_lost"),
    ).json()
    kept = http.post("/api/owner/queue", json=dict(preset="quiet", request_id="remote_order_next"))
    assert kept.status_code == 201
    # The dispatch of the first was cut: nobody knows whether its run was made.
    transport.queue.settle(lost["id"], "dispatching")
    transport.hold_for_review(transport.queue.get(lost["id"]), "connection reset")
    state = http.get("/api/owner/transport/state").json()
    assert state["mode"] == "needs_review" and state["admission"] == "stopped"
    assert [a["id"] for a in state["actions"]] == ["queue-" + lost["id"]]
    assert http.get("/api/owner/monitoring/brief").json()["transport"]["needs_review"] is True
    # The arrival is not kept queued by an item that will never run.
    assert http.get(f"/api/owner/arrivals/{delivered['id']}").json()["state"] == "received"
    assert http.post("/api/owner/transport/resume").status_code == 409
    review = "/api/owner/transport/actions/queue-" + lost["id"] + "/review"
    assert http.post(review, json=dict(reason="short")).status_code == 422
    reviewed = http.post(review, json=dict(reason="No run with this id exists in Control."))
    assert reviewed.status_code == 200 and reviewed.json()["status"] == "reviewed"
    assert http.post(review, json=dict(reason="No run with this id exists.")).status_code == 409
    resumed = http.post("/api/owner/transport/resume")
    assert resumed.status_code == 200 and resumed.json()["mode"] == "running"
    assert resumed.json()["actions"] == []
    transport.tick()
    worker = control.threads.get("remote_order_next")
    if worker is not None:
        worker.join(10)
    assert transport.queue.get(kept.json()["id"])["status"] == "dispatched"
    assert control.get("remote_order_next")["status"] == "complete" and len(heard) == 1
    assert transport.queue.get(lost["id"])["status"] == "needs_review"
    with pytest.raises(HTTPException):
        control.get("remote_order_lost")
    brief = http.get("/api/owner/monitoring/brief").json()
    assert brief["transport"]["needs_review"] is False and brief["queue"]["needs_review"] == 1


# -- whose words reach an agent -----------------------------------------------------------------


def test_an_agent_delivers_a_file_whose_name_has_accents_however_it_is_spelled(desk, tmp_path):
    """A voice memo is called what its owner called it. The file system may keep the accent
    composed or apart, and the agent may say it either way."""
    import unicodedata

    from khipu.agent_mcp import ToolError

    _, http = desk
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    name = unicodedata.normalize("NFC", "Nueva grabación 7.m4a")
    (inbox / name).write_bytes(tone(2.0))
    (inbox / "鳥の声.wav").write_bytes(tone(1.0, b"\x05\x00"))
    arpa = agent(http, inbox)
    composed = arpa.t_send_arrival({"file": name})
    assert composed["outcome"] == "received" and composed["arrival"]["name"] == name
    apart = arpa.t_send_arrival({"file": unicodedata.normalize("NFD", name)})
    assert apart["arrival"]["id"] == composed["arrival"]["id"]
    assert arpa.t_send_arrival({"file": "鳥の声.wav"})["arrival"]["name"] == "鳥の声.wav"
    # A script whose letters keep their marks after composing them.
    (inbox / "पक्षी.wav").write_bytes(tone(1.0, b"\x06\x00"))
    assert arpa.t_send_arrival({"file": "पक्षी.wav"})["arrival"]["name"] == "पक्षी.wav"
    for bad in ("../Nueva grabación 7.m4a", "a/b.wav", "x\x00.wav", "línea\n.wav", "c:\\x.wav"):
        with pytest.raises(ToolError):
            arpa.t_send_arrival({"file": bad})


def test_an_agent_reads_no_persons_account_and_no_reference_to_one(desk, monkeypatch):
    from khipu import agent_mcp
    from khipu.accounts import is_persons_account
    from khipu.agent_mcp import ToolError

    _, http = desk
    arpa = agent(http)
    human = dict(
        akousma_id="akm_human_1",
        summary="SENTINEL-NOTE the gate by the river",
        auditum=dict(listenings=[dict(listener_type="human", note="SENTINEL-NOTE")]),
        listening={"oida.human": dict(payload=dict(note="SENTINEL-NOTE"))},
    )
    machine = dict(
        akousma_id="akm_run",
        summary="rain on metal",
        auditum=dict(listenings=[dict(listener_type="agent")]),
    )
    both = dict(auditum=dict(listenings=[dict(listener_type="agent"), dict(listener_type="human")]))
    assert is_persons_account(human) and not is_persons_account(machine)
    assert (
        not is_persons_account(both) and not is_persons_account({}) and not is_persons_account(None)
    )
    assert is_persons_account(dict(listening={"oida.human": {}}))
    asked = []

    def get(path):
        asked.append(path)
        if path.endswith("/stack"):
            return dict(layers=[dict(layer="interpretation", attributed_to="a listener")])
        return dict(record=human if "akm_human_1" in path else machine, visibility="private")

    monkeypatch.setattr(arpa, "get", get)
    for view in ("record", "stack"):
        with pytest.raises(ToolError, match="person's own account"):
            arpa.t_record(dict(record_id="akm_human_1", view=view))
    # The stack of a person's account is never asked for; the owner's switch is read, and off.
    assert [p for p in asked if p != "/api/owner/agents/access"] == [
        "/api/owner/memory/akm_human_1"
    ] * 2
    assert "/api/owner/agents/access" in asked
    assert arpa.t_record(dict(record_id="akm_run"))["record"]["summary"] == "rain on metal"
    assert arpa.t_record(dict(record_id="akm_run", view="stack"))["layers"]
    # A run names the account a note became; that id never reaches the agent.
    run = dict(
        id="agent-arpa_note0001",
        results=dict(
            record_id="akm_run",
            arrival=dict(
                id="arr_" + "1" * 24,
                note_account=dict(status="linked", human_akousma_id="akm_human_1"),
            ),
        ),
    )
    monkeypatch.setattr(arpa, "_run_or_program", lambda identifier: ("run", run))
    answer = arpa.handle(
        dict(jsonrpc="2.0", id=1, method="tools/call",
             params=dict(name="run", arguments=dict(id="agent-arpa_note0001")))
    )  # fmt: skip
    text = answer["result"]["content"][0]["text"]
    assert "akm_human_1" not in text and "human_akousma_id" not in text
    assert json.loads(text)["value"]["results"]["arrival"]["note_account"] == {"status": "linked"}
    assert agent_mcp.scrub([dict(human_akousma_id="x", kept=1)]) == [dict(kept=1)]


def test_an_agent_reads_a_persons_notes_only_while_the_owner_allows_it(desk, tmp_path, monkeypatch):
    """The owner's switch, off by default: on, the note and the account it became reach the
    agent marked as a person's words; off again, nothing of them does. An agent cannot turn it
    on, and an unreadable switch is off."""
    from khipu.agent_mcp import ToolError

    _, http = desk
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "take.wav").write_bytes(tone(1.0))
    arpa = agent(http, inbox)
    assert arpa.persons_notes() is False
    receipt = arpa.t_send_arrival({"file": "take.wav"})["arrival"]
    assert (
        http.put(
            f"/api/owner/arrivals/{receipt['id']}/note", json=dict(note="SENTINEL my words")
        ).status_code
        == 200
    )
    seen = arpa.t_arrivals(dict(arrival_id=receipt["id"]))
    assert "SENTINEL" not in json.dumps(seen) and "persons_note" not in seen

    refused = http.put(
        "/api/owner/agents/access",
        json=dict(changes=dict(persons_notes=True), expected_revision=0),
        headers={"X-Khipu-Agent": "arpa"},
    )
    assert refused.status_code == 403 and arpa.persons_notes() is False
    turned = http.put(
        "/api/owner/agents/access", json=dict(changes=dict(persons_notes=True), expected_revision=0)
    )
    assert turned.status_code == 200 and arpa.persons_notes() is True
    seen = arpa.t_arrivals(dict(arrival_id=receipt["id"]))
    assert seen["persons_note"]["text"] == "SENTINEL my words"
    assert (
        seen["persons_note"]["whose"] == "person"
        and "person's own words" in (seen["persons_note"]["words"])
    )
    listed = arpa.t_arrivals({})
    assert any(row.get("persons_note") for row in listed["arrivals"])

    human = dict(
        akousma_id="akm_human_1",
        summary="SENTINEL my words",
        auditum=dict(listenings=[dict(listener_type="human")]),
    )
    real_get = arpa.get

    def get(path):
        if path.startswith("/api/owner/memory/akm_human_1"):
            return (
                dict(layers=[dict(layer="interpretation")])
                if path.endswith("/stack")
                else dict(record=human, visibility="private")
            )
        return real_get(path)

    monkeypatch.setattr(arpa, "get", get)
    read = arpa.t_record(dict(record_id="akm_human_1"))
    assert read["account"] == "person" and read["value"]["record"]["summary"].startswith("SENTINEL")
    assert arpa.t_record(dict(record_id="akm_human_1", view="stack"))["value"]["layers"]
    run = dict(
        id="agent-arpa_note0002",
        results=dict(arrival=dict(note_account=dict(status="linked", human_akousma_id="akm_h"))),
    )
    monkeypatch.setattr(arpa, "_run_or_program", lambda identifier: ("run", run))
    call = dict(jsonrpc="2.0", id=1, method="tools/call",
                params=dict(name="run", arguments=dict(id="agent-arpa_note0002")))  # fmt: skip
    assert "akm_h" in arpa.handle(call)["result"]["content"][0]["text"]

    current = http.get("/api/owner/agents/access").json()
    assert (
        http.put(
            "/api/owner/agents/access",
            json=dict(changes=dict(persons_notes=False), expected_revision=current["revision"]),
        ).status_code
        == 200
    )
    assert "akm_h" not in arpa.handle(call)["result"]["content"][0]["text"]
    with pytest.raises(ToolError, match="person's own account"):
        arpa.t_record(dict(record_id="akm_human_1"))
    monkeypatch.setattr(arpa, "get", real_get)
    seen = arpa.t_arrivals(dict(arrival_id=receipt["id"]))
    assert "SENTINEL" not in json.dumps(seen)

    # A switch that cannot be read is off.
    from khipu.eco_bridge import BridgeError

    def broken(path):
        raise BridgeError("read_failed")

    monkeypatch.setattr(arpa, "get", broken)
    assert arpa.persons_notes() is False


def test_what_an_agent_prepares_says_it_is_its_own_proposal(desk, monkeypatch):
    """The preview and the run say the same of who proposed it."""
    _, http = desk
    arpa = agent(http)
    monkeypatch.setattr(arpa, "_oida_profile", lambda: "mac-mps")
    prepared = arpa.t_prepare_listening(dict(preset="quiet"))
    assert prepared["payload"]["options"]["initiator_class"] == "model_proposed_admitted"
    assert '"initiator": "model_proposed_admitted"' in json.dumps(prepared["preview"])
    assert "operator_manual" not in json.dumps(prepared["preview"])


@pytest.mark.parametrize("change", ["cancel", "cancel_outage", "expire", "next", "pause", "revoke"])
def test_queue_rechecks_after_owner_read(world, monkeypatch, change):
    from khipu import agent_access

    first, _, _ = world.queue.enqueue(
        request_id="queued_preflight_1",
        kind="run",
        body=body(),
        preset="p",
        origin={"ingress": "loopback", "agent": "agent:arpa"},
    )
    other = order(world, "queued_preflight_2")
    revoked = False

    def change_while_checking(options):
        nonlocal revoked
        if change.startswith("cancel"):
            world.queue.cancel(first["id"])
            if change == "cancel_outage":
                raise HTTPException(503, "owner unavailable")
        elif change == "next":
            world.queue.mark_next(other["id"])
        elif change == "expire":
            world.clock.now = first["expires"]
        elif change == "pause":
            world.transport.mode = "paused"
            world.transport.epoch += 1
        else:
            revoked = True

    monkeypatch.setattr(agent_access, "check_run_options", lambda _: "Revoked" if revoked else None)
    monkeypatch.setattr(world.control, "preflight", change_while_checking)
    started = []
    monkeypatch.setattr(world.control, "start", lambda *a, **kw: started.append(a) or {})
    world.transport.dispatch_queued()
    expected = {"expire": "expired", "next": "queued", "pause": "queued", "revoke": "refused"}
    assert world.queue.get(first["id"])["status"] == expected.get(change, "cancelled")
    assert not started and world.transport.requests == 0
    assert not getattr(world.transport, "queue_wait_until", 0)


def test_queue_revision_tracks_order_across_connections_and_rolls_back(tmp_path):
    queue = listening_queue.ListeningQueue(tmp_path)
    peer = listening_queue.ListeningQueue(tmp_path)
    assert queue.counts()["revision"] == 0

    def add(i):
        return queue.enqueue(
            request_id=f"revision_{i}", kind="run", body={"n": i}, preset=None, origin={}
        )[0]

    add(1)
    second = add(2)
    original = peer.counts()
    assert original["queued"] == 2
    assert add(2)["id"] == second["id"]
    assert queue.counts() == original
    peer.first(second["id"])
    reordered = queue.counts()
    assert reordered["queued"] == 2 and reordered["revision"] > original["revision"]
    with pytest.raises(RuntimeError), queue.db() as db:
        db.execute("DELETE FROM items WHERE id=?", (second["id"],))
        # Monitoring must still be able to read the last committed version during a writer.
        assert peer.counts() == reordered
        raise RuntimeError("roll back")
    assert peer.counts() == reordered
    queue.cancel(second["id"])
    assert peer.counts()["revision"] > reordered["revision"]
    assert peer.counts()["queued"] == 1
