"""Arrivals: delivered audio, its receipt, and what a listening of it may carry."""

import asyncio
import base64
import hashlib
import io
import json
import wave
from types import SimpleNamespace

import pytest
from conftest import options
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu import arrivals, listening
from khipu.control import Start
from khipu.server import create_app

ORIGINS = {
    "oida": "http://127.0.0.1:19991",
    "germ": "http://127.0.0.1:19992",
    "akousmata": "http://127.0.0.1:19993",
}
TAILNET = "https://fixture.example.ts.net"
KEY = "delivery-key-0001"
# Fictional values a declared sheet could carry. None may leave the arrival store.
SENTINELS = dict(
    device_label="SENTINEL-DEVICE-kestrel",
    note="SENTINEL-NOTE the gate by the river at dusk",
    place="SENTINEL-PLACE north bank",
)


def tone(seconds=1.0, rate=8000, fill=b"\x01\x00") -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(fill * int(rate * seconds))
    return buffer.getvalue()


def sheet(**values) -> str:
    raw = json.dumps(values, ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def full_sheet() -> dict:
    return dict(
        name="field take.wav",
        device_label=SENTINELS["device_label"],
        captured_at="2026-11-22T09:15:00-05:00",
        original_format=dict(container="wav", codec="pcm_s16le", sample_rate=48000, channels=1),
        microphone=dict(
            requested=dict(echo_cancellation=False, noise_suppression=False),
            granted=dict(echo_cancellation=False, noise_suppression=True, sample_rate=48000),
        ),
        note=SENTINELS["note"],
        location=dict(lat=6.2518, lon=-75.5636, label=SENTINELS["place"], source="manual"),
    )


@pytest.fixture
def root(tmp_path, monkeypatch):
    path = tmp_path / "operator" / "arrivals"
    monkeypatch.setenv("KHIPU_ARRIVALS_ROOT", str(path))
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "ws" / "station"))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "ws" / "akousmata"))
    monkeypatch.setenv("KHIPU_WORKSPACE_ID", "ws_fixture")
    return path


@pytest.fixture
def desk(root):
    app = create_app(owner_urls=ORIGINS, tailnet_origins=(TAILNET,))
    return app, TestClient(app, client=("127.0.0.1", 50000))


def deliver(http, body, key=KEY, **headers):
    return http.post(
        "/api/owner/arrivals", content=body, headers={"Idempotency-Key": key, **headers}
    )


def put(store, body, key=KEY, **declared):
    reception = store.begin(key, arrivals.Declared(**declared))
    reception.write(body)
    return reception.commit()[0]


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_a_delivery_becomes_a_receipt_with_what_was_measured_and_what_was_declared(desk, root):
    _, http = desk
    body = tone(2.0)
    response = deliver(http, body, **{"X-Khipu-Arrival": sheet(**full_sheet())})
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert receipt["contract"] == "khipu/arrival/v1" and receipt["state"] == "received"
    assert receipt["sha256"] == hashlib.sha256(body).hexdigest()
    assert receipt["size_bytes"] == len(body) and receipt["bytes"] == "present"
    assert receipt["measured"] == dict(
        duration_seconds=2.0, duration_basis="container", sample_rate=8000, channels=1,
        container="wav", codec="pcm_s16le",
    )  # fmt: skip
    declared = receipt["declared"]
    assert declared["basis"] == "declared by the sending device; not measured by Khipu"
    assert declared["original_format"]["sample_rate"] == 48000
    assert declared["microphone"]["granted"]["noise_suppression"] is True
    assert receipt["name"] == "field take.wav" and "name" not in declared
    assert receipt["ingress"] == "loopback" and receipt["delivered_by"] == "operator"
    listed = http.get("/api/owner/arrivals").json()
    assert [a["id"] for a in listed["arrivals"]] == [receipt["id"]]
    assert listed["store"]["bytes_used"] == len(body)
    assert http.get(f"/api/owner/arrivals/{receipt['id']}").json() == listed["arrivals"][0]
    assert http.get(f"/api/owner/arrivals/by-key/{KEY}").json()["id"] == receipt["id"]
    assert http.get("/api/owner/arrivals/by-key/" + "z" * 20).status_code == 404
    # Nothing an owner route answers names a place on disk.
    assert str(root) not in json.dumps(listed) and "/" not in receipt["name"]


def test_a_delivery_through_the_tailnet_says_so_and_needs_the_same_origin(desk):
    _, http = desk
    headers = {"host": "fixture.example.ts.net", "origin": TAILNET}
    response = deliver(http, tone(), **headers)
    assert response.status_code == 201 and response.json()["ingress"] == "tailnet"
    elsewhere = {"host": "fixture.example.ts.net", "origin": "https://other.example.ts.net"}
    assert deliver(http, tone(), key="another-key-00002", **elsewhere).status_code == 403


def test_what_is_not_audio_is_refused_and_nothing_of_it_remains(desk, root):
    _, http = desk
    response = deliver(http, b"<html>not a sound</html>" * 50)
    assert response.status_code == 415
    assert deliver(http, b"").status_code == 400
    assert files(root) == ["index.sqlite3"]
    assert http.get("/api/owner/arrivals").json()["arrivals"] == []
    # The refused key was not consumed: the same sender may deliver the right file with it.
    assert deliver(http, tone()).status_code == 201


def test_a_list_that_points_at_other_files_is_refused_even_when_they_are_audio(tmp_path):
    # ffprobe follows a concat list to the files it names; such a delivery is not audio.
    (tmp_path / "beside.wav").write_bytes(tone())
    listing = tmp_path / "delivery.part"
    listing.write_text("ffconcat version 1.0\nfile beside.wav\nduration 1\n")
    with pytest.raises(arrivals.ArrivalError) as refused:
        arrivals.measure(listing)
    assert refused.value.status == 415
    assert arrivals.measure(tmp_path / "beside.wav")["container"] == "wav"


def test_a_digest_that_does_not_match_refuses_the_delivery(desk, root):
    _, http = desk
    body = tone()
    wrong = deliver(http, body, **{"X-Khipu-Arrival-Sha256": "0" * 64})
    assert wrong.status_code == 422 and files(root) == ["index.sqlite3"]
    assert deliver(http, body, **{"X-Khipu-Arrival-Sha256": "nonsense"}).status_code == 422
    right = deliver(http, body, **{"X-Khipu-Arrival-Sha256": hashlib.sha256(body).hexdigest()})
    assert right.status_code == 201


@pytest.mark.parametrize(
    "headers,status",
    [
        ({"Idempotency-Key": "short"}, 422),
        ({}, 422),
        ({"Idempotency-Key": KEY, "X-Khipu-Arrival": "***"}, 422),
        ({"Idempotency-Key": KEY, "X-Khipu-Arrival": sheet(unknown="field")}, 422),
        ({"Idempotency-Key": KEY, "X-Khipu-Arrival": sheet(captured_at="yesterday")}, 422),
        ({"Idempotency-Key": KEY, "X-Khipu-Arrival": sheet(location=dict(lat=91, lon=0))}, 422),
        ({"Idempotency-Key": KEY, "X-Khipu-Arrival": sheet(note="n" * 1001)}, 422),
        ({"Idempotency-Key": KEY, "X-Khipu-Arrival": sheet(note="ñ" * 900, name="x" * 240)}, 201),
        ({"Idempotency-Key": KEY, "X-Khipu-Arrival": "A" * 6000}, 413),
    ],
)
def test_the_key_and_the_declared_sheet_are_validated_before_anything_is_kept(
    desk, root, headers, status
):
    _, http = desk
    response = http.post("/api/owner/arrivals", content=tone(), headers=headers)
    assert response.status_code == status, response.text
    if status != 201:
        assert files(root) in ([], ["index.sqlite3"])


def test_a_declared_name_is_a_display_name_and_never_a_path(desk):
    _, http = desk
    response = deliver(http, tone(), **{"X-Khipu-Arrival": sheet(name="../../etc/.hidden\x00.wav")})
    assert response.json()["name"] == "hidden.wav"
    unnamed = deliver(http, tone(fill=b"\x02\x00"), key="another-key-00002")
    assert unnamed.json()["name"].startswith("Arrival 20")


def test_the_same_delivery_twice_answers_with_the_first_receipt(desk, root):
    _, http = desk
    body = tone()
    first = deliver(http, body, **{"X-Khipu-Arrival": sheet(note="first")})
    again = deliver(http, body, **{"X-Khipu-Arrival": sheet(note="second")})
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["declared"]["note"] == "first"
    assert len(http.get("/api/owner/arrivals").json()["arrivals"]) == 1
    # The same key with other audio is a different delivery, and is refused.
    assert deliver(http, tone(fill=b"\x03\x00")).status_code == 409
    assert len(files(root)) == 2


def test_the_same_bytes_under_another_key_answer_with_the_arrival_that_holds_them(desk, root):
    _, http = desk
    body = tone()
    first = deliver(http, body, **{"X-Khipu-Arrival": sheet(note="kept")}).json()
    second = deliver(http, body, key="another-key-00002", **{"X-Khipu-Arrival": sheet(note="no")})
    assert second.status_code == 200 and second.json()["already_held"] is True
    assert second.json()["id"] == first["id"] and second.json()["declared"]["note"] == "kept"
    assert http.get("/api/owner/arrivals/by-key/another-key-00002").json()["id"] == first["id"]
    assert len(http.get("/api/owner/arrivals").json()["arrivals"]) == 1
    assert len(files(root)) == 2


def test_one_arrival_and_the_whole_store_have_limits_that_refuse_rather_than_evict(
    desk, root, monkeypatch
):
    _, http = desk
    body = tone(1.0)
    monkeypatch.setattr(arrivals, "MAX_BYTES", len(body) - 1)
    assert deliver(http, body).status_code == 413
    assert deliver(http, body, **{"Content-Length": str(len(body))}).status_code == 413
    monkeypatch.setattr(arrivals, "MAX_BYTES", 96 * 1024 * 1024)
    store = arrivals.store()
    monkeypatch.setattr(store, "limit", int(len(body) * 1.5))
    first = deliver(http, body)
    assert first.status_code == 201
    full = deliver(http, tone(1.0, fill=b"\x05\x00"), key="another-key-00002")
    assert full.status_code == 507 and "dismiss" in full.json()["detail"]
    assert [a["id"] for a in http.get("/api/owner/arrivals").json()["arrivals"]] == [
        first.json()["id"]
    ]
    assert len(files(root)) == 2


def test_two_deliveries_written_at_once_cannot_pass_the_limit_together(root, monkeypatch):
    store = arrivals.store()
    one, other = tone(1.0), tone(1.0, fill=b"\x06\x00")
    monkeypatch.setattr(store, "limit", int(len(one) * 1.5))
    first = store.begin(KEY, arrivals.Declared())
    second = store.begin("another-key-00002", arrivals.Declared())
    first.write(one)
    second.write(other)
    assert first.commit()[1] is True
    with pytest.raises(arrivals.ArrivalError) as full:
        second.commit()
    assert full.value.status == 507 and len(files(root)) == 2


async def raw_delivery(app, events, key=KEY):
    """One delivery fed to the app event by event, as a slow or broken connection would."""
    sent = []
    queue = list(events)

    async def receive():
        if not queue:
            await asyncio.sleep(3600)
        event = queue.pop(0)
        if callable(event):
            await event()
            return await receive()
        return event

    async def send(message):
        sent.append(message)

    scope = dict(
        type="http", asgi={"version": "3.0"}, http_version="1.1", method="POST", scheme="http",
        path="/api/owner/arrivals", raw_path=b"/api/owner/arrivals", query_string=b"",
        headers=[(b"host", b"127.0.0.1:5188"), (b"idempotency-key", key.encode())],
        client=("127.0.0.1", 50000), server=("127.0.0.1", 5188), state={},
    )  # fmt: skip
    await asyncio.wait_for(app(scope, receive, send), 10)
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def test_a_delivery_cut_midway_or_gone_silent_leaves_nothing(desk, root, monkeypatch):
    app, http = desk
    body = tone(2.0)
    half = {"type": "http.request", "body": body[: len(body) // 2], "more_body": True}
    assert asyncio.run(raw_delivery(app, [half, {"type": "http.disconnect"}])) == 400
    assert files(root) == ["index.sqlite3"]
    monkeypatch.setattr(arrivals, "IDLE_SECONDS", 0.05)
    assert asyncio.run(raw_delivery(app, [half])) == 408
    assert files(root) == ["index.sqlite3"]
    monkeypatch.setattr(arrivals, "IDLE_SECONDS", 30.0)

    async def pause():
        await asyncio.sleep(0.2)

    # Slow is not silent: there is no limit on the whole delivery.
    whole = [half, pause, {"type": "http.request", "body": body[len(body) // 2 :]}]
    assert asyncio.run(raw_delivery(app, whole)) == 201
    assert http.get(f"/api/owner/arrivals/by-key/{KEY}").json()["size_bytes"] == len(body)


def test_a_second_request_with_a_key_still_arriving_is_refused(root):
    store = arrivals.store()
    reception = store.begin(KEY, arrivals.Declared())
    with pytest.raises(arrivals.ArrivalError) as refusal:
        store.begin(KEY, arrivals.Declared())
    assert refusal.value.status == 409
    reception.abort()
    put(store, tone())


def test_a_restart_during_a_delivery_or_a_listening_leaves_a_true_account(root):
    store = arrivals.store()
    heard = put(store, tone(), key="heard-key-00000001")
    store.listening_begins(
        heard["id"], "control-abc", workspace_id="ws_fixture", route_preset="basic", window={}
    )
    reception = store.begin(KEY, arrivals.Declared())
    reception.write(tone(fill=b"\x07\x00")[:1000])
    assert any(name.startswith("incoming/") for name in files(root))
    # The process ends here. A new one opens the same folder.
    restarted = arrivals.ArrivalStore(root)
    assert not any(name.startswith("incoming/") for name in files(root))
    assert restarted.by_key(KEY) is None
    after = restarted.get(heard["id"])
    assert after["state"] == "failed"
    assert after["listenings"][0]["status"] == "interrupted"
    assert "restarted" in after["listenings"][0]["error"]
    put(restarted, tone(fill=b"\x07\x00"))


def test_deliveries_are_accepted_during_a_run_and_while_the_transport_is_held(desk, monkeypatch):
    app, http = desk
    transport = app.state.transport()
    # A run in progress holds admission: work is refused, a delivery is not.
    transport.requests += 1
    assert http.post("/api/owner/control/run", json={}).status_code == 409
    during = deliver(http, tone())
    assert during.status_code == 201
    transport.requests -= 1
    for index, held in enumerate(("pause", "stop")):
        transport.command(held)
        assert http.post("/api/owner/control/run", json={}).status_code == 409
        response = deliver(
            http, tone(fill=bytes([20 + index, 0])), key=f"held-delivery-{held}-0001"
        )
        assert response.status_code == 201, response.text
        assert response.json()["state"] == "received"
    assert transport.requests == 0
    assert http.post(f"/api/owner/arrivals/{during.json()['id']}/dismiss").status_code == 200


def test_dismissing_keeps_the_receipt_and_can_be_undone_until_the_bytes_go(root):
    clock = SimpleNamespace(now=1_800_000_000.0)
    store = arrivals.ArrivalStore(root, clock=lambda: clock.now)
    receipt = put(store, tone())
    dismissed = store.dismiss(receipt["id"])
    assert dismissed["state"] == "dismissed" and dismissed["bytes"] == "present"
    with pytest.raises(arrivals.ArrivalError, match="dismissed"):
        store.listenable("arrival:" + receipt["id"])
    assert store.restore(receipt["id"])["state"] == "received"
    store.dismiss(receipt["id"])
    clock.now += arrivals.DISMISS_GRACE_SECONDS + 1
    store.sweep(force=True)
    gone = store.get(receipt["id"])
    assert gone["state"] == "dismissed" and gone["bytes"] == "removed"
    assert gone["removal_reason"] == "dismissed" and files(root) == ["index.sqlite3"]
    with pytest.raises(arrivals.ArrivalError) as refusal:
        store.restore(receipt["id"])
    assert refusal.value.status == 409
    # The same sound delivered again is a new arrival; the old receipt stays as it was.
    again = put(store, tone(), key="another-key-00002")
    assert again["id"] != receipt["id"] and again["state"] == "received"
    assert store.list()["store"]["held"] == 1 and len(store.list()["arrivals"]) == 2


def test_two_arrivals_of_the_same_sound_share_bytes_until_neither_holds_them(root):
    clock = SimpleNamespace(now=1_800_000_000.0)
    store = arrivals.ArrivalStore(root, clock=lambda: clock.now)
    first = put(store, tone())
    store.dismiss(first["id"])
    second = put(store, tone(), key="another-key-00002")
    assert second["id"] != first["id"] and store.used() == second["size_bytes"]
    clock.now += arrivals.DISMISS_GRACE_SECONDS + 1
    store.sweep(force=True)
    assert store.get(first["id"])["bytes"] == "removed"
    with store.frozen("arrival:" + second["id"]) as (path, _, _excerpt):
        assert open(path, "rb").read() == tone()


def test_bytes_expire_fourteen_days_after_the_last_listening_and_the_receipt_stays(root):
    clock = SimpleNamespace(now=1_800_000_000.0)
    store = arrivals.ArrivalStore(root, clock=lambda: clock.now)
    # Kept until removed is the default; this is the other retention, as before it.
    store.set_retention({"mode": "after_last_listening"}, 0)
    receipt = put(store, tone())
    clock.now += 13 * 86400
    store.listening_begins(
        receipt["id"], "op-1", workspace_id="ws_fixture", route_preset="basic", window={}
    )
    clock.now += 2 * 86400
    store.sweep(force=True)  # past the first date, but a listening is in progress
    assert store.get(receipt["id"])["bytes"] == "present"
    store.listening_ends(receipt["id"], "op-1", record_id="akm_one")
    clock.now += 13 * 86400
    store.sweep(force=True)
    assert store.get(receipt["id"])["state"] == "heard"
    clock.now += 2 * 86400
    store.sweep(force=True)
    expired = store.get(receipt["id"])
    assert expired["state"] == "expired" and expired["bytes"] == "removed"
    assert expired["removal_reason"] == "retention" and expired["listenings"][0]["record_id"]
    # No audio remains: the index and the retention setting the test chose.
    assert files(root) == ["index.sqlite3", "retention.json"]
    with pytest.raises(arrivals.ArrivalError, match="removed"):
        store.listenable("arrival:" + receipt["id"])


def owner_double(monkeypatch, *, answer=None, fail=None, note_fail=None, notes=None):
    seen = []
    notes = notes if notes is not None else []

    def owner(origin, path, **kwargs):
        if path == "/listening/options":
            return dict(
                models=[dict(id="instruct", available=True)],
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=[])],
                controls=dict(modes=[]),
            )
        payload = json.loads(kwargs["data"])
        if path == "/memory/human-listening":
            notes.append(payload)
            if note_fail is not None:
                raise note_fail
            return dict(human_akousma_id="akm_human_" + str(len(notes)), heard_claimed=False)
        seen.append((path, payload, open(payload["path"], "rb").read()))
        if fail is not None:
            raise fail
        return answer or {"listening_event": {"akousma_id": "akm_run"}}

    monkeypatch.setattr(listening, "owner_request", owner)
    return seen


def test_a_listening_gets_a_checked_copy_and_only_the_fields_the_owner_accepts(root, monkeypatch):
    store = arrivals.store()
    body = tone(2.0)
    receipt = put(store, body, **full_sheet())
    seen = owner_double(monkeypatch)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    selection = listening.Selection(
        kind="file", ref="arrival:" + receipt["id"], label=receipt["name"],
        seconds=10.0, start_seconds=0.5,
    )  # fmt: skip
    result = router.execute_selection(selection, operation_id="control-abc")
    path, sent, heard_bytes = seen[0]
    assert path == "/gateway/listen-window" and heard_bytes == body
    assert not sent["path"].startswith("arrival:") and str(root) not in sent["path"]
    assert sent["path"].endswith(".wav") and "field take" not in sent["path"]
    assert sent["source_type"] == "file" and sent["source_label"] == "field take.wav"
    assert sent["device_id"] == SENTINELS["device_label"] and sent["tags"] == ["arrival"]
    assert sent["seconds"] == 1.5 and sent["start_seconds"] == 0.5
    assert SENTINELS["note"] not in json.dumps(sent) and "location" not in sent
    assert "capture_direction" not in sent and "user_notes" not in sent
    note_account = result["arrival_receipt"].pop("note_account")
    assert note_account["status"] == "linked" and note_account["record_id"] == "akm_run"
    assert result["arrival_receipt"] == dict(
        id=receipt["id"], sha256=receipt["sha256"], operation_id="control-abc",
        start_seconds=0.5, requested_seconds=10.0, effective_seconds=1.5,
    )  # fmt: skip
    after = store.get(receipt["id"])
    assert after["state"] == "heard"
    assert after["listenings"] == [
        dict(
            operation_id="control-abc", workspace_id="ws_fixture", route_preset="basic",
            window=dict(start_seconds=0.5, seconds=1.5), status="heard",
            started_at=after["listenings"][0]["started_at"],
            ended_at=after["listenings"][0]["ended_at"], record_id="akm_run",
        )
    ]  # fmt: skip
    # An ordinary file listening carries none of it.
    ordinary = root.parent / "ordinary.wav"
    ordinary.write_bytes(body)
    router.execute_selection(listening.Selection(kind="file", ref=str(ordinary), label="plain"))
    assert "tags" not in seen[1][1] and "device_id" not in seen[1][1]
    assert listening.DECLARED_SOURCE.get() is None


def test_changed_missing_dismissed_or_out_of_range_refuses_before_the_owner(root, monkeypatch):
    store = arrivals.store()
    receipt = put(store, tone(2.0))
    seen = owner_double(monkeypatch)
    router = listening.build_router({"oida": ORIGINS["oida"]})

    def listen(**changes):
        values = dict(kind="file", ref="arrival:" + receipt["id"], label="x") | changes
        return router.execute_selection(listening.Selection(**values))

    with pytest.raises(HTTPException) as beyond:
        listen(start_seconds=5.0)
    assert beyond.value.status_code == 409 and "beyond" in beyond.value.detail
    with pytest.raises(HTTPException) as unknown:
        listen(ref="arrival:arr_" + "0" * 24)
    assert unknown.value.status_code == 404
    with pytest.raises(HTTPException) as malformed:
        listen(ref="arrival:../../index.sqlite3")
    assert malformed.value.status_code == 404
    blob = store.blob(receipt["sha256"])
    original = blob.read_bytes()
    blob.write_bytes(original[:-2] + b"\x09\x09")
    with pytest.raises(HTTPException) as changed:
        listen()
    assert changed.value.status_code == 409 and "changed" in changed.value.detail
    blob.unlink()
    with pytest.raises(HTTPException) as missing:
        listen()
    assert missing.value.status_code == 409 and str(root) not in missing.value.detail
    blob.write_bytes(original)
    store.dismiss(receipt["id"])
    with pytest.raises(HTTPException) as dismissed:
        listen()
    assert dismissed.value.status_code == 409
    assert seen == [] and store.get(receipt["id"])["listenings"] == []


def test_a_failed_listening_and_an_unknown_outcome_are_told_apart(root, monkeypatch):
    store = arrivals.store()
    receipt = put(store, tone())
    router = listening.build_router({"oida": ORIGINS["oida"]})
    selection = listening.Selection(kind="file", ref="arrival:" + receipt["id"], label="x")
    owner_double(monkeypatch, fail=HTTPException(422, "Unsupported audio"))
    with pytest.raises(HTTPException):
        router.execute_selection(selection, operation_id="op-refused")
    owner_double(monkeypatch, fail=HTTPException(502, "Owner response exceeded its size limit"))
    with pytest.raises(HTTPException):
        router.execute_selection(selection, operation_id="op-unknown")
    owner_double(monkeypatch, answer={"status": "listened"})
    router.execute_selection(selection, operation_id="op-no-record")
    entries = {e["operation_id"]: e for e in store.get(receipt["id"])["listenings"]}
    assert entries["op-refused"]["status"] == "failed"
    assert entries["op-refused"]["error"] == "Unsupported audio"
    assert entries["op-unknown"]["status"] == "unsettled"
    assert entries["op-no-record"]["status"] == "unsettled"
    assert store.get(receipt["id"])["state"] == "failed"
    owner_double(monkeypatch)
    router.execute_selection(selection, operation_id="op-heard")
    assert store.get(receipt["id"])["state"] == "heard"
    # A listening or queued arrival is not dismissed from under its work.
    store.listening_begins(
        receipt["id"], "op-live", workspace_id="ws_fixture", route_preset="basic", window={}
    )
    with pytest.raises(arrivals.ArrivalError) as busy:
        store.dismiss(receipt["id"])
    assert busy.value.status == 409


def test_a_receipt_keeps_a_bounded_number_of_listenings(root, monkeypatch):
    monkeypatch.setattr(arrivals, "LISTENINGS_KEPT", 3)
    store = arrivals.store()
    receipt = put(store, tone())
    for index in range(5):
        store.listening_begins(
            receipt["id"], f"op-{index}", workspace_id="w", route_preset="basic", window={}
        )
        store.listening_ends(receipt["id"], f"op-{index}", record_id=f"akm_{index}")
    kept = [e["operation_id"] for e in store.get(receipt["id"])["listenings"]]
    assert kept == ["op-2", "op-3", "op-4"]


def test_a_run_names_its_arrival_and_no_store_or_feed_carries_the_declared_sheet(
    service, root, tmp_path, monkeypatch
):
    from khipu.control import RunService
    from khipu.station_feed import read_stores

    _, _, _, record = service
    workspace = tmp_path / "ws"
    store = arrivals.store()
    receipt = put(store, tone(2.0), **full_sheet())
    seen = owner_double(monkeypatch)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    control = RunService(workspace / "station" / "control", {}, router.execute_selection)
    control.situated = SimpleNamespace(policy=lambda: dict(enabled=False, rules={}))

    def call(owner, path, payload=None, **kwargs):
        if path == "/listening/options":
            return dict(
                models=[dict(id="instruct", available=True)],
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=[])],
                controls=dict(modes=[]),
            )
        if path == "/api/records/akm_run":
            return {"record": dict(record)}
        if path.startswith("/workspace/library"):
            return {"items": [], "count": 0}
        raise AssertionError(path)

    monkeypatch.setattr(control, "call", call)
    chosen = options(memory="record").model_copy(
        update={
            "source": options().source.model_copy(
                update=dict(kind="file", ref="arrival:" + receipt["id"], label=receipt["name"])
            )
        }
    )
    control.start(Start(request_id="run_arrival", options=chosen))
    control.thread.join(10)
    run = control.get("run_arrival")
    assert run["status"] == "complete", run
    assert run["results"]["arrival"] == dict(
        id=receipt["id"], sha256=receipt["sha256"], start_seconds=0.0,
        requested_seconds=10.0, effective_seconds=2.0,
        note_account=dict(status="linked", human_akousma_id="akm_human_1"),
    )  # fmt: skip
    entry = store.get(receipt["id"])["listenings"][0]
    assert entry["run_id"] == "run_arrival" and entry["record_id"] == "akm_run"
    assert entry["status"] == "heard" and len(seen) == 1
    # The declared device reaches the owner in the one field that carries it, and nowhere else.
    sent = json.dumps(seen[0][1])
    assert sent.count(SENTINELS["device_label"]) == 1
    assert SENTINELS["note"] not in sent and SENTINELS["place"] not in sent
    # Nothing the workspace keeps, and nothing the Station feed reads from it, carries the sheet.
    feed = json.dumps(read_stores(workspace, {}))
    assert "run_arrival" in feed
    kept = [p for p in workspace.rglob("*") if p.is_file()]
    assert any(p.name == "control.sqlite3" for p in kept)
    for value in SENTINELS.values():
        assert value not in feed and value not in json.dumps(run)
        for path in kept:
            assert value.encode() not in path.read_bytes(), path.name
    # A dismissed arrival is refused before a run exists.
    store.dismiss(receipt["id"])
    with pytest.raises(HTTPException) as refused:
        control.start(Start(request_id="run_dismissed", options=chosen))
    assert refused.value.status_code == 409
    with pytest.raises(HTTPException):
        control.get("run_dismissed")


def test_the_audio_of_an_arrival_is_behind_the_playback_grant(desk):
    _, http = desk
    body = tone()
    receipt = deliver(http, body).json()
    path = f"/api/owner/arrivals/audio/{receipt['id']}"
    assert http.get(path).status_code == 403
    assert (
        http.post(
            "/api/owner/playback-session", headers={"Origin": "http://testserver"}
        ).status_code
        == 200
    )
    served = http.get(path)
    assert served.status_code == 200 and served.content == body
    assert served.headers["content-type"] == "audio/wav"
    assert "no-store" in served.headers["cache-control"]
    arrivals.store().blob(receipt["sha256"]).rename(arrivals.store().root / "moved")
    missing = http.get(path)
    assert missing.status_code == 409 and "/" not in missing.json()["detail"]
    (arrivals.store().root / "moved").rename(arrivals.store().blob(receipt["sha256"]))
    http.post(f"/api/owner/arrivals/{receipt['id']}/dismiss")
    assert http.post(f"/api/owner/arrivals/{receipt['id']}/restore").json()["state"] == "received"
    assert http.post(f"/api/owner/arrivals/{receipt['id']}/erase").status_code == 404
    assert http.get("/api/owner/arrivals/arr_" + "0" * 24).status_code == 404


def test_the_note_becomes_a_human_account_linked_to_the_first_record_and_never_a_claim(
    root, monkeypatch
):
    store = arrivals.store()
    receipt = put(store, tone(2.0), **full_sheet())
    notes = []
    failing = HTTPException(503, "Akousmata is away")
    owner_double(monkeypatch, note_fail=failing, notes=notes)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    selection = listening.Selection(
        kind="file", ref="arrival:" + receipt["id"], label=receipt["name"], seconds=1.0
    )
    # Oída cannot take the note: the listening stands, and the receipt says why.
    first = router.execute_selection(selection, operation_id="control-first")
    assert first["arrival_receipt"]["note_account"]["status"] == "failed"
    assert notes == [dict(machine_akousma_id="akm_run", note=SENTINELS["note"])]
    assert store.get(receipt["id"])["state"] == "heard"
    # The next listening that makes a record links it, once.
    notes.clear()
    owner_double(monkeypatch, notes=notes)
    second = router.execute_selection(selection, operation_id="control-second")
    account = second["arrival_receipt"]["note_account"]
    assert account["status"] == "linked" and account["human_akousma_id"] == "akm_human_1"
    assert "heard" in account["basis"] and "never" in account["basis"]
    assert SENTINELS["note"] not in json.dumps(account)
    router.execute_selection(selection, operation_id="control-third")
    assert len(notes) == 1
    assert store.get(receipt["id"])["note_account"]["record_id"] == "akm_run"


def test_without_a_note_or_without_a_record_nothing_is_sent_for_a_note(root, monkeypatch):
    store = arrivals.store()
    plain = put(store, tone(1.0, fill=b"\x02\x00"), name="plain.wav")
    noted = put(store, tone(1.0, fill=b"\x03\x00"), key="delivery-key-0099", note="rain")
    notes = []
    owner_double(monkeypatch, notes=notes)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    for receipt in (plain,):
        result = router.execute_selection(
            listening.Selection(
                kind="file", ref="arrival:" + receipt["id"], label="x", seconds=1.0
            ),
            operation_id="control-plain",
        )
        assert "note_account" not in result["arrival_receipt"]
    owner_double(monkeypatch, notes=notes, answer={"listening_event": {}})
    result = router.execute_selection(
        listening.Selection(kind="file", ref="arrival:" + noted["id"], label="x", seconds=1.0),
        operation_id="control-norecord",
    )
    assert "note_account" not in result["arrival_receipt"] and notes == []


# -- holds, counts and measuring ----------------------------------------------------------------


def encoded(tmp_path, *arguments, seconds=5):
    """A tone as ffmpeg writes it to a pipe: what a recorder that cannot seek back produces."""
    import shutil
    import subprocess

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    target = tmp_path / "encoded.bin"
    with target.open("wb") as out:
        done = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
             *arguments, "pipe:1"],
            stdout=out, stderr=subprocess.PIPE,
        )  # fmt: skip
    if done.returncode:
        pytest.skip("this ffmpeg lacks the encoder: " + done.stderr.decode()[:120])
    return target.read_bytes()


def test_a_stream_that_declares_no_duration_is_measured_by_its_packets(root, tmp_path):
    """A browser's recorder writes WebM as it records and never goes back to say how long it
    was. Khipu reads the span of its packets, and the receipt says that is where it came from."""
    store = arrivals.ArrivalStore(root)
    webm = put(store, encoded(tmp_path, "-c:a", "libopus", "-f", "webm"), key="delivery-key-webm")
    assert webm["measured"]["duration_basis"] == "packets"
    assert webm["measured"]["container"] == "matroska" and webm["measured"]["codec"] == "opus"
    assert 4.95 <= webm["measured"]["duration_seconds"] <= 5.05
    # A raw AAC stream has no header for its length either: what ffprobe says of it is an
    # estimate from the bit rate, so its packets are counted too.
    adts = put(store, encoded(tmp_path, "-c:a", "aac", "-f", "adts"), key="delivery-key-adts")
    assert adts["measured"]["duration_basis"] == "packets"
    assert 4.95 <= adts["measured"]["duration_seconds"] <= 5.1
    # What Safari's recorder writes declares its duration, and is read from there.
    fragmented = put(
        store,
        encoded(tmp_path, "-c:a", "aac", "-movflags",
                "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4"),
        key="delivery-key-fmp4",
    )  # fmt: skip
    assert fragmented["measured"]["duration_basis"] == "container"
    assert fragmented["measured"]["container"] == "mov"


def clocked(root, start=1_800_000_000.0):
    clock = SimpleNamespace(now=start)
    return arrivals.ArrivalStore(root, clock=lambda: clock.now), clock


def test_a_hold_names_its_workspace_and_ends_on_its_date_by_itself(root):
    """Nobody has to release a hold for it to end: an order that expired unnoticed, or that
    waits in the queue of a workspace that is not open, cannot keep an arrival queued for good."""
    store, clock = clocked(root)
    store.set_retention({"mode": "after_last_listening"}, 0)  # the retention it checks
    receipt = put(store, tone())
    store.queue(receipt["id"], "lq_" + "a" * 24, workspace_id="ws_field", until=clock.now + 3600)
    held = store.get(receipt["id"])
    assert held["state"] == "queued"
    assert held["queued"] == [
        dict(item="lq_" + "a" * 24, workspace_id="ws_field", until="2027-01-15T09:00:00Z")
    ]
    with pytest.raises(arrivals.ArrivalError) as refused:
        store.dismiss(receipt["id"])
    assert refused.value.status == 409
    assert "queued in workspace ws_field" in refused.value.detail
    assert "2027-01-15T09:00:00Z" in refused.value.detail
    assert store.counts() == {"queued": 1}
    assert [a["id"] for a in store.list(states={"queued"})["arrivals"]] == [receipt["id"]]
    assert store.list(states={"received"})["arrivals"] == []
    # A second order, from another workspace, holds it too; the later date is the one named,
    # by the name the operator gave that workspace when the order said it.
    store.queue(
        receipt["id"], "lq_" + "b" * 24,
        workspace_id="ws_other", workspace_name="Field notes", until=clock.now + 7200,
    )  # fmt: skip
    clock.now += 3601
    left = store.get(receipt["id"])
    assert [(h["workspace_id"], h["workspace_name"]) for h in left["queued"]] == [
        ("ws_other", "Field notes")
    ]
    with pytest.raises(arrivals.ArrivalError, match="workspace Field notes"):
        store.dismiss(receipt["id"])
    clock.now += 3600
    free = store.get(receipt["id"])
    assert free["state"] == "received" and "queued" not in free
    assert store.counts() == {"received": 1}
    assert [a["id"] for a in store.list(states={"received"})["arrivals"]] == [receipt["id"]]
    assert store.dismiss(receipt["id"])["state"] == "dismissed"
    # Without a date of its own, a hold lasts a day.
    other = put(store, tone(fill=b"\x02\x00"), key="delivery-key-0002")
    store.queue(other["id"], "lq_" + "c" * 24)
    assert store.get(other["id"])["state"] == "queued"
    clock.now += arrivals.HOLD_SECONDS + 1
    assert store.get(other["id"])["state"] == "received"
    # Retention runs again once nothing holds it.
    clock.now += arrivals.RETAIN_SECONDS
    store.sweep(force=True)
    assert store.get(other["id"])["state"] == "expired"


def test_an_index_from_before_holds_had_dates_is_read_and_its_holds_get_one_day(root):
    """The first shape of the index had four columns and held item ids alone."""
    import sqlite3

    store, clock = clocked(root)
    queued, plain = put(store, tone()), put(store, tone(fill=b"\x02\x00"), key="delivery-key-0002")
    with sqlite3.connect(root / "index.sqlite3") as db:
        rows = db.execute("SELECT id, sha256, received, payload FROM arrivals").fetchall()
        db.execute("DROP TABLE arrivals")
        db.execute(
            "CREATE TABLE arrivals (id TEXT PRIMARY KEY, sha256 TEXT, received REAL, payload TEXT)"
        )
        for identifier, sha, received, payload in rows:
            value = json.loads(payload)
            if identifier == queued["id"]:
                value.update(queued=["lq_" + "a" * 24], state="queued")
            db.execute(
                "INSERT INTO arrivals VALUES (?,?,?,?)",
                (identifier, sha, received, json.dumps(value)),
            )
    reopened = arrivals.ArrivalStore(root, clock=lambda: clock.now)
    assert reopened.counts() == {"queued": 1, "received": 1}
    assert reopened.used() == queued["size_bytes"] + plain["size_bytes"]
    (hold,) = reopened.get(queued["id"])["queued"]
    assert hold["item"] == "lq_" + "a" * 24 and hold["workspace_id"] is None
    clock.now += arrivals.HOLD_SECONDS + 1
    assert reopened.counts() == {"received": 2}
    assert reopened.dismiss(queued["id"])["state"] == "dismissed"


def test_counts_and_the_store_use_are_read_without_decoding_or_reserving(root):
    import sqlite3

    store, clock = clocked(root)
    first = put(store, tone())
    put(store, tone(fill=b"\x02\x00"), key="delivery-key-0002")
    third = put(store, tone(fill=b"\x03\x00"), key="delivery-key-0003")
    store.listening_begins(
        first["id"], "op-1", workspace_id="ws_fixture", route_preset="basic", window={}
    )
    store.listening_ends(first["id"], "op-1", record_id="akm_1")
    store.dismiss(third["id"])
    assert store.counts() == {"heard": 1, "received": 1, "dismissed": 1}
    listing = store.list(limit=1)
    assert len(listing["arrivals"]) == 1 and listing["has_more"] is True
    assert listing["store"]["held"] == 3
    assert listing["store"]["bytes_used"] == store.used() == 3 * first["size_bytes"]
    assert store.list(limit=2, states={"heard", "dismissed"})["has_more"] is False
    # A delivery being indexed has reserved the index for writing. Reads answer meanwhile.
    store.swept = clock.now
    writer = sqlite3.connect(root / "index.sqlite3", isolation_level=None)
    try:
        writer.execute("BEGIN IMMEDIATE")
        assert store.get(first["id"])["state"] == "heard"
        assert store.counts()["heard"] == 1 and store.used() > 0
        assert len(store.list()["arrivals"]) == 3
        assert store.by_key(KEY)["id"] == first["id"]
        assert store.listenable("arrival:" + first["id"])["id"] == first["id"]
    finally:
        writer.execute("ROLLBACK")
        writer.close()


# -- whose note it is ---------------------------------------------------------------------------


def test_an_agents_delivery_carries_no_note_and_no_place(desk):
    """An agent delivers the sound. The note and the place are the listener's own."""
    _, http = desk
    agent = {"X-Khipu-Agent": "arpa"}
    for sent in (dict(note="what the model would say"), dict(location=dict(lat=6.25, lon=-75.56))):
        refused = deliver(http, tone(), **agent, **{"X-Khipu-Arrival": sheet(name="x.wav", **sent)})
        assert refused.status_code == 422, refused.text
        assert "no note and no place" in refused.json()["detail"]
    assert http.get("/api/owner/arrivals").json()["arrivals"] == []
    plain = deliver(http, tone(), **agent, **{"X-Khipu-Arrival": sheet(name="x.wav")})
    assert plain.status_code == 201 and plain.json()["delivered_by"] == "agent:arpa"
    # The same sheet from a person's page is kept.
    own = deliver(http, tone(fill=b"\x02\x00"), key="delivery-key-0002",
                  **{"X-Khipu-Arrival": sheet(note="rain on the roof")})  # fmt: skip
    assert own.status_code == 201 and own.json()["declared"]["note"] == "rain on the roof"


def selection(receipt):
    return listening.Selection(
        kind="file", ref="arrival:" + receipt["id"], label=receipt["name"], seconds=1.0
    )


def test_the_listener_writes_corrects_and_withdraws_the_note_until_it_is_linked(desk, monkeypatch):
    _, http = desk
    receipt = deliver(http, tone(2.0), **{"X-Khipu-Arrival": sheet(note="first words")}).json()
    path = f"/api/owner/arrivals/{receipt['id']}/note"
    corrected = http.put(path, json=dict(note="second words"))
    assert corrected.status_code == 200, corrected.text
    value = corrected.json()
    assert value["note"]["text"] == "second words" and value["note"]["by"] == "operator"
    # What the device declared on delivery stays as it was sent.
    assert value["declared"]["note"] == "first words"
    store = arrivals.store()
    assert store.note_to_link(receipt["id"]) == "second words"
    for bad, status in (
        (dict(note=""), 422),
        (dict(note="x" * 1001), 422),
        (dict(note="bell\x07"), 422),
        (dict(), 422),
        (dict(note="ok", more=1), 422),
    ):
        assert http.put(path, json=bad).status_code == status, bad
    # An agent has no note to write here, whatever it sends.
    assert (
        http.put(path, json=dict(note="mine"), headers={"X-Khipu-Agent": "arpa"}).status_code == 403
    )
    assert (
        http.put("/api/owner/arrivals/arr_" + "0" * 24 + "/note", json=dict(note="x")).status_code
        == 404
    )
    # Withdrawn, nothing is linked, though the delivery carried a note.
    assert http.put(path, json=dict(note=None)).json()["note"]["text"] is None
    assert store.note_to_link(receipt["id"]) is None
    notes = []
    owner_double(monkeypatch, notes=notes)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    heard = router.execute_selection(selection(receipt), operation_id="control-withdrawn")
    assert notes == [] and "note_account" not in heard["arrival_receipt"]
    # Written again, the next listening links these words and no others.
    assert http.put(path, json=dict(note="third words")).status_code == 200
    linked = router.execute_selection(selection(receipt), operation_id="control-linked")
    assert notes == [dict(machine_akousma_id="akm_run", note="third words")]
    assert linked["arrival_receipt"]["note_account"]["status"] == "linked"
    # Linked, it is a record: not rewritten from here.
    late = http.put(path, json=dict(note="fourth words"))
    assert late.status_code == 409 and "not rewritten" in late.json()["detail"]
    assert http.put(path, json=dict(note=None)).status_code == 409
    assert store.get(receipt["id"])["note"]["text"] == "third words"


def test_what_an_agent_sent_as_a_note_is_never_read_as_the_listeners(root, monkeypatch):
    """A receipt from before agents' deliveries were refused a note may hold one. It is never
    linked as a human account; a note the listener writes on that same arrival is."""
    store = arrivals.store()
    reception = store.begin(
        KEY, arrivals.Declared(name="take.wav", note="a model's words"), by="agent:arpa"
    )
    reception.write(tone(2.0))
    receipt = reception.commit()[0]
    assert receipt["declared"]["note"] == "a model's words"
    assert arrivals.note_of(receipt) is None and store.note_to_link(receipt["id"]) is None
    notes = []
    owner_double(monkeypatch, notes=notes)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    heard = router.execute_selection(selection(receipt), operation_id="control-agent-note")
    assert notes == [] and "note_account" not in heard["arrival_receipt"]
    written = store.write_note(receipt["id"], "what I heard there", ingress="tailnet")
    assert arrivals.note_of(written) == "what I heard there"
    router.execute_selection(selection(receipt), operation_id="control-own-note")
    assert notes == [dict(machine_akousma_id="akm_run", note="what I heard there")]


def test_a_sound_heard_before_its_note_was_written_is_linked_on_request(desk, monkeypatch):
    app, http = desk
    receipt = deliver(http, tone(2.0)).json()
    link = f"/api/owner/arrivals/{receipt['id']}/link-note"
    note = f"/api/owner/arrivals/{receipt['id']}/note"
    notes = []
    owner_double(monkeypatch, notes=notes)
    assert http.post(link).status_code == 409  # no note
    assert http.put(note, json=dict(note="the gate by the river")).status_code == 200
    unheard = http.post(link)
    assert unheard.status_code == 409 and "No listening" in unheard.json()["detail"]
    store = arrivals.store()
    for operation, record in (("op-1", "akm_first"), ("op-2", "akm_latest")):
        store.listening_begins(
            receipt["id"], operation, workspace_id="ws_fixture", route_preset="basic", window={}
        )
        store.listening_ends(receipt["id"], operation, record_id=record)
    assert http.post(link, headers={"X-Khipu-Agent": "arpa"}).status_code == 403
    linked = http.post(link)
    assert linked.status_code == 200, linked.text
    assert notes == [dict(machine_akousma_id="akm_latest", note="the gate by the river")]
    account = linked.json()["note_account"]
    assert account["status"] == "linked" and account["record_id"] == "akm_latest"
    assert http.post(link).status_code == 409 and len(notes) == 1
    assert http.put(note, json=dict(note="other")).status_code == 409
    # Oída away: the receipt says why, and the note can still be corrected and linked later.
    other = deliver(http, tone(2.0, fill=b"\x02\x00"), key="delivery-key-0002").json()
    store.listening_begins(
        other["id"], "op-3", workspace_id="ws_fixture", route_preset="basic", window={}
    )
    store.listening_ends(other["id"], "op-3", record_id="akm_other")
    http.put(f"/api/owner/arrivals/{other['id']}/note", json=dict(note="wind"))
    owner_double(monkeypatch, notes=notes, note_fail=HTTPException(503, "Akousmata is away"))
    failed = http.post(f"/api/owner/arrivals/{other['id']}/link-note").json()
    assert (
        failed["note_account"]["status"] == "failed" and "away" in failed["note_account"]["error"]
    )
    assert (
        http.put(f"/api/owner/arrivals/{other['id']}/note", json=dict(note="wind, low")).status_code
        == 200
    )


def test_a_note_is_not_rewritten_while_it_is_being_linked(root):
    """Oída is asked to keep the note in one request. A correction that landed during it would
    leave the account with other words than the receipt, so it is refused until the answer."""
    store, clock = clocked(root)
    receipt = put(store, tone(), note="first words")
    assert store.claim_note(receipt["id"]) == "first words"
    with pytest.raises(arrivals.ArrivalError) as busy:
        store.write_note(receipt["id"], "other words", ingress="loopback")
    assert busy.value.status == 409 and "being linked" in busy.value.detail
    assert "note_linking_until" not in store.get(receipt["id"])
    # Oída could not take it: the note is the listener's to correct again.
    store.note_linked(receipt["id"], record_id="akm_run", error="Akousmata is away")
    assert store.write_note(receipt["id"], "other words", ingress="loopback")["note"]["text"] == (
        "other words"
    )
    # An answer that never came does not hold the note for good.
    assert store.claim_note(receipt["id"]) == "other words"
    clock.now += arrivals.LINKING_SECONDS + 1
    store.write_note(receipt["id"], "third words", ingress="loopback")
    assert store.claim_note(receipt["id"]) == "third words"
    # Once at a time: a second listening, or the listener's request, gets nothing meanwhile.
    assert store.claim_note(receipt["id"]) is None
    # Linked, nothing is claimed again.
    store.note_linked(receipt["id"], record_id="akm_run", human_akousma_id="akm_human_1")
    assert store.claim_note(receipt["id"]) is None
    assert (
        store.claim_note(put(store, tone(fill=b"\x02\x00"), key="delivery-key-0002")["id"]) is None
    )


def test_a_chosen_file_says_when_it_was_modified_not_when_it_was_captured(desk):
    _, http = desk
    said = dict(name="memo.m4a", file_modified_at="2026-11-20T10:00:00Z")
    receipt = deliver(http, tone(), **{"X-Khipu-Arrival": sheet(**said)}).json()
    assert receipt["declared"]["file_modified_at"] == "2026-11-20T10:00:00Z"
    assert "captured_at" not in receipt["declared"]
    bad = deliver(http, tone(fill=b"\x02\x00"), key="delivery-key-0002",
                  **{"X-Khipu-Arrival": sheet(file_modified_at="yesterday")})  # fmt: skip
    assert bad.status_code == 422


def test_a_program_holds_the_arrival_it_listens_to_from_its_first_window_to_its_last(root):
    """Between two windows of a chain nothing else marks the arrival. It reads as listening,
    it is not dismissed and its bytes stay, until the program ends or its time has passed."""
    store, clock = clocked(root)
    store.set_retention({"mode": "after_last_listening"}, 0)  # the retention it checks
    receipt = put(store, tone())
    store.program_begins(receipt["id"], "chain-1", workspace_id="ws_field", until=clock.now + 3600)
    held = store.get(receipt["id"])
    assert held["state"] == "listening"
    assert held["programs"] == [
        dict(item="chain-1", workspace_id="ws_field", until="2027-01-15T09:00:00Z")
    ]
    assert store.counts() == {"listening": 1}
    assert [a["id"] for a in store.list(states={"listening"})["arrivals"]] == [receipt["id"]]
    with pytest.raises(arrivals.ArrivalError, match="being listened to"):
        store.dismiss(receipt["id"])
    # A queued order for it waits behind: the arrival still reads as listening.
    store.queue(receipt["id"], "lq_" + "a" * 24, workspace_id="ws_field", until=clock.now + 60)
    assert store.get(receipt["id"])["state"] == "listening"
    clock.now += 61
    store.program_ends(receipt["id"], "chain-1")
    free = store.get(receipt["id"])
    assert free["state"] == "received" and "programs" not in free
    # A program a restart took away stops holding it once its own time has passed. Until
    # then its bytes stay, even past their retention.
    store.program_begins(receipt["id"], "chain-2", until=clock.now + arrivals.RETAIN_SECONDS + 600)
    clock.now += arrivals.RETAIN_SECONDS + 1
    store.sweep(force=True)
    assert store.get(receipt["id"])["state"] == "listening"
    clock.now += 600
    assert store.get(receipt["id"])["state"] == "received"
    store.sweep(force=True)
    assert store.get(receipt["id"])["state"] == "expired"


def test_an_index_with_the_first_hold_columns_gains_the_one_for_programs(root):
    import sqlite3

    store, clock = clocked(root)
    receipt = put(store, tone())
    with sqlite3.connect(root / "index.sqlite3") as db:
        db.execute("ALTER TABLE arrivals DROP COLUMN busy_until")
        assert "busy_until" not in {r[1] for r in db.execute("PRAGMA table_info(arrivals)")}
    reopened = arrivals.ArrivalStore(root, clock=lambda: clock.now)
    with sqlite3.connect(root / "index.sqlite3") as db:
        assert "busy_until" in {r[1] for r in db.execute("PRAGMA table_info(arrivals)")}
    reopened.program_begins(receipt["id"], "chain-1", until=clock.now + 60)
    assert reopened.counts() == {"listening": 1}


def test_two_links_at_once_make_one_account(desk, monkeypatch):
    """A listening and the listener's own request may ask at the same moment. Oída is asked
    once, and the request that came second is told so."""
    _, http = desk
    receipt = deliver(http, tone(2.0)).json()
    store = arrivals.store()
    store.listening_begins(
        receipt["id"], "op-1", workspace_id="ws_fixture", route_preset="basic", window={}
    )
    store.listening_ends(receipt["id"], "op-1", record_id="akm_run")
    http.put(f"/api/owner/arrivals/{receipt['id']}/note", json=dict(note="one account only"))
    notes = []
    owner_double(monkeypatch, notes=notes)
    assert store.claim_note(receipt["id"]) == "one account only"  # a listening is linking it
    busy = http.post(f"/api/owner/arrivals/{receipt['id']}/link-note")
    assert busy.status_code == 409 and "being linked" in busy.json()["detail"]
    assert notes == []
    store.note_linked(receipt["id"], record_id="akm_run", human_akousma_id="akm_human_9")
    assert http.post(f"/api/owner/arrivals/{receipt['id']}/link-note").status_code == 409
    assert notes == [] and store.get(receipt["id"])["note_account"]["human_akousma_id"] == (
        "akm_human_9"
    )


def test_a_container_oidas_reader_does_not_open_is_heard_as_a_decoded_window(
    root, monkeypatch, tmp_path
):
    """Safari's AAC in MP4, a voice memo's M4A, a browser's WebM: Khipu measures them, and Oída's
    file reader (libsndfile) does not open them. Khipu checks the digest of the copy, decodes the
    requested window to WAV and gives Oída that excerpt from its start; the receipt and the run
    keep where it lies in the arrival and the excerpt's own digest."""
    store = arrivals.store()
    sent = encoded(tmp_path, "-c:a", "aac", "-movflags",
                   "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", seconds=8)  # fmt: skip
    receipt = put(store, sent, key="delivery-key-m4a01", name="Nueva grabación.m4a")
    assert receipt["measured"]["container"] == "mov"
    seen = owner_double(monkeypatch)
    router = listening.build_router({"oida": ORIGINS["oida"]})
    result = router.execute_selection(
        listening.Selection(kind="file", ref="arrival:" + receipt["id"], label="memo",
                            start_seconds=3.0, seconds=4.0),
        operation_id="control-decoded",
    )  # fmt: skip
    (path, payload, heard) = seen[-1]
    assert heard[:4] == b"RIFF" and payload["path"].endswith("-window.wav")
    assert payload["start_seconds"] == 0.0 and abs(payload["seconds"] - 4.0) < 0.01
    # IEEE float (0x0003) or WAVE_FORMAT_EXTENSIBLE (0xFFFE) carrying IEEE float subformat GUID
    assert heard[20:22] == b"\x03\x00" or (
        heard[20:22] == b"\xfe\xff" and heard[44:46] == b"\x03\x00"
    )
    excerpt = result["arrival_receipt"]["decoded"]
    assert excerpt["container"] == "mov" and excerpt["codec"] == "aac"
    assert excerpt["start_seconds"] == 3.0 and abs(excerpt["seconds"] - 4.0) < 0.01
    assert excerpt["sha256"] == hashlib.sha256(heard).hexdigest() != receipt["sha256"]
    assert result["arrival_receipt"]["start_seconds"] == 3.0
    (entry,) = store.get(receipt["id"])["listenings"]
    assert entry["window"] == dict(start_seconds=3.0, seconds=4.0) and entry["status"] == "heard"
    # The window is cut to what is left of the sound.
    late = router.execute_selection(
        listening.Selection(kind="file", ref="arrival:" + receipt["id"], label="memo",
                            start_seconds=6.0, seconds=10.0),
        operation_id="control-decoded-late",
    )  # fmt: skip
    assert 1.5 < late["arrival_receipt"]["decoded"]["seconds"] < 2.5
    # What Oída reads as it is, a WAV, goes as the checked copy with its own start.
    plain = put(store, tone(4.0), key="delivery-key-wav01")
    router.execute_selection(
        listening.Selection(kind="file", ref="arrival:" + plain["id"], label="wav",
                            start_seconds=1.0, seconds=2.0),
        operation_id="control-plain-wav",
    )  # fmt: skip
    (_, payload, heard) = seen[-1]
    assert payload["start_seconds"] == 1.0 and hashlib.sha256(heard).hexdigest() == plain["sha256"]
    assert arrivals.readable_by_owner(dict(container="caf", codec="pcm_s16le"))
    assert not arrivals.readable_by_owner(dict(container="caf", codec="aac"))
    assert not arrivals.readable_by_owner(dict(container="matroska", codec="opus"))
