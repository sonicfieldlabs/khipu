"""A loop that can be a session: its own bound, loops chained under one run memory, a station
that fails cooled, and a run memory that reads the store back after a refused write."""

import time

import pytest
from fastapi import HTTPException
from test_circuit import STATIONS, radio_world

from khipu.circuit import RunMemory, StationRules, live_windows, radio_candidates


def long_world(tmp_path, actions, *, steps, **circuit):
    runner, source, calls, heard, puts, policy = radio_world(tmp_path, actions, **circuit)
    policy["rules"].update(max_steps=steps, loop=True)
    policy["decision"]["limits"]["max_steps"] = min(64, steps)
    policy["boundaries"].update(max_operations=200, time_seconds=600)
    original = runner.call

    def call(owner, path, payload=None, **kwargs):
        # The store answers what it holds: a loop that continues a session reads its memory.
        if (
            owner == "akousmata"
            and path.startswith("/api/runs/")
            and not path.endswith("/memory")
            and puts
        ):
            return {"memory": puts[-1]["memory"]}
        return original(owner, path, payload, **kwargs)

    runner.call = call
    return runner, source, calls, heard, puts, policy


def test_a_loop_is_bounded_by_its_policy_not_by_twelve(tmp_path):
    runner, source, calls, heard, puts, policy = long_world(tmp_path, ["fragment"] * 30, steps=20)
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    assert len(heard) == 20, "twenty steps, where the loop used to stop at twelve"
    assert result["circuit"]["step_bound_reached"] is True
    assert result["circuit"]["memory"]["windows"] == 21


def test_a_session_is_a_chain_of_loops_under_one_run_memory(tmp_path):
    runner, source, calls, heard, puts, policy = long_world(
        tmp_path, ["fragment", "station_0"] * 40, steps=8, session_windows=30
    )
    result = runner.follow_session("akm_1", source, policy=policy, budget_scope_id="ses_fixture")
    session = result["session"]
    assert session["id"] == "ses_fixture" and session["windows"] == 30
    assert session["ended_by"] == "the session heard its 30 windows"
    assert len(session["chains"]) == 4, "8 steps a loop: 1 + 8, + 8, + 8, + 5 windows"
    assert len(heard) == 29, "the first window was heard before the session's loops"
    # One memory for all of them: every write builds on the one before, across the loops.
    assert [p["expected_revision"] for p in puts] == [None, *range(1, 30)]
    assert puts[-1]["memory"]["totals"]["windows"] == 30
    assert {p["memory"]["session_id"] for p in puts} == {"ses_fixture"}
    # No chain grows with the session.
    chains = [runner.get(identifier) for identifier in session["chains"]]
    assert [len(c["moves"]) for c in chains] == [8, 8, 8, 5]
    assert chains[1]["record_ids"][0] == chains[0]["record_id"], (
        "each loop starts where the last ended"
    )
    assert all(c["status"] == "complete" for c in chains)


def test_a_session_counts_the_windows_heard_anew_not_every_listening():
    # As a real circuit left it: five windows, four of them heard again once.
    totals = {"windows": 9, "steps": 8, "moves": {"relisten_same": 4, "switch_source": 4}}
    assert live_windows({"totals": totals}) == 5
    totals = {
        "windows": 12,
        "steps": 11,
        "moves": {"new_fragment": 2, "switch_source": 3, "relisten_same": 4, "sound": 2},
    }
    assert live_windows({"totals": totals}) == 6
    assert live_windows({"totals": {"windows": 1, "steps": 0, "moves": {}}}) == 1
    assert live_windows(None) == 0


def test_a_session_ends_when_a_loop_ends_for_a_reason_of_its_own(tmp_path):
    runner, source, calls, heard, puts, policy = long_world(
        tmp_path, ["fragment", "fragment", "stop"], steps=8, session_windows=100
    )
    result = runner.follow_session("akm_1", source, policy=policy, budget_scope_id="ses_stop")
    assert len(heard) == 2 and len(result["session"]["chains"]) == 1
    assert result["session"]["windows"] == 3
    assert result["session"]["ended_by"] == "a loop ended by its own decision"


def test_without_a_session_the_run_is_one_loop_as_before(tmp_path):
    runner, source, calls, heard, puts, policy = long_world(tmp_path, ["fragment"] * 30, steps=5)
    result = runner.follow_session("akm_1", source, policy=policy)
    assert "session" not in result and len(heard) == 5


def test_two_hundred_windows_take_the_same_time_and_room_each(tmp_path):
    """The plan's acceptance for a session: constant time and memory per window, on stubs."""
    runner, source, calls, heard, puts, policy = long_world(
        tmp_path,
        ["fragment", "station_0", "fragment", "station_1"] * 60,
        steps=12,
        session_windows=200,
    )
    marks = []
    original = runner.listen

    def listen(selection, **kw):
        marks.append(time.perf_counter())
        return original(selection, **kw)

    runner.listen = listen
    result = runner.follow_session("akm_1", source, policy=policy, budget_scope_id="ses_200")
    assert result["session"]["windows"] == 200 and len(heard) == 199
    gaps = [b - a for a, b in zip(marks, marks[1:], strict=False)]
    first, last = sorted(gaps[:50]), sorted(gaps[-50:])
    # Medians, so one slow write does not decide it; a chain that grew with the session would
    # make the last windows several times slower than the first (each save rewrites its chain).
    assert last[25] < 3 * first[25] + 0.005, (first[25], last[25])
    chains = [runner.get(identifier) for identifier in result["session"]["chains"]]
    assert max(len(c["moves"]) for c in chains) <= 12
    import json

    sizes = [len(json.dumps(c)) for c in chains]
    assert max(sizes[1:]) < 1.5 * sizes[1], "a later chain is no larger than an early one"
    assert len(json.dumps(puts[-1]["memory"])) < 2 * len(json.dumps(puts[40]["memory"])), (
        "nor is the memory"
    )


def test_a_station_that_fails_is_cooled_and_the_circuit_moves_on(tmp_path):
    runner, source, calls, heard, puts, policy = long_world(
        tmp_path, ["station_0", "station_0", "station_0", "fragment", "stop"], steps=10, cooldown=4
    )
    original = runner.listen
    failed = []

    def listen(selection, **kw):
        if selection.ref == "somafm_dronezone":
            failed.append(selection.ref)
            raise HTTPException(503, "Radio capture or listening failed")
        return original(selection, **kw)

    runner.listen = listen
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    moves = result["moves"]
    assert (
        moves[0]["status"] == "failed"
        and moves[0]["station_cooled"]["source_key"] == "somafm_dronezone"
    )
    assert failed == ["somafm_dronezone"], "cooled after one failure, so it was not offered again"
    routing = [p for _, path, p in calls if path.endswith("/routing/jobs")]
    offered_after = [c["arguments"].get("source_key") for c in routing[1]["context"]["candidates"]]
    assert "somafm_dronezone" not in offered_after and "somafm" in offered_after
    assert routing[1]["context"]["circuit"]["source_key"] == "somafm", (
        "the circuit is back at its station"
    )
    assert [h.ref for h, _ in heard] and all(h.ref != "somafm_dronezone" for h, _ in heard)
    assert [m["status"] for m in moves[1:]] == ["complete"] * (len(moves) - 1)
    failure = result["circuit"]["station_failures"][0]
    assert failure["cooled_until_window"] == 1 + 4 and failure["failures_in_a_row"] == 1
    assert result["circuit"]["memory"]["windows"] == 1 + len(heard), (
        "a failed capture is not a window"
    )


def test_failures_in_a_row_end_the_loop(tmp_path):
    runner, source, calls, heard, puts, policy = long_world(
        tmp_path,
        ["station_0", "station_0", "station_0", "station_0"],
        steps=10,
        max_failures=3,
        cooldown=1,
    )

    def listen(selection, **kw):
        raise HTTPException(502, "Bad gateway from the station")

    runner.listen = listen
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "failed" and "Bad gateway" in result["error"]
    assert len(result["circuit"]["station_failures"]) == 3
    assert [m["status"] for m in result["moves"]] == ["failed"] * 3
    assert len({f["source_key"] for f in result["circuit"]["station_failures"]}) == 3, (
        "a different station each time"
    )


def test_a_stop_or_a_deadline_is_not_an_outage(tmp_path):
    runner, source, calls, heard, puts, policy = long_world(
        tmp_path, ["station_0", "fragment"], steps=10
    )

    def listen(selection, **kw):
        raise HTTPException(
            409, "operation deadline reached during the radio capture or its listening"
        )

    runner.listen = listen
    result = runner.follow("akm_1", source, policy=policy)
    assert (
        result["status"] in {"failed", "needs_review"}
        and "station_failures" not in result["circuit"]
    )


def test_cooled_stations_are_not_candidates():
    rules = StationRules(enabled=True, stations=STATIONS)
    offered = radio_candidates(None, "somafm", rules, cooled={"somafm_dronezone"})
    assert [c["arguments"]["source_key"] for c in offered] == [
        "somafm",
        "somafm_defcon",
        "station_d",
    ]
    offered = radio_candidates(None, "somafm", rules, cooled={"somafm"})
    assert (
        "somafm" not in [c["arguments"]["source_key"] for c in offered]
        and offered[0]["id"] == "station_0"
    )


# The run memory after a write whose answer was lost (the store's compare-and-set).


class Store:
    """Akousmata's run memory, as far as the compare-and-set goes."""

    def __init__(self):
        self.memory, self.lose_next_answer, self.down = None, False, False
        self.puts = []

    def call(self, owner, path, payload=None, **kwargs):
        assert owner == "akousmata"
        if self.down:
            raise HTTPException(503, "Akousmata is not answering")
        if kwargs.get("method") == "PUT":
            self.puts.append(payload["expected_revision"])
            current = None if self.memory is None else self.memory["revision"]
            if current != payload["expected_revision"]:
                raise HTTPException(
                    409, f"run memory is at revision {current}, not {payload['expected_revision']}"
                )
            self.memory = payload["memory"]
            if self.lose_next_answer:
                self.lose_next_answer = False
                raise HTTPException(504, "the answer was lost")
            return {"revision": self.memory["revision"]}
        if self.memory is None:
            raise HTTPException(404, "run not found")
        return {"memory": self.memory}


def fold(memory, key="station_a"):
    return memory.fold(source_key=key, akousma_id=None, circuit=None, modes=["basic"])


def test_a_write_stored_without_its_answer_is_recognised(tmp_path):
    store = Store()
    memory = RunMemory(store.call, "ses_lost")
    fold(memory)
    assert not memory.unsynced and memory.synced_revision == 1
    store.lose_next_answer = True
    fold(memory)
    assert store.memory["revision"] == 2
    assert not memory.unsynced and memory.synced_revision == 2, "read back: the write had landed"
    fold(memory)
    assert not memory.unsynced and store.memory["revision"] == 3
    assert store.puts == [None, 1, 2], "no write was refused afterwards"


def test_a_store_found_ahead_is_built_on(tmp_path):
    store = Store()
    memory = RunMemory(store.call, "ses_ahead")
    fold(memory)
    # The store took revision 2 while this memory still believed 1 (an answer lost, and the read
    # back failed too).
    store.lose_next_answer = True
    original = memory._stored_revision
    memory._stored_revision = lambda: (False, None)
    fold(memory)
    assert memory.unsynced and memory.synced_revision == 1 and store.memory["revision"] == 2
    memory._stored_revision = original
    fold(memory)
    assert not memory.unsynced and store.memory["revision"] == 3, (
        "the next write read the store and built on it"
    )
    assert store.puts == [None, 1, 1, 2]


def test_an_unreachable_store_leaves_the_memory_unsynced_and_folding(tmp_path):
    store = Store()
    memory = RunMemory(store.call, "ses_down")
    fold(memory)
    store.down = True
    fold(memory)
    fold(memory)
    assert (
        memory.unsynced and memory.memory["totals"]["windows"] == 3 and memory.synced_revision == 1
    )
    store.down = False
    fold(memory)
    assert not memory.unsynced and store.memory["totals"]["windows"] == 4


@pytest.mark.parametrize(
    "field, value", [("max_failures", 0), ("session_windows", 5001), ("session_hours", 73)]
)
def test_the_new_rules_are_bounded(field, value):
    with pytest.raises(ValueError):
        StationRules(enabled=True, **{field: value})


# Choosing: novelty, daylight, how often a move was made, and what an account came to.


def heard_memory(**sources):
    base = dict(
        windows=0, last_window=0, dwell=0, repeated=0, declined=0, last_route=None, modes={}
    )
    return {
        "totals": {"windows": max([s.get("last_window", 0) for s in sources.values()] or [0])},
        "sources": {key: {**base, **value} for key, value in sources.items()},
        "current_source": None,
    }


def test_novelty_prefers_the_station_that_may_still_say_something_new():
    from khipu.circuit import order_stations

    rules = StationRules(enabled=True, stations=["a", "b", "c", "d"], pattern="novelty", cooldown=0)
    memory = heard_memory(
        a=dict(windows=4, last_window=4, repeated=3, last_route={"confidence": "high"}),
        b=dict(windows=4, last_window=8, repeated=0, last_route={"confidence": "high"}),
        c=dict(windows=4, last_window=12, repeated=0, last_route={"confidence": "low"}),
    )
    assert order_stations(memory, rules.stations, None, rules) == ["d", "c", "b", "a"], (
        "never heard, then unsure, then varied and sure, and last the one that repeats"
    )


def test_daylight_prefers_stations_where_it_is_day():
    from datetime import UTC, datetime

    from khipu.circuit import in_daylight, order_stations, station_zones

    rules = StationRules(
        enabled=True,
        stations=["tokyo", "paris", "new_york", "unknown"],
        pattern="daylight",
        cooldown=0,
    )
    zones = {
        "tokyo": "Asia/Tokyo",
        "paris": "Europe/Paris",
        "new_york": "America/New_York",
        "unknown": None,
    }
    noon_utc = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)  # 21:00 Tokyo, 13:00 Paris, 07:00 New York
    assert order_stations(None, rules.stations, None, rules, at=noon_utc, zones=zones) == [
        "paris",
        "new_york",
        "unknown",
        "tokyo",
    ]
    midnight_utc = datetime(
        2026, 11, 13, 0, 0, tzinfo=UTC
    )  # 09:00 Tokyo, 01:00 Paris, 19:00 New York
    assert (
        order_stations(None, rules.stations, None, rules, at=midnight_utc, zones=zones)[0]
        == "tokyo"
    )
    assert in_daylight("Not/AZone") is None and in_daylight(None) is None
    assert station_zones(["locustream_1010", "wnyc", "nowhere"]) == {
        "locustream_1010": "America/New_York",
        "wnyc": None,
        "nowhere": None,
    }


def test_the_run_counts_how_often_each_offered_move_was_made():
    from khipu.circuit import used_counts

    memory = heard_memory(
        a=dict(windows=5, modes={"basic": 5, "music": 2}),
        b=dict(windows=2, modes={"basic": 2, "musical-aesthetic-listening": 1}),
    )
    offered = [
        {"id": "relisten_route_1", "action": "relisten", "arguments": {"route_preset": "music"}},
        {
            "id": "relisten_mode_0",
            "action": "relisten",
            "arguments": {"route_preset": "basic", "listening_mode": "musical-aesthetic-listening"},
        },
        {"id": "relisten_route_2", "action": "relisten", "arguments": {"route_preset": "field"}},
        {
            "id": "fragment",
            "action": "switch_source",
            "arguments": {"source_key": "a", "source_kind": "radio"},
        },
        {
            "id": "station_0",
            "action": "switch_source",
            "arguments": {"source_key": "c", "source_kind": "radio"},
        },
        {
            "id": "generate_music",
            "action": "generate",
            "arguments": {"generation_purpose": "music"},
        },
        {"id": "stop", "action": "stop", "arguments": {}},
    ]
    assert used_counts(memory, offered, {"music": 1}) == {
        "relisten_route_1": 2,
        "relisten_mode_0": 1,
        "fragment": 5,
        "generate_music": 1,
    }


def test_the_decider_is_told_the_counts_only_by_an_owner_that_takes_them(tmp_path):
    for takes in (False, True):
        runner, source, calls, heard, puts, policy = long_world(
            tmp_path / str(takes), ["fragment", "fragment"], steps=4
        )
        original = runner.call

        def call(owner, path, payload=None, *, original=original, takes=takes, **kwargs):
            if owner == "oida" and path == "/listening/options":
                return {
                    "route_presets": [{"id": "basic", "enabled_by_default": True}],
                    "controls": {"modes": []},
                    "models": [],
                    **({"circuit_context": ["used"]} if takes else {}),
                }
            return original(owner, path, payload, **kwargs)

        runner.call = call
        runner.follow("akm_1", source, policy=policy)
        contexts = [
            p["context"]["circuit"] for _, path, p in calls if path.endswith("/routing/jobs")
        ]
        if takes:
            assert contexts[1]["used"] == {"fragment": 2} and contexts[2]["used"] == {"fragment": 3}
        else:
            assert all("used" not in context for context in contexts)


def test_a_declined_account_and_a_repeated_one_are_told_to_the_next_decision(tmp_path):
    from khipu.circuit import account_state

    def answer(text, *, declined=False):
        event = {
            "aggregate": {"short_summary": text},
            "claim_summary": {
                "undetermined": [{"statement": "Caption failed the sanity check."}]
                if declined
                else []
            },
        }
        return {"result": {"result": {"listening_event": event}}}

    assert account_state(answer("A  steady Hum."))[0] == account_state(answer("a steady hum."))[0]
    assert account_state(answer("x", declined=True))[1] is True and account_state({}) == (
        None,
        False,
    )

    runner, source, calls, heard, puts, policy = long_world(tmp_path, ["fragment"] * 4, steps=4)
    accounts = [
        answer("A steady hum."),
        answer("A steady hum."),
        answer("Read from the signal.", declined=True),
        answer("Birds."),
    ]

    def listen(selection, **kw):
        heard.append((selection, None))
        inner = accounts[len(heard) - 1]["result"]["result"]
        # A radio acquisition wraps the gateway's answer once more.
        return {"result": {"result": {"akousma_id": f"akm_{len(heard) + 1}", **inner}}}

    runner.listen = listen
    runner.follow("akm_1", source, policy=policy)
    contexts = [p["context"]["circuit"] for _, path, p in calls if path.endswith("/routing/jobs")]
    assert [(c["repeated"], c["declined"]) for c in contexts] == [
        (False, False),
        (False, False),
        (True, False),
        (False, True),
    ]
    station = puts[-1]["memory"]["sources"]["somafm"]
    assert station["repeated"] == 1 and station["declined"] == 1


def test_a_sessions_new_windows_are_heard_as_its_first_one_was_in_every_loop(tmp_path):
    """14 November 2026: a session's later loops start from the source the last loop ended on.
    When that was a re-listening through another preset, every new window of the loop was heard
    with it (44 of 81 windows of an hour). A new window is heard as the session began."""
    runner, source, calls, heard, puts, policy = long_world(tmp_path, ["fragment"] * 8, steps=4)
    left_on = source.model_copy(
        update={"route_preset": "signal", "listening_mode": "signal-inspection-listening"}
    )
    # A loop on its own starts from its source, as before.
    runner.follow("akm_1", left_on, policy=policy)
    assert {h.route_preset for h, _ in heard} == {"signal"}
    heard.clear()
    # A loop of a session is told how the session began.
    runner.follow("akm_1", left_on, policy=policy, opening=source.model_dump())
    assert {h.route_preset for h, _ in heard} == {"basic"} and {
        h.listening_mode for h, _ in heard
    } == {None}

    runner, source, calls, heard, puts, policy = long_world(
        tmp_path / "session", ["fragment", "station_0"] * 20, steps=4, session_windows=12
    )
    follow = runner.follow

    def ends_on_a_relistening(*args, **kwargs):
        view = follow(*args, **kwargs)
        # As a loop that ended on a re-listening leaves it.
        view["current_source"] = {
            **(view.get("current_source") or view["source"]),
            "route_preset": "music",
        }
        return view

    runner.follow = ends_on_a_relistening
    result = runner.follow_session("akm_1", source, policy=policy, budget_scope_id="ses_opening")
    assert len(result["session"]["chains"]) >= 3
    assert {h.route_preset for h, _ in heard} == {"basic"}, (
        "no new window took the last re-listening's preset"
    )
