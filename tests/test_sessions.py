"""Sessions: stations, pools and inputs heard with a fixed rotation, on stub owners."""

import io
import json
import threading
import wave
from types import SimpleNamespace

import pytest
from conftest import options

from khipu import pools, sessions


def tone(seconds, rate=8000, fill=b"\x01\x00") -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(fill * int(rate * seconds))
    return buffer.getvalue()


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def stations_two():
    """Two stations of the registry whose terms allow analysis."""
    from khipu.circuit_view import stations
    from khipu.source_inputs import RADIOS

    radios = {r["id"] for r in RADIOS}
    rows = [r for r in stations([])["stations"] if r["analysis"] and r["id"] in radios]
    return [rows[0]["id"], rows[1]["id"]]


@pytest.fixture
def world(service, tmp_path, monkeypatch):
    control, calls, seen, _record = service
    root = tmp_path / "sounds"
    (root / "field").mkdir(parents=True)
    (root / "field" / "a-long.wav").write_bytes(tone(100.0))
    (root / "field" / "b-short.wav").write_bytes(tone(30.0, fill=b"\x02\x00"))
    monkeypatch.setenv("KHIPU_FOLDER_ROOTS", str(root))
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    monkeypatch.setenv("KHIPU_WORKSPACE_ID", "ws_fixture")
    monkeypatch.setenv("KHIPU_ARRIVALS_ROOT", str(tmp_path / "operator" / "arrivals"))
    pool = pools.save_pool(
        "field",
        pools.PoolChanges(name="Field", folders=[pools.FolderChange(path=str(root / "field"))]),
        0,
    )
    pools.read_folder("field", pool["folders"][0]["id"])
    keys = stations_two()
    previous = control.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/sources/capture":
            return {"sources": [dict(id=k, consent="granted") for k in keys]}
        return previous(owner, path, payload, **kwargs)

    control.call = call
    preset = options()
    preset.source.seconds = 60.0
    with control.db() as db:
        db.execute(
            "INSERT INTO presets VALUES (?, ?)",
            (
                "whole",
                json.dumps(dict(id="whole", name="Whole", options=preset.model_dump(mode="json"))),
            ),
        )
    clock = Clock()
    service_ = sessions.SessionService(control, clock=clock, free=lambda _p: 500 * 1024**3,
                                       pressure=lambda: "normal")  # fmt: skip
    return SimpleNamespace(control=control, seen=seen, calls=calls, clock=clock, sessions=service_,
                           stations=keys, tmp=tmp_path)  # fmt: skip


def order(**changes):
    value = dict(
        title="A session", sources=dict(pools=[dict(pool="field")]),
        timing=dict(form="bounded", hours=1), listening=dict(preset="whole"),
    )  # fmt: skip
    value.update(changes)
    return value


def run(world, raw, **kwargs):
    preview = world.sessions.prepare(raw)[0]
    started = world.sessions.start(
        raw, preview["digest"], origin=dict(ingress="loopback"), **kwargs
    )
    thread = world.sessions.live[started["id"]]["thread"]
    thread.join(20)
    assert not thread.is_alive()
    return world.sessions.get(started["id"])


def heard(world):
    return [(s.kind, s.ref, s.start_seconds, s.seconds) for s in world.seen]


def test_a_pool_heard_whole_window_after_window_ends_when_every_file_was_heard(world):
    value = run(world, order())
    assert value["state"] == "ended" and value["end"] == "heard_all", value["end_reason"]
    files = [(r, s, n) for _k, r, s, n in heard(world)]
    long, short = files[0][0], files[2][0]
    assert files == [(long, 0.0, 60.0), (long, 60.0, 40.0), (short, 0.0, 30.0)]
    assert value["windows"] == 3 and value["sounds"] == 2
    # Each window is a run of Control that names its session, with no reasoning or routing.
    runs = [world.control.get(r) for r in value["runs"]]
    assert all(r["request_origin"]["session"] == value["id"] for r in runs)
    assert all(
        r["options"]["reasoning"] is False and r["options"]["decision"] is None for r in runs
    )
    assert all(r["initiator_class"] == "operator_manual" for r in runs)
    assert [m["status"] for m in world.sessions.brief(value["id"])["moves"]] == ["complete"] * 3


def test_so_many_sounds_end_the_session_and_the_first_window_of_each_file(world):
    value = run(
        world, order(timing=dict(form="bounded", sounds=1), hearing=dict(file=dict(mode="first")))
    )
    assert value["end"] == "sounds_heard" and value["sounds"] == 1 and value["windows"] == 1


def test_stations_rotate_by_their_stay_and_the_session_ends_when_its_hours_pass(world, monkeypatch):
    a, b = world.stations
    original = world.control.listen

    def listen(source, *, operation_id):
        world.clock.now += 70
        return original(source, operation_id=operation_id)

    monkeypatch.setattr(world.control, "listen", listen)
    value = run(world, order(sources=dict(radio=dict(stations=[a, b])),
                             hearing=dict(station=dict(stay_seconds=120)),
                             timing=dict(form="bounded", hours=0.15)))  # fmt: skip
    assert value["end"] == "time_passed"
    refs = [r for _k, r, _s, _n in heard(world)]
    assert refs == [a, a, b, b, a, a, b, b]
    assert value["sounds"] == 4


def test_a_pulsed_session_over_the_interface_input_rests_between_pulses(world):
    waits = []

    def wait(seconds):
        waits.append(seconds)
        world.clock.now += seconds

    world.sessions.wait = wait
    value = run(world, order(sources=dict(inputs=[dict(input="default")]),
                             timing=dict(form="pulsed", hours=0.05,
                                         pulse=dict(listen_seconds=5, every_seconds=60))))  # fmt: skip
    assert value["end"] == "time_passed"
    # Control hears the input through Oída's ring, so the run's source names the ring.
    assert [(k, n) for k, _r, _s, n in heard(world)] == [("microphone", 5.0)] * 3
    assert [m["source"] for m in world.sessions.brief(value["id"])["moves"]] == ["input:0"] * 3
    assert waits == [60.0, 60.0, 60.0]


def test_a_stop_ends_a_pulsed_session_while_it_rests(world):
    """A rest between pulses can last hours: a stop wakes it, and the reason is the one said."""
    import time

    raw = order(timing=dict(form="pulsed", hours=2, pulse=dict(listen_seconds=5, every_seconds=3600)))  # fmt: skip
    preview = world.sessions.prepare(raw, agent="agent:arpa")[0]
    started = world.sessions.start(raw, preview["digest"], origin=dict(ingress="loopback"),
                                   agent="agent:arpa")  # fmt: skip
    live = world.sessions.live[started["id"]]
    for _ in range(200):
        if world.sessions.get(started["id"])["state"] == "resting":
            break
        time.sleep(0.02)
    assert world.sessions.get(started["id"])["state"] == "resting"
    world.sessions.stop(started["id"], agent="agent:arpa")
    live["thread"].join(5)
    assert not live["thread"].is_alive(), "the stop did not wake the resting session"
    value = world.sessions.get(started["id"])
    assert (
        value["end"] == "stopped" and value["end_reason"] == "Stopped by the agent that started it"
    )


def test_a_rest_between_pulses_never_outlasts_the_sessions_hours(world):
    waits = []

    def wait(seconds):
        waits.append(seconds)
        world.clock.now += seconds

    world.sessions.wait = wait
    value = run(world, order(sources=dict(inputs=[dict(input="default")]),
                             timing=dict(form="pulsed", hours=0.5,
                                         pulse=dict(listen_seconds=5, every_seconds=3600))))  # fmt: skip
    # One pulse, then a rest that ends with the session's half hour, not an hour later.
    assert value["end"] == "time_passed" and len(heard(world)) == 1
    assert len(waits) == 1 and waits[0] <= 1800


def test_a_mixed_session_takes_its_sources_in_turn(world, monkeypatch):
    a, _b = world.stations
    original = world.control.listen

    def listen(source, *, operation_id):
        world.clock.now += 15
        return original(source, operation_id=operation_id)

    monkeypatch.setattr(world.control, "listen", listen)
    value = run(world, order(
        sources=dict(radio=dict(stations=[a]), pools=[dict(pool="field")], inputs=[dict(input="0")]),
        hearing=dict(station=dict(stay_seconds=10), file=dict(mode="first")),
        timing=dict(form="bounded", sounds=6),
    ))  # fmt: skip
    kinds = [k for k, _r, _s, _n in heard(world)]
    assert kinds == ["radio", "file", "microphone", "radio", "file", "microphone"]
    assert value["end"] == "sounds_heard"


def test_a_stop_takes_effect_at_the_next_boundary(world, monkeypatch):
    release, began = threading.Event(), threading.Event()
    original = world.control.listen

    def listen(source, *, operation_id):
        began.set()
        release.wait(10)
        return original(source, operation_id=operation_id)

    monkeypatch.setattr(world.control, "listen", listen)
    raw = order(timing=dict(form="open"))
    preview = world.sessions.prepare(raw)[0]
    started = world.sessions.start(raw, preview["digest"])
    assert began.wait(10)
    stopping = world.sessions.stop(started["id"])
    assert stopping["stopping"] == "at the next boundary"
    release.set()
    thread = world.sessions.live.get(started["id"], {}).get("thread")
    if thread:
        thread.join(10)
    value = world.sessions.get(started["id"])
    assert value["end"] == "stopped" and value["windows"] == 1
    assert world.control.reserved_by is None


def test_a_restart_leaves_a_session_interrupted_until_its_owner_continues_or_closes_it(
    world, monkeypatch
):
    raw = order()
    preview = world.sessions.prepare(raw)[0]
    # The process dies right after the session started, as if Khipu stopped there.
    monkeypatch.setattr(world.sessions, "_launch", lambda value: None)
    started = world.sessions.start(raw, preview["digest"])
    value = world.sessions.get(started["id"])
    value["cursor"]["file"] = 1  # the first file was heard before the restart
    value["sounds"] = 1
    world.sessions.save(value)
    world.control.reserved_by = None
    after = sessions.SessionService(world.control, clock=world.clock, free=lambda _p: 500 * 1024**3,
                                    pressure=lambda: "normal")  # fmt: skip
    found = after.get(started["id"])
    assert found["state"] == "interrupted" and found["end"] is None
    assert after.brief(started["id"])["state"] == "interrupted"
    with pytest.raises(sessions.SessionError, match="not running"):
        after.stop(started["id"])
    after.resume(started["id"])
    after.live[started["id"]]["thread"].join(20)
    done = after.get(started["id"])
    assert done["end"] == "heard_all" and done["sounds"] == 2
    assert [r for _k, r, _s, _n in heard(world)] == [done_short(after, started["id"])]
    # A second interruption can be closed instead.
    other = after.get(started["id"])
    other.update(state="interrupted", end=None)
    after.save(other)
    closed = after.close(started["id"])
    assert closed["state"] == "ended" and closed["end"] == "closed"


def done_short(service, identifier):
    return service._files(identifier)[1]["ref"]


def test_a_station_that_fails_three_times_in_a_row_is_dropped_and_the_session_says_so(
    world, monkeypatch
):
    a, _b = world.stations

    def listen(source, *, operation_id):
        raise RuntimeError("capture failed")

    monkeypatch.setattr(world.control, "listen", listen)
    value = run(world, order(sources=dict(radio=dict(stations=[a])), timing=dict(form="open")))
    assert value["end"] == "sources_failed" and value["failed"] == 3
    assert list(value["dropped"]) == ["radio:" + a]
    assert world.sessions.brief(value["id"])["failed"][0]["source"] == "radio:" + a


def test_the_preview_refuses_what_the_disk_cannot_hold_and_what_this_version_cannot_do(world):
    world.sessions.free = lambda _p: 11 * 1024**3
    with pytest.raises(sessions.SessionError) as refused:
        world.sessions.prepare(order(timing=dict(form="bounded", hours=20)))
    assert refused.value.status == 507 and refused.value.detail["floor_bytes"] == 10 * 1024**3
    world.sessions.free = lambda _p: 500 * 1024**3
    with pytest.raises(sessions.SessionError, match="admits it here"):
        world.sessions.prepare(order(recursion=dict(enabled=True, decider="local_planner")))
    with pytest.raises(sessions.SessionError, match="decider"):
        world.sessions.prepare(order(recursion=dict(enabled=True, decider="oracle")))
    with pytest.raises(sessions.SessionError, match="inputs are off for agents"):
        world.sessions.prepare(
            order(sources=dict(inputs=[dict(input="0")])), agent="agent:listener"
        )
    with pytest.raises(sessions.SessionError, match="ceiling of 24 hours"):
        world.sessions.prepare(order(timing=dict(form="bounded", hours=30)))
    with pytest.raises(sessions.SessionError, match="workspace ws_other"):
        world.sessions.prepare(order(workspace="ws_other"))
    with pytest.raises(sessions.SessionError, match="no run preset"):
        world.sessions.prepare(order(listening=dict(preset="nothing")))
    with pytest.raises(sessions.SessionError, match="timing"):
        world.sessions.prepare(order(timing=dict(form="open", hours=1)))
    preview = world.sessions.prepare(
        order(sources=dict(pools=[dict(pool="field")], radio=dict(stations=["not-a-station"])))
    )[0]
    assert (
        preview["sources"]["files"] == 2
        and preview["sources"]["cannot"][0]["source"] == "radio:not-a-station"
    )
    assert preview["decider"] == {"kind": "fixed"} and preview["digest"].startswith("sha256:")
    with pytest.raises(sessions.SessionError, match="changed since it was prepared"):
        world.sessions.start(order(title="Another"), preview["digest"])


def test_the_ceilings_are_the_owners_and_revisioned(world):
    assert world.sessions.ceilings()["session_hours"] == 24
    changed = world.sessions.set_ceilings({"session_hours": 6}, 0)
    assert changed["revision"] == 1
    with pytest.raises(sessions.SessionError, match="changed since"):
        world.sessions.set_ceilings({"session_hours": 8}, 0)
    with pytest.raises(sessions.SessionError, match="from 1 to 72"):
        world.sessions.set_ceilings({"session_hours": 100}, 1)
    with pytest.raises(sessions.SessionError, match="ceiling of 6 hours"):
        world.sessions.prepare(order(timing=dict(form="bounded", hours=7)))


def test_memory_that_stays_critical_ends_the_session_and_says_so(world):
    world.sessions.pressure = lambda: "critical"

    def wait(seconds):
        world.clock.now += seconds

    world.sessions.wait = wait
    value = run(world, order(timing=dict(form="open")))
    assert value["end"] == "memory" and value["windows"] == 0


@pytest.mark.parametrize("bound", ["time_passed", "disk", "stopped"])
def test_memory_rest_rechecks_bounds_before_another_window(world, bound):
    world.sessions.pressure = lambda: "critical"
    pauses = []

    def wait(seconds):
        pauses.append(seconds)
        world.clock.now += seconds
        world.sessions.pressure = lambda: "normal"
        if bound == "disk":
            world.sessions.free = lambda _p: 0
        if bound == "stopped":
            world.sessions.stop(next(iter(world.sessions.live)))

    world.sessions.wait = wait
    hours = 5 / 3600 if bound == "time_passed" else 1
    value = run(world, order(timing=dict(form="bounded", hours=hours)))
    assert value["end"] == bound
    assert not heard(world) and value["windows"] == 0
    assert value["rest_reason"] is None
    assert pauses == [5 if bound == "time_passed" else 30]


def test_memory_recovers_without_losing_the_pending_file(world):
    world.sessions.pressure = lambda: "critical"

    def wait(seconds):
        world.clock.now += seconds
        world.sessions.pressure = lambda: "normal"

    world.sessions.wait = wait
    value = run(
        world, order(timing=dict(form="bounded", sounds=1), hearing=dict(file=dict(mode="first")))
    )
    assert value["end"] == "sounds_heard"
    assert len(heard(world)) == value["windows"] == 1
    assert value["computer"]["memory"] == "normal"
    assert value["rest_reason"] is None


def test_the_transport_stop_reaches_a_running_session(world, monkeypatch):
    release, began = threading.Event(), threading.Event()
    original = world.control.listen

    def listen(source, *, operation_id):
        began.set()
        release.wait(10)
        return original(source, operation_id=operation_id)

    monkeypatch.setattr(world.control, "listen", listen)
    raw = order(timing=dict(form="open"))
    started = world.sessions.start(raw, world.sessions.prepare(raw)[0]["digest"])
    assert began.wait(10)
    participant = sessions._Participant(lambda: world.sessions)
    assert len(participant.workers()) == 1
    participant.transport_command("stop")
    release.set()
    thread = world.sessions.live.get(started["id"], {}).get("thread")
    if thread:
        thread.join(10)
    assert world.sessions.get(started["id"])["end"] == "stopped"
    assert participant.workers() == []


def test_the_routes_answer_through_the_application_and_its_policy(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from khipu.server import create_app

    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "ws" / "station"))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "ws" / "akousmata"))
    app = create_app(owner_urls={"oida": "http://127.0.0.1:19991"})
    http = TestClient(app, client=("127.0.0.1", 50000))
    assert http.get("/api/owner/sessions").json()["sessions"] == []
    ceilings = http.get("/api/owner/sessions/ceilings").json()
    assert ceilings["contract"] == "khipu/session-ceilings/v1" and ceilings["session_hours"] == 24
    body = dict(changes=dict(session_hours=12), expected_revision=0)
    agent = {"X-Khipu-Agent": "listener"}
    assert http.put("/api/owner/sessions/ceilings", json=body, headers=agent).status_code == 403
    assert http.put("/api/owner/sessions/ceilings", json=body).json()["session_hours"] == 12
    refused = http.post(
        "/api/owner/sessions/preview", json=dict(order=order(listening=dict(preset="x")))
    )
    assert refused.status_code == 422 and "no run preset" in refused.json()["detail"]
    assert http.get("/api/owner/sessions/ses_" + "0" * 24).status_code == 404
    assert http.get("/api/owner/sessions/nope").status_code == 422
    assert (
        http.post("/api/owner/sessions/ses_" + "0" * 24 + "/close", headers=agent).status_code
        == 403
    )
    assert http.post("/api/owner/sessions/ses_" + "0" * 24 + "/dance").status_code in {404, 400}


def test_an_arrival_heard_whole_is_held_while_heard_and_released_when_the_session_stops(
    world, monkeypatch
):
    from khipu import arrivals

    store = arrivals.store()
    reception = store.begin("delivery-key-0042", arrivals.Declared(name="take.wav"))
    reception.write(tone(150.0, fill=b"\x05\x00"))
    receipt = reception.commit()[0]
    states = []
    original = world.control.listen
    session_id = {}

    def listen(source, *, operation_id):
        states.append(store.get(receipt["id"])["state"])
        if len(states) == 2:
            world.sessions.stop(session_id["id"])
        return original(source, operation_id=operation_id)

    monkeypatch.setattr(world.control, "listen", listen)
    raw = order(sources=dict(pools=[dict(pool="remote")]), timing=dict(form="open"))
    started = world.sessions.start(raw, world.sessions.prepare(raw)[0]["digest"])
    session_id["id"] = started["id"]
    thread = world.sessions.live.get(started["id"], {}).get("thread")
    if thread:
        thread.join(20)
    value = world.sessions.get(started["id"])
    assert value["end"] == "stopped" and value["windows"] == 2
    # Held from its first window to the stop, mid-file; released when the session ended.
    assert states == ["listening", "listening"]
    assert store.get(receipt["id"])["state"] != "listening" and not store.get(receipt["id"]).get(
        "programs"
    )


def test_the_brief_answers_what_happened_since_a_mark(world):
    value = run(world, order())
    first = world.sessions.brief(value["id"])
    assert first["contract"] == "khipu/session-brief/v1" and len(first["moves"]) == 3
    assert [m["move"] for m in first["moves"]] == [1, 2, 3]
    assert first["heard"]["windows"] == 3 and first["records"] == ["akm_run"] * 3
    last = first["mark"]
    assert world.sessions.brief(value["id"], since_mark=last)["moves"] == []
    assert len(world.sessions.brief(value["id"], since_mark=1)["moves"]) == 3
    assert len(json.dumps(first)) < 16 * 1024


def test_long_worker_preserves_numbered_windows_across_the_live_tail(world, monkeypatch):
    from itertools import count

    seq = count(1)

    def listen(value, live, selection):
        i = next(seq)
        return dict(id=f"run{i}", status="complete", results=dict(record_id=f"ak_{i}"))

    monkeypatch.setattr(world.sessions, "_listen", listen)
    value = run(
        world,
        order(
            sources=dict(inputs=[dict(input="default")]), timing=dict(form="bounded", sounds=2003)
        ),
    )
    assert value["windows"] == 2003 and value["run_count"] == 2003
    assert len(value["moves"]) == len(value["runs"]) == 64
    first = world.sessions.brief(value["id"], after_move=0, limit=1)
    assert first["move_count"] == 2003 and first["move_page"]["items"][0]["run"] == "run1"
    assert first["heard"]["by_source"] == [{"source": "input:0", "windows": 2003}]
    assert first["records"][-1] == "ak_2003"
