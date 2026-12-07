"""The relay: one package per closed session, none for a private one, and no audio it forbids.

The Station's publication world (constructed receipts, fake owners, Akousmata grants and audio
releases recorded as an operator would) with listening sessions written beside it, and the
stand-in receiver listening on loopback.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

import pytest
from test_station_publication import GROUP, PRODUCER, grant_all, index, release_all, world  # noqa: F401

from khipu import relay as rl
from khipu import station_publication as pub
from khipu.relay_receiver import serve

T0 = 1_800_000_000.0
FOLDER = "folder:" + "f" * 64


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def iso(moment):
    return datetime.fromtimestamp(moment, UTC).isoformat().replace("+00:00", "Z")


def session(n, *, source=FOLDER, relay="settings", state="ended", at=T0 + 60):
    sid = "ses_" + f"{n:024x}"
    return dict(
        contract="khipu/session/v1", id=sid, title=f"SENTINEL-TITLE {n}", state=state,
        order=dict(sources=dict(pools=[dict(pool="field")]), timing=dict(form="bounded", sounds=2),
                   recursion=dict(enabled=False), listening=dict(preset="whole"), relay=relay),
        origin=dict(ingress="loopback", agent="agent:arpa"), started_at=iso(at - 30),
        ended_at=iso(at) if state == "ended" else None, ended_epoch=at if state == "ended" else None,
        end="sounds_heard" if state == "ended" else None, windows=2, sounds=2, failed=1,
        listened_seconds=40.0, runs=["run-synthetic-a", "run-synthetic-b"],
        moves=[
            dict(at=iso(at - 20), move=1, source=source, label="SENTINEL-LABEL", window=0.0,
                 run="run-synthetic-a", status="complete", record="akm_synthetic_a"),
            dict(at=iso(at - 10), move=2, source="radio:station-x", label="x", window=0.0,
                 run="run-synthetic-b", status="failed", record=None),
        ],
    )  # fmt: skip


def write_sessions(workspace, values, reports=()):
    path = workspace / "station" / "control" / "sessions.sqlite3"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, updated TEXT, payload TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, session TEXT, payload TEXT)"
    )
    for value in values:
        db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?)",
                   (value["id"], value["ended_at"] or value["started_at"], json.dumps(value)))  # fmt: skip
    for report in reports:
        db.execute("INSERT OR REPLACE INTO reports VALUES (?,?,?)",
                   (report["id"], report["session"], json.dumps(report)))  # fmt: skip
    db.commit()
    db.close()


def report(sid, state="final", authors=None):
    return dict(
        contract="khipu/session-report/v1", id="rep_first", session=sid, state=state,
        authors=authors or [{"kind": "agent", "label": "arpa"}], title="What the folder said",
        text="SENTINEL-REPORT the long tone held.", cites=["akm_synthetic_a"], revision=2,
        written_at=iso(T0 + 70), basis=dict(preset="whole", decider="fixed"), sha256="a" * 64,
    )  # fmt: skip


@pytest.fixture
def relay(world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("khipu.pools.folder_rule", lambda ref: "audio")
    receiver = serve(tmp_path / "received")
    clock = Clock()
    service = rl.RelayService(
        tmp_path / "relay", world["workspace"], lambda: world["service"], clock=clock,
        producer=lambda: PRODUCER, token=lambda name: "SENTINEL-TOKEN",
    )  # fmt: skip
    address = f"http://127.0.0.1:{receiver.server_address[1]}/sessions"
    yield dict(world=world, service=service, clock=clock, address=address, receiver=receiver,
               received=tmp_path / "received")  # fmt: skip
    receiver.shutdown()


def turn_on(r, **changes):
    settings = r["service"].settings
    return settings.update(
        dict(enabled=True, address=r["address"], reviewer_group=GROUP, **changes),
        settings.read()["revision"],
    )


def authorize(r, sid):
    """The grant and the audio release an operator records for what a session names."""
    w = r["world"]
    store = index(w)
    w["service"].projector.tick()
    grant_all(store, ["akm_synthetic_a"])
    shape = rl.Shape(r["service"].settings.read(), json.loads(json.dumps(session(1))))
    review = pub.prepare(w["service"], "session:" + sid, reviewer_group=GROUP, shape=shape)
    release_all(w, review["review"])


def packages(r, sid):
    place = r["received"] / sid
    return (
        sorted(p for p in place.glob("part-*/*") if (p / "receipt.json").is_file())
        if place.exists()
        else []
    )


def test_one_package_per_closed_session_none_for_a_private_one(relay):
    r = relay
    turn_on(r)
    handed, private, radio, open_ = (session(1), session(2, relay="private"),
                                     session(3, source="radio:station-y"), session(4, state="listening"))  # fmt: skip
    write_sessions(r["world"]["workspace"], [handed, private, radio, open_], [report(handed["id"])])
    authorize(r, handed["id"])
    tried = r["service"].tick()
    states = {v["session"]: v["state"] for v in r["service"].state()["handoffs"]}
    assert states == {handed["id"]: "handed", private["id"]: "private", radio["id"]: "handed"}, [
        t["reason"] for t in tried
    ]
    assert len(packages(r, handed["id"])) == 1 and len(packages(r, radio["id"])) == 1
    assert packages(r, private["id"]) == [] and packages(r, open_["id"]) == []
    # The handed package is the session's editorial publication, under its own decision.
    (place,) = packages(r, handed["id"])
    sent = json.loads((place / "request.json").read_text())
    assert sent["contract"] == "khipu/relay/v1" and sent["part"] == {"index": 0, "final": True}
    manifest = sent["manifest"]
    assert manifest["session"]["key"] == "session:" + handed["id"]
    assert manifest["decision"]["scope"]["session"] == "session:" + handed["id"]
    decision = json.loads(
        next((r["service"].root / "decisions").glob(handed["id"] + "-*")).read_text()
    )
    assert decision["state"] == "approved" and "Relay settings revision 1" in decision["basis"]
    assert sent["authorization_sent"] is False  # no credential set, none sent
    # The folder's sound travelled under its release; the station's never did.
    audio = json.loads((place / "audio.json").read_text())
    assert [i["state"] for i in audio["items"]].count("included") == 1
    assert list((place / "audio").iterdir())
    (radio_place,) = packages(r, radio["id"])
    radio_audio = json.loads((radio_place / "audio.json").read_text())
    assert radio_audio["items"] and all(i["state"] == "not_included" for i in radio_audio["items"])
    # The record's input came from a station; the fixture's generated sound is no session's.
    assert {i["reason"] for i in radio_audio["items"]} == {
        "a station's audio never leaves this computer",
        "a generated sound: a listening session hands none",
    }
    assert not (radio_place / "audio").exists()
    # The final report and the moves travelled; a file's label and the session's title did not.
    timeline = (place / "timeline.json").read_text()
    kinds = [e["kind"] for e in json.loads(timeline)["events"]]
    assert {"session.started", "session.move", "session.reported", "session.ended"} <= set(kinds)
    content = json.loads((place / "content.json").read_text())["items"]
    shared = {i["ref"]["kind"]: i for i in content}
    assert shared["session_report"]["state"] == "shared"
    assert "SENTINEL-REPORT" in shared["session_report"]["text"]
    assert shared["session_title"]["state"] == "not_shared"
    assert {i["state"] for i in content if i["ref"]["kind"] in {"run_source", "sound_title"}} == {
        "not_shared"
    }
    everything = "".join(p.read_text() for p in place.glob("*.json"))
    assert "SENTINEL-LABEL" not in everything and "SENTINEL-TITLE" not in everything
    assert (
        "station-y" in (radio_place / "timeline.json").read_text()
    )  # a station is named by its id
    # Once: another tick hands nothing again.
    assert r["service"].tick() == []
    assert len(packages(r, handed["id"])) == 1


def test_the_relay_settings_narrow_what_is_handed(relay):
    r = relay
    turn_on(r, hand=dict(accounts=False, reports=False, moves=False, chains=False))
    value = session(5)
    write_sessions(r["world"]["workspace"], [value], [report(value["id"])])
    authorize(r, value["id"])
    r["service"].tick()
    (place,) = packages(r, value["id"])
    kinds = {e["kind"] for e in json.loads((place / "timeline.json").read_text())["events"]}
    assert kinds == {"session.started", "session.reported", "session.ended"}
    content = json.loads((place / "content.json").read_text())["items"]
    assert {i["ref"]["kind"]: i["state"] for i in content}["session_report"] == "not_shared"


def test_a_persons_report_follows_the_persons_notes_switch(relay):
    r = relay
    turn_on(r, hand=dict(persons_notes=False))
    value = session(6)
    write_sessions(
        r["world"]["workspace"], [value], [report(value["id"], authors=[{"kind": "person"}])]
    )
    authorize(r, value["id"])
    r["service"].tick()
    (place,) = packages(r, value["id"])
    content = json.loads((place / "content.json").read_text())["items"]
    item = next(i for i in content if i["ref"]["kind"] == "session_report")
    assert item["state"] == "not_shared" and "SENTINEL-REPORT" not in json.dumps(content)


def test_no_receiver_waits_tries_again_then_fails_and_can_be_handed_by_hand(relay):
    r = relay
    turn_on(r)
    settings = r["service"].settings
    settings.update(dict(address="http://127.0.0.1:9/sessions"), settings.read()["revision"])
    value = session(7)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    (first,) = r["service"].tick()
    assert first["state"] == "pending" and first["reason"] == "The receiver is not there"
    assert first["next_epoch"] == T0 + rl.FIRST_PAUSE
    assert r["service"].tick() == []  # not due yet
    r["clock"].now += rl.FIRST_PAUSE
    (second,) = r["service"].tick()
    assert second["attempts"] == 2 and second["next_epoch"] == r["clock"].now + 2 * rl.FIRST_PAUSE
    assert r["service"].state()["receiver"]["answered"] is False
    r["clock"].now = T0 + rl.GIVE_UP_SECONDS + 1
    (last,) = r["service"].tick()
    assert last["state"] == "failed"
    # The owner points the relay at the receiver and hands it by hand.
    settings.update(dict(address=r["address"]), settings.read()["revision"])
    again = r["service"].hand_again(value["id"])
    assert again["state"] == "pending" and again["earlier"][0]["state"] == "failed"
    (done,) = r["service"].tick()
    assert done["state"] == "handed" and len(packages(r, value["id"])) == 1, done["reason"]
    with pytest.raises(rl.RelayError, match="already handed"):
        r["service"].hand_again(value["id"])


def test_a_lost_answer_is_asked_again_with_the_same_key(relay):
    r = relay
    turn_on(r)
    value = session(8)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    real, calls = r["service"].send, []

    def lossy(method, url, data, headers):
        answer = real(method, url, data, headers)
        calls.append(method)
        if isinstance(answer, dict) and answer.get("receipt") and calls.count("POST") == 2:
            raise rl.RelayError(503, "The receiver is not there")
        return answer

    r["service"].send = lossy
    (first,) = r["service"].tick()
    assert first["state"] == "pending"
    r["clock"].now += rl.FIRST_PAUSE
    r["service"].send = real
    (second,) = r["service"].tick()
    assert second["state"] == "handed" and second["key"] == first["key"]
    assert len(packages(r, value["id"])) == 1


def test_sessions_closed_before_the_relay_was_on_are_not_handed_by_themselves(relay):
    r = relay
    early = session(9, at=T0 - 600)
    write_sessions(r["world"]["workspace"], [early])
    turn_on(r)
    assert r["service"].tick() == [] and r["service"].state()["handoffs"] == []
    authorize(r, early["id"])
    r["service"].hand_again(early["id"])
    (done,) = r["service"].tick()
    assert done["state"] == "handed"


def test_a_credential_is_a_keychain_reference_and_is_sent_as_a_bearer(relay):
    r = relay
    turn_on(r, credential={"keychain": "khipu-relay"})
    value = session(10)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    r["service"].tick()
    (place,) = packages(r, value["id"])
    assert json.loads((place / "request.json").read_text())["authorization_sent"] is True
    assert "SENTINEL-TOKEN" not in (r["service"].root / "settings.json").read_text()


def test_a_receiver_that_could_not_weave_is_shown_handed_not_woven(relay):
    """Khipu's part is done once the receiver has the bytes; when its weave failed, the answer
    says so, and the relay keeps it beside the receipt for the owner to read."""
    r = relay
    turn_on(r)
    value = session(11)
    written = dict(report(value["id"]), text="See https://example.org/notes for the rest.")
    write_sessions(r["world"]["workspace"], [value], [written])
    authorize(r, value["id"])
    real = r["service"].send
    refused = "AdapterError: not a verified editorial publication"

    def loom(method, url, data, headers):
        answer = real(method, url, data, headers)
        if isinstance(answer, dict) and answer.get("receipt"):
            answer = dict(answer, woven=False, reason=refused)
        return answer

    r["service"].send = loom
    (done,) = r["service"].tick()
    assert done["state"] == "handed" and done["receipt"].startswith("rcpt_")
    assert done["woven"] is False and done["weave_reason"] == refused
    (shown,) = r["service"].state()["handoffs"]
    assert shown["woven"] is False and shown["weave_reason"] == refused
    # The report travelled as written; what the receiver does with its text is the receiver's.
    (place,) = packages(r, value["id"])
    content = json.loads((place / "content.json").read_text())["items"]
    assert "https://example.org/notes" in json.dumps(content)


def test_a_receiver_that_says_nothing_of_weaving_leaves_it_unknown(relay):
    r = relay
    turn_on(r)
    value = session(12)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    (done,) = r["service"].tick()
    assert done["state"] == "handed" and done["woven"] is None and done["weave_reason"] is None


def test_the_owners_hand_during_an_attempt_is_not_undone_by_it(relay):
    r = relay
    turn_on(r)
    settings = r["service"].settings
    settings.update(dict(address="http://127.0.0.1:9/sessions"), settings.read()["revision"])
    value = session(13)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    real = r["service"].send

    def slow_and_absent(method, url, data, headers):
        # While this attempt waits on a receiver that is not there, the owner points the relay
        # at the right one and hands the session again.
        settings.update(dict(address=r["address"]), settings.read()["revision"])
        r["service"].hand_again(value["id"])
        r["service"].send = real
        raise rl.RelayError(503, "The receiver is not there")

    r["service"].send = slow_and_absent
    (first,) = r["service"].tick()
    assert first["state"] == "pending" and first["reason"] is None
    assert first["settings"]["address"] == r["address"] and first["next_epoch"] == r["clock"].now
    (done,) = r["service"].tick()
    assert done["state"] == "handed", done["reason"]


def test_a_session_closed_within_the_second_the_relay_was_turned_on_is_noticed(relay):
    """`updated` is compared as a time: "…:00.5Z" is after "…:00Z" though it sorts before it."""
    r = relay
    turn_on(r)
    assert r["service"].settings.read()["enabled_at"] == iso(T0)
    value = session(14, at=T0 + 0.5)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    (done,) = r["service"].tick()
    assert done["session"] == value["id"] and done["state"] == "handed"
    # The next notice reads from just before the newest session seen, not from the start.
    assert r["service"].cursor == (iso(T0), T0)
    later = session(15, at=T0 + 600)
    r["clock"].now = T0 + 600
    write_sessions(r["world"]["workspace"], [later])
    authorize(r, later["id"])
    assert [v["session"] for v in r["service"].tick()] == [later["id"]]
    assert r["service"].cursor == (iso(T0), T0 + 540)


def test_a_file_over_the_relays_limit_is_not_sent(relay, monkeypatch):
    r = relay
    turn_on(r)
    monkeypatch.setattr(rl, "BLOB_BYTES", 16)
    value = session(16)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    (first,) = r["service"].tick()
    assert first["state"] == "pending" and "over the relay's limit" in first["reason"]
    assert not list((r["received"] / "blobs").iterdir())


def test_the_stand_in_asks_again_for_a_short_blob_and_refuses_a_browser(relay):
    import hashlib
    import urllib.error
    import urllib.request

    r = relay
    turn_on(r)
    value = session(17)
    write_sessions(r["world"]["workspace"], [value])
    authorize(r, value["id"])
    real, cut = r["service"].send, []

    def interrupted(method, url, data, headers):
        if method == "PUT" and not cut:
            # A write cut short leaves a short file under the blob's name.
            sha = url.rsplit("/", 1)[1]
            (r["received"] / "blobs" / sha).write_bytes(data[:-1])
            cut.append(sha)
            raise rl.RelayError(503, "The receiver is not there")
        return real(method, url, data, headers)

    r["service"].send = interrupted
    (first,) = r["service"].tick()
    assert first["state"] == "pending"
    r["clock"].now += rl.FIRST_PAUSE
    (done,) = r["service"].tick()
    assert done["state"] == "handed", done["reason"]
    blob = r["received"] / "blobs" / cut[0]
    assert hashlib.sha256(blob.read_bytes()).hexdigest() == cut[0]
    assert not list((r["received"] / "blobs").glob(".*.part"))
    for headers, code in (({"Origin": "https://example.org", "Content-Type": "application/json"}, 403),
                          ({"Content-Type": "text/plain"}, 415)):  # fmt: skip
        request = urllib.request.Request(r["address"], data=b"{}", method="POST", headers=headers)
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=10)
        assert refused.value.code == code


def test_the_settings_refuse_what_the_relay_never_does(tmp_path):
    settings = rl.RelaySettings(tmp_path)
    value = settings.read()
    assert value["enabled"] is False and value["hand"]["audio"]["radio"] == "never"
    for changes, why in (
        (dict(enabled=True), "address before"),
        (dict(address="http://example.org:5320/sessions"), "only to this computer"),
        (dict(address="https://127.0.0.1:5320/sessions"), "only to this computer"),
        (dict(address="http://127.0.0.1/sessions"), "a port and a path"),
        (dict(address="http://127.0.0.1:5320/"), "a port and a path"),
        (dict(address="http://u:p@127.0.0.1:5320/x"), "no user"),
        (dict(hand=dict(audio=dict(radio="as_folder"))), "never leaves"),
        (dict(hand=dict(audio=dict(pools="always"))), "hand.audio.pools"),
        (dict(credential={"value": "secret"}), "never a value"),
        (dict(live=dict(allowed=True)), "once, when it closes"),
        (dict(long_sessions=dict(part_every_minutes=5)), "15 to 1440"),
        (dict(site="anything"), "Unknown relay setting"),
    ):
        with pytest.raises(rl.RelayError, match=why):
            settings.update(changes, 0)
    with pytest.raises(rl.RelayError, match="changed since"):
        settings.update(dict(address="http://127.0.0.1:5320/sessions"), 3)
    saved = settings.update(dict(address="http://localhost:5320/sessions/", enabled=True), 0)
    assert saved["address"] == "http://localhost:5320/sessions" and saved["enabled_at"]
    assert (tmp_path / "settings.json").stat().st_mode & 0o777 == 0o600


def test_the_routes_are_the_owners(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from khipu.operation_policy import operation_for
    from khipu.server import create_app

    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "ws" / "station"))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "ws" / "akousmata"))
    http = TestClient(
        create_app(owner_urls={"oida": "http://127.0.0.1:19991"}), client=("127.0.0.1", 50000)
    )
    value = http.get("/api/owner/relay").json()
    assert value["contract"] == "khipu/relay-state/v1" and value["handoffs"] == []
    change = dict(changes=dict(address="http://127.0.0.1:5320/sessions"), expected_revision=0)
    assert (
        http.put(
            "/api/owner/relay/settings", json=change, headers={"X-Khipu-Agent": "arpa"}
        ).status_code
        == 403
    )
    assert http.put("/api/owner/relay/settings", json=change).status_code == 200
    assert http.post("/api/owner/relay/sessions/ses_" + "0" * 24 + "/hand").status_code == 409
    assert operation_for("PUT", "/api/owner/relay/settings").local_only
    assert operation_for("GET", "/api/owner/relay").effect == "read"


def test_a_folders_rule_is_read_from_its_pool(tmp_path, monkeypatch):
    import test_sessions

    from khipu import pools

    root = tmp_path / "sounds"
    (root / "a").mkdir(parents=True)
    (root / "a" / "x.wav").write_bytes(test_sessions.tone(1.0))
    monkeypatch.setenv("KHIPU_FOLDER_ROOTS", str(root))
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    pool = pools.save_pool("pa", pools.PoolChanges(name="P", folders=[
        pools.FolderChange(path=str(root / "a"), log_audio="audio")]), 0)  # fmt: skip
    pools.read_folder("pa", pool["folders"][0]["id"])
    (row,) = pools.files("pa")["files"]
    assert pools.folder_rule(row["ref"]) == "audio"
    pools.save_pool("pa", pools.PoolChanges(name="P", folders=[
        pools.FolderChange(path=str(root / "a"), log_audio="accounts_only")]), 1)  # fmt: skip
    assert pools.folder_rule(row["ref"]) == "accounts_only"
    assert pools.folder_rule("folder:" + "0" * 64) == "nothing"
    assert pools.folder_rule("arrival:x") == "nothing"


def test_the_station_lists_a_listening_session_and_reads_its_timeline(relay):
    from khipu import station_projection as sp
    from khipu.station_feed import load_receipts

    r = relay
    value = session(11)
    write_sessions(r["world"]["workspace"], [value], [report(value["id"], state="draft")])
    receipts = load_receipts(r["world"]["workspace"], [])
    rows = {row["key"]: row for row in sp.sessions(receipts)["sessions"]}
    row = rows["session:" + value["id"]]
    assert row["kind"] == "session" and row["status"] == "ended" and row["members"] == {"runs": 2}
    timeline = sp.timeline(receipts, "session:" + value["id"])
    kinds = [e["kind"] for e in timeline["events"]]
    # A draft report is not the Station's to show.
    assert "session.reported" not in kinds and kinds.count("session.move") == 2
    started = next(e for e in timeline["events"] if e["kind"] == "session.started")
    assert started["facts"]["ordered_by"] == "agent" and started["facts"]["pools"] == 1
    moves = [e["facts"] for e in timeline["events"] if e["kind"] == "session.move"]
    assert [m["source_kind"] for m in moves] == ["file", "radio"]
    assert moves[1]["station"] == "station-x" and "station" not in moves[0]
    # The runs that heard its windows are in it, as they are for a program.
    assert any(
        (e.get("refs") or {}).get("run") == "run-synthetic-a"
        for e in timeline["events"]
        if not e["kind"].startswith("session.")
    )
