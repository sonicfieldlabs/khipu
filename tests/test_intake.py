import io
import json
import threading
import wave
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from khipu.delivery_worker import execute
from khipu.intake import REVISION, Inbox, Refused, pcm_info
from khipu.server import create_app

TOKEN = "a" * 64


def wav(seconds=0.1, rate=16000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return out.getvalue()


@pytest.fixture
def inbox(tmp_path):
    return Inbox(
        tmp_path / "intake",
        operator="Synthetic test operator",
        contact="Local fixture only",
    )


def test_identity_private_access_conflict_expiry_and_restart(inbox):
    a = inbox.submit(TOKEN, "same", "sound", wav(), REVISION)
    assert inbox.submit(TOKEN, "same", "sound", wav(), REVISION) == a
    with pytest.raises(Refused, match="different"):
        inbox.submit(TOKEN, "same", "sound", wav(0.2), REVISION)
    with pytest.raises(Refused):
        inbox.get(a["id"], "b" * 64)
    reopened = Inbox(inbox.root, operator=inbox.operator, contact=inbox.contact)
    assert reopened.get(a["id"], TOKEN) == a
    reopened.clock = lambda: a["content_expires_at"] + 1
    assert reopened.get(a["id"], TOKEN)["status"] == "expired"
    assert not list((inbox.root / "audio").glob("*"))
    assert reopened.submit(TOKEN, "same", "sound", wav(), REVISION)["status"] == "expired"
    reopened.clock = lambda: a["expires_at"] + 1
    with pytest.raises(Refused):
        reopened.get(a["id"], TOKEN)


def test_cancel_fences_late_worker_and_propagates(inbox):
    a = inbox.submit(TOKEN, "cancel", "sound", wav(), REVISION)
    entered = threading.Event()
    released = threading.Event()
    cancelled = threading.Event()

    class Client:
        def listen(self, path, operation):
            entered.set()
            assert released.wait(3)
            return {"outcome": "complete", "private": "must not appear"}

        def cancel(self, operation):
            cancelled.set()
            released.set()

    with ThreadPoolExecutor() as pool:
        future = pool.submit(execute, inbox, a["id"], Client())
        assert entered.wait(3)
        inbox.get(a["id"], TOKEN, cancel=True)
        future.result(timeout=5)
    assert cancelled.is_set()
    assert inbox.get(a["id"], TOKEN)["status"] == "withdrawn"
    assert "result" not in inbox.get(a["id"], TOKEN)
    assert not list((inbox.root / "audio").glob("*"))


def test_uncertain_recovery_never_resubmits(inbox):
    a = inbox.submit(TOKEN, "interrupted", "sound", wav(), REVISION)
    inbox.claim(a["id"])
    inbox.recover()
    assert inbox.get(a["id"], TOKEN)["status"] == "uncertain"
    with pytest.raises(Refused, match="uncertain"):
        inbox.claim(a["id"])


def test_appeal_is_human_owned_and_withdrawal_deletes_content(inbox):
    a = inbox.submit(TOKEN, "appeal", "appeal", b"PRIVATE_CANARY appeal", REVISION)
    assert a["status"] == "acknowledged" and "PRIVATE_CANARY" not in json.dumps(a)
    with pytest.raises(Refused):
        inbox.answer(a["id"], "agent", "resolved")
    inbox.answer(a["id"], inbox.operator, "Human test response")
    assert inbox.get(a["id"], TOKEN)["result"]["human_operator"] == inbox.operator
    inbox.get(a["id"], TOKEN, cancel=True)
    with inbox.db() as db:
        row = db.execute("SELECT text,result FROM receipts WHERE id=?", (a["id"],)).fetchone()
        assert tuple(row) == (None, None)


def test_decoder_quota_rate_and_minimal_logs(inbox):
    for data in [b"bad", wav(10.1), wav()[:-2]]:
        with pytest.raises(Refused):
            pcm_info(data)
    for i in range(20):
        inbox.submit(TOKEN, str(i), "sound", wav(), REVISION)
    with pytest.raises(Refused, match="full"):
        inbox.submit(TOKEN, "overflow", "sound", wav(), REVISION)
    for _ in range(60):
        inbox.rate("PRIVATE_NETWORK_ID")
    with pytest.raises(Refused):
        inbox.rate("PRIVATE_NETWORK_ID")
    assert b"PRIVATE_NETWORK_ID" not in (inbox.root / "intake.sqlite").read_bytes()


def test_public_mode_has_intake_but_no_owner_routes(inbox):
    with TestClient(create_app(public_only=True, intake=inbox)) as client:
        assert client.get("/api/covenant").json()["analytics"] is False
        assert client.post("/api/owner/voice", json={}).status_code == 404
        headers = {
            "Authorization": "Bearer " + TOKEN,
            "Idempotency-Key": "http",
            "X-Artifact-Covenant": REVISION,
            "Content-Type": "audio/wav",
        }
        assert (
            client.post(
                "/api/sent",
                content=wav(),
                headers={**headers, "Origin": "https://foreign.example"},
            ).status_code
            == 403
        )
        result = client.post("/api/sent", content=wav(), headers=headers)
        assert result.status_code == 202, result.text
        rid = result.json()["id"]
        assert client.get("/api/receipts/" + rid).status_code == 401
        assert (
            client.post("/api/receipts/" + rid + "/withdraw", headers=headers).json()["status"]
            == "withdrawn"
        )
        assert (
            client.post("/api/sent", content=wav(), headers=headers).json()["status"] == "withdrawn"
        )


def test_intake_refuses_existing_data_and_static_exposure(tmp_path, inbox):
    other = tmp_path / "unrelated"
    other.mkdir()
    (other / "private.wav").write_bytes(b"canary")
    with pytest.raises(ValueError, match="empty"):
        Inbox(other, operator="test", contact="test")
    assert (other / "private.wav").read_bytes() == b"canary"
    with pytest.raises(ValueError, match="static"):
        create_app(static_dir=inbox.root.parent, intake=inbox)


def test_reopen_cannot_change_human_appeal_owner(inbox):
    with pytest.raises(ValueError, match="configured human"):
        Inbox(inbox.root, operator="different agent", contact=inbox.contact)


def test_intake_disk_work_stays_off_the_event_loop(inbox, monkeypatch):
    seen = []
    for name in ("rate", "sweep", "submit"):
        original = getattr(inbox, name)

        def observed(*args, _original=original, **kwargs):
            seen.append(threading.get_ident())
            return _original(*args, **kwargs)

        monkeypatch.setattr(inbox, name, observed)
    app = create_app(intake=inbox)

    loop_threads = set()

    @app.middleware("http")
    async def observe_loop(request, call_next):
        loop_threads.add(threading.get_ident())
        return await call_next(request)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        seen.clear()
        result = client.post(
            "/api/sent",
            content=wav(),
            headers={
                "Content-Type": "audio/wav",
                "Authorization": "Bearer " + TOKEN,
                "Idempotency-Key": "thread-check",
                "X-Artifact-Covenant": REVISION,
            },
        )
        assert result.status_code == 202
        assert len(loop_threads) == 1
        assert seen and all(thread not in loop_threads for thread in seen)


def test_slow_body_times_out_before_receipt_or_audio_is_created(inbox, monkeypatch):
    import asyncio

    import httpx

    from khipu import delivery

    monkeypatch.setattr(delivery, "BODY_TIMEOUT_SECONDS", 0.01)
    app = create_app(intake=inbox)

    async def exercise():
        async def slow():
            yield b"RIFF"
            await asyncio.sleep(0.1)
            yield b"remainder"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            response = await client.post(
                "/api/sent",
                content=slow(),
                headers={
                    "Content-Type": "audio/wav",
                    "Authorization": "Bearer " + TOKEN,
                    "Idempotency-Key": "slow-check",
                    "X-Artifact-Covenant": REVISION,
                },
            )
            assert response.status_code == 408

    asyncio.run(exercise())
    with inbox.db() as db:
        assert db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 0
    assert not list((inbox.root / "audio").glob("*.wav"))
