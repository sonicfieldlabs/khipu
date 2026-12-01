from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient

from khipu.playback import install_playback_gate


def test_all_audio_paths_require_ephemeral_same_origin_grant():
    app = FastAPI()

    @app.get("/sound")
    def sound():
        return Response(b"pcm", media_type="audio/wav")

    @app.get("/page")
    def page():
        return Response("<html/>", media_type="text/html")

    install_playback_gate(app)
    client = TestClient(app)
    assert client.get("/sound").status_code == 403
    assert client.post("/playback-session").status_code == 403
    assert (
        client.post(
            "/playback-session", headers={"origin": "https://elsewhere.example"}
        ).status_code
        == 403
    )
    assert (
        client.post("/playback-session", headers={"origin": "http://testserver"}).status_code == 200
    )
    assert client.get("/sound").status_code == 200
    client.get("/page")
    assert client.get("/sound").status_code == 403
    client.post("/playback-session", headers={"origin": "http://testserver"})
    client.delete("/playback-session", headers={"origin": "http://testserver"})
    assert client.get("/sound").status_code == 403


def test_expiry_and_early_refusal_do_not_open_media(monkeypatch):
    from khipu import playback

    now = [100.0]
    monkeypatch.setattr(playback, "monotonic", lambda: now[0])
    app = FastAPI()
    opened = []

    @app.get("/library/audio/test")
    def sound():
        opened.append(True)
        return Response(b"pcm", media_type="audio/wav")

    install_playback_gate(app)
    client = TestClient(app)
    assert client.get("/library/audio/test").status_code == 403
    assert not opened
    client.post("/playback-session", headers={"origin": "http://testserver"})
    assert client.get("/library/audio/test").status_code == 200
    now[0] += 901
    assert client.get("/library/audio/test").status_code == 403
    assert len(opened) == 1


def test_the_station_audio_route_is_under_the_same_session():
    app = FastAPI()
    install_playback_gate(app, "/api/owner")

    @app.get("/api/station/v1/audio/snd_00000000000000000000")
    def station_audio():
        return Response(b"RIFF", media_type="audio/wav")

    client = TestClient(app)
    path = "/api/station/v1/audio/snd_00000000000000000000"
    assert client.get(path).status_code == 403
    client.post("/api/owner/playback-session", headers={"origin": "http://testserver"})
    served = client.get(path)
    assert served.status_code == 200 and served.content == b"RIFF"
    assert served.headers["cache-control"] == "private, no-store"
    client.delete("/api/owner/playback-session", headers={"origin": "http://testserver"})
    assert client.get(path).status_code == 403
