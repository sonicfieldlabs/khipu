"""Pools: named folders a session may hear, the pool remote, and how long arrivals are kept."""

import io
import json
import wave
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from khipu import arrivals, listening, pools
from khipu.server import create_app

ORIGINS = {
    "oida": "http://127.0.0.1:19991",
    "germ": "http://127.0.0.1:19992",
    "akousmata": "http://127.0.0.1:19993",
}


def tone(seconds=1.0, rate=8000, fill=b"\x01\x00") -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(fill * int(rate * seconds))
    return buffer.getvalue()


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = tmp_path / "sounds"
    for folder, names in (("field", ("rain.wav", "wind.wav")), ("street", ("bus.wav",))):
        (root / folder).mkdir(parents=True)
        for index, name in enumerate(names):
            (root / folder / name).write_bytes(tone(1.0 + index, fill=bytes([index + 1, 0])))
    (root / "elsewhere").mkdir()
    monkeypatch.setenv("KHIPU_FOLDER_ROOTS", str(root))
    monkeypatch.setenv("KHIPU_ARRIVALS_ROOT", str(tmp_path / "operator" / "arrivals"))
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "ws" / "station"))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "ws" / "akousmata"))
    monkeypatch.setenv("KHIPU_WORKSPACE_ID", "ws_fixture")
    app = create_app(owner_urls=ORIGINS)
    http = TestClient(app, client=("127.0.0.1", 50000))
    app.state.transport().command("resume")
    return SimpleNamespace(root=root, http=http, app=app, tmp=tmp_path)


def save(http, identifier, revision, **changes):
    return http.put(
        f"/api/owner/pools/{identifier}",
        json=dict(changes=changes, expected_revision=revision),
    )


def test_a_pool_of_two_folders_and_the_remote_send_are_listed_read_again_and_heard(
    world, monkeypatch
):
    http, root = world.http, world.root
    made = save(
        http, "field-and-street", 0, name="Field and street",
        folders=[dict(path=str(root / "field")),
                 dict(path=str(root / "street"), log_audio="nothing")],
    )  # fmt: skip
    assert made.status_code == 200, made.text
    pool = made.json()
    assert pool["contract"] == "khipu/pool/v1" and pool["revision"] == 1
    assert [f["log_audio"] for f in pool["folders"]] == ["accounts_only", "nothing"]
    assert all(f["read_at"] is None and f["files"] == 0 for f in pool["folders"])
    for folder in pool["folders"]:
        read = http.post(f"/api/owner/pools/field-and-street/folders/{folder['id']}/read")
        assert read.status_code == 200, read.text
    listed = http.get("/api/owner/pools").json()["pools"]
    assert [p["id"] for p in listed] == ["remote", "field-and-street"]
    mine = listed[1]
    assert [(f["files"], f["skipped"]) for f in mine["folders"]] == [(2, 0), (1, 0)]
    assert mine["folders"][0]["seconds"] == pytest.approx(3.0, abs=0.01)
    found = http.get("/api/owner/pools/field-and-street/files").json()
    assert [f["name"] for f in found["files"]] == ["rain.wav", "wind.wav", "bus.wav"]
    assert found["total"] == 3 and found["next_cursor"] is None
    assert all(f["ref"].startswith("folder:") and f["heard"]["times"] == 0 for f in found["files"])
    one = http.get(
        "/api/owner/pools/field-and-street/files",
        params=dict(folder=mine["folders"][1]["id"]),
    ).json()
    assert [f["name"] for f in one["files"]] == ["bus.wav"]
    paged = http.get("/api/owner/pools/field-and-street/files", params=dict(limit=2)).json()
    assert len(paged["files"]) == 2 and paged["next_cursor"] == 2

    # The phone's send is in the pool remote, with the store's meter and its retention.
    sent = http.post(
        "/api/owner/arrivals", content=tone(2.0, fill=b"\x09\x00"),
        headers={"Idempotency-Key": "delivery-key-0001"},
    )  # fmt: skip
    assert sent.status_code == 201, sent.text
    remote = http.get("/api/owner/pools").json()["pools"][0]
    assert remote["builtin"] and remote["files"] == 1
    assert remote["store"]["bytes_used"] == sent.json()["size_bytes"]
    assert remote["retention"]["mode"] == "until_removed"
    remote_files = http.get("/api/owner/pools/remote/files").json()["files"]
    assert [f["ref"] for f in remote_files] == ["arrival:" + sent.json()["id"]]
    assert remote_files[0]["duration"] == pytest.approx(2.0, abs=0.01)

    # Heard: a file of the pool listened to through Khipu's own listening, on a stub Oída.
    def owner(origin, path, **kwargs):
        if path == "/listening/options":
            return dict(
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=[])],
                controls=dict(modes=[]),
            )
        return dict(status="listened", memory=dict(akousma_id="akm_pool_1"))

    monkeypatch.setattr(listening, "owner_request", owner)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    rain = found["files"][0]["ref"]
    router.execute_selection(listening.Selection(kind="file", ref=rain, label="rain", seconds=1.0))
    again = http.get("/api/owner/pools/field-and-street/files").json()["files"][0]
    assert again["heard"]["times"] == 1 and again["heard"]["last_at"]
    pools.note_heard("arrival:" + sent.json()["id"], "akm_pool_2")
    assert http.get("/api/owner/pools/remote/files").json()["files"][0]["heard"]["times"] == 1

    # Read again after a file left the folder: the pool follows the folder, the index keeps it.
    (root / "field" / "wind.wav").unlink()
    http.post(f"/api/owner/pools/field-and-street/folders/{mine['folders'][0]['id']}/read")
    names = [f["name"] for f in http.get("/api/owner/pools/field-and-street/files").json()["files"]]
    assert names == ["rain.wav", "bus.wav"]
    assert http.get("/api/owner/pools").json()["pools"][1]["folders"][0]["files"] == 1


def test_a_pool_is_the_owners_to_change_and_refuses_what_is_outside_or_stale(world):
    http, root = world.http, world.root
    assert save(http, "field", 0, folders=[dict(path=str(root / "field"))]).status_code == 200
    stale = save(http, "field", 0, name="Again")
    assert stale.status_code == 409
    outside = save(http, "other", 0, folders=[dict(path=str(world.tmp))])
    assert outside.status_code == 422 and "allowed sound root" in outside.json()["detail"]
    twice = save(http, "twice", 0, folders=[dict(path=str(root / "field"))] * 2)
    assert twice.status_code == 422
    assert save(http, "Bad Id", 0, name="x").status_code == 422
    assert save(http, "remote", 0, name="x").status_code == 409
    agent = {"X-Khipu-Agent": "listener"}
    assert http.put(
        "/api/owner/pools/field", json=dict(changes=dict(name="x"), expected_revision=1),
        headers=agent,
    ).status_code == 403  # fmt: skip
    assert http.get("/api/owner/pools", headers=agent).status_code == 200
    folder = http.get("/api/owner/pools").json()["pools"][1]["folders"][0]["id"]
    assert (
        http.post(f"/api/owner/pools/field/folders/{folder}/read", headers=agent).status_code == 403
    )
    assert http.delete("/api/owner/pools/field", headers=agent).status_code == 403
    assert http.delete("/api/owner/pools/remote").status_code == 409
    assert http.delete("/api/owner/pools/field").status_code == 200
    assert [p["id"] for p in http.get("/api/owner/pools").json()["pools"]] == ["remote"]
    assert http.get("/api/owner/pools/field/files").status_code == 404


def test_a_disabled_folder_and_its_rule_for_the_log_are_kept_with_the_pool(world):
    http, root = world.http, world.root
    first = save(http, "street", 0, folders=[dict(path=str(root / "street"))]).json()
    folder = first["folders"][0]["id"]
    http.post(f"/api/owner/pools/street/folders/{folder}/read")
    second = save(
        http,
        "street",
        1,
        folders=[dict(path=str(root / "street"), enabled=False, log_audio="audio")],
    ).json()
    item = second["folders"][0]
    # Changing a folder's switches keeps what its last read found.
    assert item["enabled"] is False and item["log_audio"] == "audio" and item["files"] == 1
    listed = http.get("/api/owner/pools/street/files").json()["files"]
    assert listed[0]["enabled"] is False


def test_arrivals_are_kept_until_removed_unless_the_owner_sets_days(world):
    clock = SimpleNamespace(now=1_800_000_000.0)
    store = arrivals.ArrivalStore(world.tmp / "kept", clock=lambda: clock.now)
    assert store.retention() == dict(
        contract="khipu/arrival-retention/v1", revision=0, mode="until_removed", days=14
    )
    reception = store.begin("delivery-key-0009", arrivals.Declared())
    reception.write(tone())
    receipt = reception.commit()[0]
    shown = store.get(receipt["id"])
    assert shown["kept"] == "until_removed" and "retain_until" not in shown
    clock.now += 365 * 86400
    store.sweep(force=True)
    assert store.get(receipt["id"])["bytes"] == "present"
    with pytest.raises(arrivals.ArrivalError, match="changed"):
        store.set_retention({"mode": "after_last_listening"}, 5)
    with pytest.raises(arrivals.ArrivalError, match="days"):
        store.set_retention({"mode": "after_last_listening", "days": 0}, 0)
    # Days after the last listening (or the delivery): a year later, the bytes go at once.
    value = store.set_retention({"mode": "after_last_listening", "days": 3}, 0)
    assert value["revision"] == 1 and value["mode"] == "after_last_listening"
    removed = store.get(receipt["id"])
    assert removed["bytes"] == "removed" and removed["removal_reason"] == "retention"


def test_retention_is_read_and_set_by_its_route_and_never_by_an_agent(world):
    http = world.http
    read = http.get("/api/owner/arrivals/retention")
    assert read.status_code == 200 and read.json()["mode"] == "until_removed"
    body = dict(changes=dict(mode="after_last_listening", days=30), expected_revision=0)
    assert (
        http.put(
            "/api/owner/arrivals/retention", json=body, headers={"X-Khipu-Agent": "listener"}
        ).status_code
        == 403
    )
    done = http.put("/api/owner/arrivals/retention", json=body)
    assert done.status_code == 200 and done.json()["days"] == 30
    assert http.put("/api/owner/arrivals/retention", json=body).status_code == 409
    assert http.put("/api/owner/arrivals/retention", content=b"[]").status_code == 422
    listing = http.get("/api/owner/arrivals").json()
    assert listing["store"]["retention"]["days"] == 30
    assert json.loads(json.dumps(listing))  # the listing stays plain JSON
