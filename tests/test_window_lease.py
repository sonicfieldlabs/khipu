"""A leased window: a circuit hears the same live window again, and the lease ends with a receipt."""

from datetime import UTC, datetime, timedelta

import pytest
from test_circuit import radio_world

from khipu.listening import WINDOW_LEASE
from khipu.source_inputs import lease_refusal


def leasing_world(tmp_path, actions, *, lease=True):
    """`radio_world` with an Oída that holds each new window it is asked to hold."""
    runner, source, calls, heard, puts, policy = radio_world(tmp_path, actions)
    policy["rules"].update(relisten="gaps", max_relistens=2, max_steps=6, loop=True)
    policy["decision"]["allowed_actions"] = ["stop", "switch_source", "relisten"]
    heard.clear()
    released = []

    def listen(selection, **kw):
        intent = WINDOW_LEASE.get()
        heard.append((selection, intent))
        number = len(heard) + 1
        answer = dict(result={"akousma_id": f"akm_{number}"})
        if intent and intent.get("seconds"):
            answer["window_lease"] = (
                {
                    "status": "leased",
                    "id": f"wl_{number:024x}",
                    "sha256": f"{number:064x}",
                    "expires_at": (
                        datetime.now(UTC) + timedelta(seconds=intent["seconds"])
                    ).isoformat(),
                }
                if lease
                else {
                    "status": "not_requested",
                    "reason": "the terms do not allow temporary recording",
                }
            )
        return answer

    runner.listen = listen
    original = runner.call

    def call(owner, path, payload=None, **kwargs):
        if owner == "oida" and path.startswith("/sources/window-leases/"):
            assert kwargs.get("method") == "DELETE"
            identifier, _, reason = path.rsplit("/", 1)[1].partition("?reason=")
            released.append(identifier)
            return {
                "id": identifier,
                "sha256": f"{int(identifier[3:], 16):064x}",
                "status": "released",
                "deleted_at": "2026-11-13T12:00:00+00:00",
                "audio_deleted": True,
                "reason": reason.replace("%20", " "),
            }
        if owner == "germ" and path.startswith("/workspace/library/by-memory/"):
            return {"items": []}
        if owner == "oida" and path == "/listening/options":
            return {
                "route_presets": [
                    {"id": "basic", "enabled_by_default": True},
                    {"id": "music", "enabled_by_default": True},
                ],
                "controls": {"modes": []},
                "models": [],
            }
        return original(owner, path, payload, **kwargs)

    runner.call = call
    return runner, source, calls, heard, policy, released


def test_a_held_window_is_heard_again_twice_and_released_at_the_next_window(tmp_path):
    runner, source, calls, heard, policy, released = leasing_world(
        tmp_path, ["fragment", "relisten_route_1", "relisten_route_0", "station_0"]
    )
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result

    intents = [intent for _, intent in heard]
    assert set(intents[0]) == {"seconds"} and 30 <= intents[0]["seconds"] <= 1800
    held = {"id": f"wl_{2:024x}", "sha256": f"{2:064x}"}
    assert intents[1] == held and intents[2] == held, "both re-listenings name the same held window"
    assert set(intents[3]) == {"seconds"}

    first, focused, corrective, moved = (selection for selection, _ in heard)
    assert (
        first.kind == focused.kind == corrective.kind == "radio"
        and first.ref == focused.ref == corrective.ref
    )
    assert focused.expected_source_sha256 == held["sha256"] == corrective.expected_source_sha256
    assert (focused.route_preset, corrective.route_preset) == ("music", "basic")
    assert moved.ref != first.ref and moved.expected_source_sha256 is None

    moves = result["moves"]
    assert [m["action"] for m in moves] == [
        "switch_source",
        "relisten",
        "relisten",
        "switch_source",
    ]
    assert moves[1]["window_lease"] == held and moves[2]["window_lease"] == held
    receipts = result["circuit"]["lease_receipts"]
    assert [r["status"] for r in receipts] == ["released", "released"]
    assert receipts[0]["id"] == held["id"] and receipts[0]["audio_deleted"] is True
    assert receipts[0]["record_ids"] == ["akm_2", "akm_3", "akm_4"]
    assert receipts[0]["reason"] == "the circuit moved to a new window"
    assert moves[3]["lease_released"] == receipts[0], (
        "the move that ends a lease carries its receipt"
    )
    assert receipts[1]["reason"] == "the circuit ended" and receipts[1]["record_ids"] == ["akm_5"]
    assert released == [held["id"], f"wl_{5:024x}"]
    assert "lease" not in result["circuit"], "no window is held when the circuit has ended"
    assert len(result["comparisons"]) == 2

    # The first window was heard before the loop and never held, so it was not offered again.
    assert result["circuit"]["not_offered"][0]["record_id"] == "akm_1"
    routing = [p for _, path, p in calls if path.endswith("/routing/jobs")]
    assert not any(c["action"] == "relisten" for c in routing[0]["context"]["candidates"])
    assert any(c["action"] == "relisten" for c in routing[1]["context"]["candidates"])


def test_the_runs_first_window_can_be_held_too(tmp_path):
    runner, source, calls, heard, policy, released = leasing_world(tmp_path, ["relisten"])
    lease = {
        "status": "leased",
        "id": "wl_" + "a" * 24,
        "sha256": "b" * 64,
        "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
    result = runner.follow("akm_1", source, policy=policy, window_lease=lease)
    assert result["status"] == "complete", result
    assert heard[0][1] == {"id": lease["id"], "sha256": lease["sha256"]}
    assert released == [lease["id"]]
    assert result["circuit"]["lease_receipts"][0]["record_ids"] == ["akm_1", "akm_2"]


def test_without_a_lease_a_live_window_is_not_heard_again(tmp_path):
    runner, source, calls, heard, policy, released = leasing_world(
        tmp_path, ["fragment", "relisten"], lease=False
    )
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] == "complete", result
    assert [m["action"] for m in result["moves"]] == ["switch_source"], (
        "no re-listening was offered"
    )
    assert result["circuit"]["not_leased"] == [
        {"record_id": "akm_2", "reason": "the terms do not allow temporary recording"}
    ]
    assert not released and "lease_receipts" not in result["circuit"]


def test_an_expired_lease_is_not_offered(tmp_path):
    runner, source, calls, heard, policy, released = leasing_world(tmp_path, ["relisten"])
    lease = {
        "status": "leased",
        "id": "wl_" + "c" * 24,
        "sha256": "d" * 64,
        "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
    }
    result = runner.follow("akm_1", source, policy=policy, window_lease=lease)
    assert result["status"] == "complete" and not heard
    assert released == [lease["id"]], "the loop still ends it, and Oída answers what it did"


def test_a_stopped_circuit_releases_what_it_holds(tmp_path):
    runner, source, calls, heard, policy, released = leasing_world(
        tmp_path, ["fragment", "relisten"]
    )
    original = runner.listen

    def listen(selection, **kw):
        if len(heard) == 1:
            raise RuntimeError("the owner failed during the re-listening")
        return original(selection, **kw)

    runner.listen = listen
    result = runner.follow("akm_1", source, policy=policy)
    assert result["status"] in {"needs_review", "failed"}
    assert released == [f"wl_{2:024x}"]
    assert result["circuit"]["lease_receipts"][0]["reason"] == "the circuit stopped"


@pytest.mark.parametrize(
    "ref, capture, words",
    [
        ("locustream_1010", {"lease": {"max_seconds": 1800}}, None),
        ("locustream_1010", {}, "declares no lease"),
        ("wnyc", {"lease": {"max_seconds": 1800}}, "have not been read"),
        ("kexp", {"lease": {"max_seconds": 1800}}, "do not allow temporary recording"),
        ("no_such_station", {"lease": {"max_seconds": 1800}}, "not in the source registry"),
    ],
)
def test_a_lease_needs_the_registrys_terms_and_oidas_source(ref, capture, words):
    reason = lease_refusal(ref, capture)
    assert (reason is None) if words is None else (words in reason)


# The listening itself: what Khipu sends Oída for a window it wants held, or holds already.


@pytest.fixture
def owner(monkeypatch):
    import json

    from khipu import listening

    calls = []
    capture = {
        "id": "locustream_1010",
        "consent": "granted",
        "consent_ref": "fixture",
        "retention": "temp_only",
        "max_seconds": 30.0,
        "lease": {"max_seconds": 600, "audience": "local"},
    }
    unchecked = {
        "id": "dublab",
        "consent": "granted",
        "consent_ref": "fixture",
        "retention": "temp_only",
        "max_seconds": 30.0,
        "lease": {"max_seconds": 600, "audience": "local"},
    }

    def send(origin, path, **kw):
        body = json.loads(kw["data"]) if kw.get("data") else None
        calls.append((path, body))
        if path == "/listening/options":
            return dict(
                models=[dict(id="instruct", available=True)],
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=["caption"])],
                controls=dict(modes=[]),
            )
        if path == "/sources/capture":
            return dict(sources=[capture, unchecked])
        if path.endswith("/listen"):
            lease = (
                {
                    "status": "leased",
                    "id": "wl_" + "e" * 24,
                    "sha256": "f" * 64,
                    "expires_at": "2026-11-13T12:30:00+00:00",
                }
                if (body or {}).get("lease_seconds")
                else None
            )
            return dict(
                receipt=dict(status="complete", **({"window_lease": lease} if lease else {})),
                result=dict(akousma_id="akm_9"),
            )
        return {}

    monkeypatch.setattr(listening, "owner_request", send)
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    return router.execute_selection, calls


def selection(ref):
    from khipu.listening import Selection

    return Selection(
        kind="radio",
        ref=ref,
        label=ref,
        model_id="instruct",
        route_preset="basic",
        retain_library_audio=False,
    )


@pytest.mark.usefixtures("station_transport_store")
def test_khipu_asks_for_a_lease_only_where_the_registry_allows_it(owner):
    execute, calls = owner
    token = WINDOW_LEASE.set({"seconds": 900.0})
    try:
        held = execute(selection("locustream_1010"), operation_id="lease-test-1")
        refused = execute(selection("dublab"), operation_id="lease-test-2")
    finally:
        WINDOW_LEASE.reset(token)
    sent = [body for path, body in calls if path.endswith("/listen")]
    assert sent[0]["lease_seconds"] == 600.0, "bounded by what Oída's source allows"
    assert held["window_lease"]["status"] == "leased"
    assert "lease_seconds" not in sent[1], "terms not read: no window is held"
    assert refused["window_lease"]["status"] == "not_requested"
    assert "have not been read" in refused["window_lease"]["reason"]
    # Without the circuit's request nothing is asked.
    plain = execute(selection("locustream_1010"), operation_id="lease-test-3")
    assert "lease_seconds" not in [b for p, b in calls if p.endswith("/listen")][-1]
    assert "window_lease" not in plain


@pytest.mark.usefixtures("station_transport_store")
def test_a_held_window_is_listened_to_by_its_lease_and_digest(owner):
    execute, calls = owner
    token = WINDOW_LEASE.set({"id": "wl_" + "e" * 24, "sha256": "f" * 64})
    try:
        chosen = selection("locustream_1010").model_copy(update={"focus_question": "What repeats?"})
        execute(chosen, operation_id="lease-test-4")
    finally:
        WINDOW_LEASE.reset(token)
    path, body = [(p, b) for p, b in calls if p.endswith("/listen")][-1]
    assert path == "/sources/window-leases/wl_" + "e" * 24 + "/listen"
    assert body["sha256"] == "f" * 64 and body["acquisition_id"] == "lease-test-4"
    assert body["focus_question"] == "What repeats?" and body["remember"] is True
    assert "seconds" not in body and "retain_library_audio" not in body


# The workspace's capture manifest: where Oída learns which stations may be held.


def generate(tmp_path, *flags):
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / "scripts" / "generate_capture_manifest.py"
    return subprocess.run(
        [sys.executable, str(script), "--workspace-oida", str(tmp_path), *flags],
        capture_output=True,
        text=True,
    )


def test_the_manifest_declares_a_lease_only_where_the_terms_allow_recording(tmp_path):
    import json

    assert generate(tmp_path).returncode == 0
    plain = json.loads((tmp_path / "capture-sources.json").read_text())["sources"]
    assert not any("lease" in entry for entry in plain), (
        "without --leases an older Oída still loads it"
    )

    result = generate(tmp_path, "--leases")
    assert result.returncode == 0, result.stderr
    sources = {
        e["id"]: e for e in json.loads((tmp_path / "capture-sources.json").read_text())["sources"]
    }
    leased = {identifier for identifier, entry in sources.items() if "lease" in entry}
    from test_source_registry import ADMITTED

    assert leased == set(ADMITTED)
    lease = sources["locustream_1010"]["lease"]
    assert (
        lease["max_seconds"] == 1800
        and "2026-11-13" in lease["basis"]
        and len(lease["basis"]) <= 1024
    )
    assert "wnyc" in sources and "kexp" not in sources and "somafm" not in sources
    # The registry dates its reading of the terms; that is not a probe of the stream.
    assert (
        sources["locustream_1010"]["apparatus"]["sampled_format_basis"]
        == "declared bound; stream not probed"
    )


def test_a_radio_whose_terms_now_refuse_capture_leaves_the_manifest(tmp_path):
    import json

    kept = {
        "id": "somafm",
        "adapter": "radio",
        "input": "https://ice5.somafm.com/groovesalad-128-mp3",
        "sample_rate": 48000,
        "channels": 2,
        "max_seconds": 30.0,
        "producer_id": "somafm",
        "consent": "granted",
        "consent_ref": "an earlier attestation",
        "network_policy": "public_radio",
        "retention": "research_sample",
        "research": {"attestation": "earlier", "ttl_seconds": 3600},
    }
    (tmp_path / "capture-sources.json").write_text(
        json.dumps({"contract": "oida/capture-sources/v1", "sources": [kept]})
    )
    result = generate(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "removed somafm" in result.stderr and "permission" in result.stderr
    sources = json.loads((tmp_path / "capture-sources.json").read_text())["sources"]
    assert "somafm" not in {entry["id"] for entry in sources}


def session_of_short_loops(tmp_path, actions, **circuit):
    runner, source, calls, heard, policy, released = leasing_world(tmp_path, actions)
    policy["rules"].update(max_steps=3)
    policy["decision"]["limits"]["max_steps"] = 3
    policy["circuit"].update(session_windows=20, **circuit)
    original, memories = runner.call, []

    def call(owner, path, payload=None, **kwargs):
        if owner == "akousmata" and path.startswith("/api/runs/"):
            if path.endswith("/memory"):
                memories.append(payload["memory"])
            elif memories:
                return {"memory": memories[-1]}
        return original(owner, path, payload, **kwargs)

    runner.call = call
    return runner, source, heard, policy, released


def test_the_window_a_loop_ends_on_stays_held_for_the_sessions_next_loop(tmp_path):
    """14 November 2026: a loop released what it held as it ended, so the window it had just
    heard at its step bound could not be heard again by the session's next loop, which took a
    new fragment instead: a third of an hour's windows were heard once."""
    runner, source, heard, policy, released = session_of_short_loops(
        tmp_path, ["fragment", "relisten", "station_0", "relisten", "fragment", "relisten", "stop"]
    )
    result = runner.follow_session("akm_1", source, policy=policy, budget_scope_id="ses_lease")
    chains = [runner.get(identifier) for identifier in result["session"]["chains"]]
    assert [c["status"] for c in chains] == ["complete"] * 3
    # The second loop's first move hears again the window the first loop ended on, by its lease.
    fourth = {"id": f"wl_{4:024x}", "sha256": f"{4:064x}"}
    assert heard[3][1] == fourth and heard[3][0].expected_source_sha256 == fourth["sha256"]
    assert chains[1]["moves"][0]["action"] == "relisten"
    assert chains[0]["circuit"]["lease_handed_on"]["id"] == fourth["id"]
    assert "lease" not in chains[0]["circuit"]
    # Every lease ends once, each with its receipt, and none is left when the session ends.
    assert released == [f"wl_{2:024x}", fourth["id"], f"wl_{6:024x}"]
    receipts = [r for c in chains for r in c["circuit"].get("lease_receipts", [])]
    assert [r["id"] for r in receipts] == released and all(
        r["status"] == "released" for r in receipts
    )
    assert receipts[1]["record_ids"] == ["akm_4", "akm_5"], "held across the two loops"
    assert "lease" not in chains[-1]["circuit"] and "lease_handed_on" not in chains[-1]["circuit"]


def test_a_window_handed_on_is_released_when_the_session_ends_there(tmp_path, monkeypatch):
    runner, source, heard, policy, released = session_of_short_loops(
        tmp_path, ["fragment", "relisten", "station_0"], session_hours=0.05
    )
    import khipu.situated as situated

    real = situated.time.monotonic
    follow = runner.follow

    def later(*args, **kwargs):
        view = follow(*args, **kwargs)
        monkeypatch.setattr(situated.time, "monotonic", lambda: real() + 3600)
        return view

    runner.follow = later
    result = runner.follow_session("akm_1", source, policy=policy, budget_scope_id="ses_hours")
    assert "hours passed" in result["session"]["ended_by"]
    assert released == [f"wl_{2:024x}", f"wl_{4:024x}"]
    last = runner.get(result["session"]["chains"][-1])
    assert last["circuit"]["lease_receipts"][-1]["reason"] == "the session ended"
    assert "lease_handed_on" not in last["circuit"] and "lease_handed_on" not in result["circuit"]
