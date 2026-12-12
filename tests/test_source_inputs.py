import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from khipu import source_inputs as sources
from khipu.server import create_app

pytestmark = pytest.mark.usefixtures("station_transport_store")


def client():
    return TestClient(
        create_app(
            owner_urls={
                "oida": "http://127.0.0.1:5191",
                "cosmoaudition": "http://127.0.0.1:5193",
            }
        )
    )


def test_sources_opt_in():
    assert TestClient(create_app()).get("/api/owner/sources/catalog").status_code == 404


def test_system_output_uses_owner_lifecycle(monkeypatch):
    calls = []

    def send(origin, path, **kwargs):
        calls.append(path)
        return {"status": "unavailable", "reason": "fixture backend absent"}

    monkeypatch.setattr(sources, "owner_request", send)
    c = client()
    assert c.get("/api/owner/sources/system-output").json()["status"] == "unavailable"
    assert c.post("/api/owner/sources/system-output/start", json={}).status_code == 200
    assert calls == ["/inputs/system-output", "/inputs/system-output/start"]


def test_source_routes_only_acquire(monkeypatch):
    calls = []

    def send(origin, path, **kwargs):
        calls.append((origin, path, kwargs))
        if path == "/api/signals":
            return {
                "signals": [
                    {"id": "solar", "sourceId": "noaa_swpc_solar_wind_speed"},
                    {"id": "weather", "sourceId": "open_meteo_local"},
                ]
            }
        return {"path": "/local/audio.wav"}

    monkeypatch.setattr(sources, "owner_request", send)
    c = client()
    catalog = c.get("/api/owner/sources/catalog").json()
    assert len(catalog["radios"]) == len(sources.RADIOS)
    assert [s["id"] for s in catalog["signals"]] == ["solar"]
    assert (
        c.post(
            "/api/owner/sources/upload",
            files={"file": ("test.wav", b"audio", "audio/wav")},
        ).status_code
        == 200
    )
    assert calls[-1][1] == "/upload"
    assert b"audio" in calls[-1][2]["data"]
    assert (
        c.get("/api/owner/sources/cosmo?mode=live&sources=noaa_swpc_solar_wind_speed").status_code
        == 200
    )
    assert calls[-1][1] == "/api/snapshot?mode=live&sources=noaa_swpc_solar_wind_speed"
    assert all("listen" not in path and "gateway" not in path for _, path, _ in calls)


def test_source_mutations_reject_foreign_origin_and_bad_payload(monkeypatch):
    def send(*args, **kwargs):
        pytest.fail("Rejected request must not reach an owner")

    monkeypatch.setattr(sources, "owner_request", send)
    c = client()
    for path in ["upload", "mic/start", "system-output/start", "mic/" + "a" * 32 + "/stop"]:
        assert (
            c.post(
                "/api/owner/sources/" + path,
                headers={"Origin": "https://foreign.example"},
            ).status_code
            == 403
        )
    assert c.post("/api/owner/sources/upload", json={}).status_code == 415
    assert c.post("/api/owner/sources/mic/start", content=b"x" * 4097).status_code == 413
    assert c.post("/api/owner/sources/mic/" + "a" * 32 + "/listen").status_code == 404
    for params in [
        "mode=arbitrary&sources=noaa_swpc_solar_wind_speed",
        "mode=live&sources=https://evil.test",
        "mode=live&sources=",
    ]:
        assert c.get("/api/owner/sources/cosmo?" + params).status_code == 422


def test_mic_controls_and_audio_are_fixed(monkeypatch):
    calls = []

    def send(origin, path, **kwargs):
        calls.append(path)
        return b"RIFF" if kwargs.get("binary") else {"devices": []}

    monkeypatch.setattr(sources, "owner_request", send)
    c = client()
    assert c.get("/api/owner/sources/devices").status_code == 200
    assert (
        c.post(
            "/api/owner/sources/mic/start",
            json={"device_id": "0", "device_label": "BlackHole 2ch"},
        ).status_code
        == 200
    )
    assert (
        c.post("/api/owner/playback-session", headers={"origin": "http://testserver"}).status_code
        == 200
    )
    assert c.get("/api/owner/sources/mic/" + "a" * 32 + "/chunks/1").content == b"RIFF"
    assert calls == [
        "/inputs/devices",
        "/inputs/start",
        "/inputs/" + "a" * 32 + "/chunks/1",
    ]
    assert c.get("/api/owner/sources/mic/invalid/chunks/1").status_code == 404


def test_radio_preview_is_bounded_and_releases_its_slot(monkeypatch):
    calls = []

    class Fetcher:
        def get(self, url, **kwargs):
            calls.append((url, kwargs))
            return SimpleNamespace(content_type="audio/mpeg", data=b"ID3-test-audio")

    monkeypatch.setattr(sources, "PublicFetcher", Fetcher)
    c = client()
    assert (
        c.post("/api/owner/playback-session", headers={"origin": "http://testserver"}).status_code
        == 200
    )
    for _ in range(10):
        response = c.get("/api/owner/sources/radio/" + sources.RADIOS[0]["id"])
        assert response.content == b"ID3-test-audio"
        assert response.headers["content-type"] == "audio/mpeg"
    assert all(call[1]["limit"] == 8 * 1024 * 1024 for call in calls)
    assert all(call[1]["stream_seconds"] == 12 for call in calls)
    assert all(isinstance(call[1]["cancel"], threading.Event) for call in calls)
    assert c.get("/api/owner/sources/radio/arbitrary").status_code == 404
    assert (
        c.get(
            "/api/owner/sources/radio/" + sources.RADIOS[0]["id"],
            headers={"Origin": "https://foreign.example"},
        ).status_code
        == 403
    )


def test_radio_preview_rejects_playlist_and_bad_mime(monkeypatch):
    class Fetcher:
        def get(self, *args, **kwargs):
            return SimpleNamespace(content_type="audio/x-mpegurl", data=b"#EXTM3U")

    monkeypatch.setattr(sources, "PublicFetcher", Fetcher)
    c = client()
    assert (
        c.post("/api/owner/playback-session", headers={"origin": "http://testserver"}).status_code
        == 200
    )
    response = c.get("/api/owner/sources/radio/" + sources.RADIOS[0]["id"])
    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"].lower()


def test_catalog_maps_curated_radio_to_owner_source(monkeypatch):
    station = sources.RADIOS[0]

    def send(origin, path, **kwargs):
        if path == "/api/signals":
            return {"signals": []}
        if path == "/sources/capture":
            return {"sources": []}
        if path == "/sources/capture/registered":
            return {
                "sources": [
                    {
                        "id": "radio_fixture",
                        "url": station["url"],
                        "consent": "granted",
                        "consent_ref": "attestation:fixture",
                        "rights_ref": "rights:fixture",
                        "retention": "temp_only",
                        "revision": "revision-fixture",
                    }
                ]
            }
        raise AssertionError(path)

    monkeypatch.setattr(sources, "owner_request", send)
    catalog = client().get("/api/owner/sources/catalog").json()
    mapped = next(row for row in catalog["radios"] if row["id"] == station["id"])
    assert mapped["oida_source"] == {
        "id": "radio_fixture",
        "revision": "revision-fixture",
        "consent": "granted",
        "consent_ref": "attestation:fixture",
        "rights_ref": "rights:fixture",
        "retention": "temp_only",
    }


def test_radio_registration_forwards_explicit_attestation(monkeypatch):
    calls = []

    def send(origin, path, **kwargs):
        calls.append((path, kwargs))
        return {"id": "radio_fixture", "revision": "revision-fixture"}

    monkeypatch.setattr(sources, "owner_request", send)
    payload = {
        "url": "https://radio.example/direct.mp3",
        "consent": "granted",
        "consent_ref": "attestation:operator-record",
        "rights_ref": "rights:station-policy",
        "source_ref": "source:directory-entry",
        "retention": "temp_only",
        "max_seconds": 30,
    }
    response = client().post("/api/owner/sources/registered", json=payload)
    assert response.status_code == 200
    assert calls[0][0] == "/sources/capture/register"
    assert __import__("json").loads(calls[0][1]["data"]) == payload


def test_catalog_enriched_source_types_and_traffic(monkeypatch):
    def send(origin, path, **kwargs):
        if path == "/api/signals":
            return {
                "signals": [
                    {"id": "solar", "sourceId": "noaa_swpc_solar_wind_speed", "label": "Solar Wind"}
                ]
            }
        return {"sources": []}

    monkeypatch.setattr(sources, "owner_request", send)
    catalog = client().get("/api/owner/sources/catalog").json()
    assert len(catalog["radios"]) > 0
    radio = catalog["radios"][0]
    assert radio["source_type"] == "temporary_stream"
    assert radio["traffic_type"] == "audio"
    assert radio["capture_bounds"] == {"max_window_s": 30.0}
    assert "not a capture receipt" in radio["reacquisition_notice"]

    assert len(catalog["signals"]) == 1
    sig = catalog["signals"][0]
    assert sig["source_type"] == "nonacoustic_series"
    assert sig["traffic_type"] == "context"
    assert "not an acoustic measurement" in sig["reacquisition_notice"]


def test_sources_resolve_metadata_endpoint():
    c = client()
    # 1. Radio
    res_radio = c.post(
        "/api/owner/sources/resolve-metadata",
        json={"kind": "radio", "ref": sources.RADIOS[0]["id"]},
    ).json()
    assert res_radio["source_type"] == "temporary_stream"
    assert res_radio["traffic_type"] == "audio"
    assert res_radio["capture_bound_s"] == 30.0
    assert res_radio["lifecycle_phase"] == "stream_opened"

    # 2. Mic
    res_mic = c.post(
        "/api/owner/sources/resolve-metadata", json={"kind": "microphone", "ref": "dev-0"}
    ).json()
    assert res_mic["source_type"] == "live_input"
    assert res_mic["traffic_type"] == "audio"
    assert res_mic["capture_bound_s"] == 20.0

    # 3. Cosmic
    res_cosmic = c.post(
        "/api/owner/sources/resolve-metadata",
        json={"kind": "cosmic", "ref": "noaa_swpc_solar_wind_speed"},
    ).json()
    assert res_cosmic["source_type"] == "nonacoustic_series"
    assert res_cosmic["traffic_type"] == "context"

    # 4. Library
    res_lib = c.post(
        "/api/owner/sources/resolve-metadata", json={"kind": "library", "ref": "sound-key-1"}
    ).json()
    assert res_lib["source_type"] == "library_asset"
    assert res_lib["traffic_type"] == "audio"
    assert res_lib["effective_retention"] == "preserve"

    # 5. File / Digital fixture
    res_file = c.post(
        "/api/owner/sources/resolve-metadata", json={"kind": "file", "ref": "/path/to/test.wav"}
    ).json()
    assert res_file["source_type"] == "digital_fixture"
    assert res_file["traffic_type"] == "audio"


def test_multi_traffic_trace_fixture_and_segregation():
    import json
    from pathlib import Path

    fixture_path = Path(__file__).parent / "fixtures" / "traffic" / "multi_traffic_trace.json"
    assert fixture_path.exists(), f"Fixture missing at {fixture_path}"

    data = json.loads(fixture_path.read_text())
    assert data["contract"] == "centaur/traffic-trace/v1"
    assert len(data["streams"]) == 3

    types = {s["traffic_type"] for s in data["streams"]}
    assert types == {"audio", "context", "control"}

    assertions = data["verification_assertions"]
    assert assertions["model_reading_report_receives_audio_bytes"] is False
    assert assertions["control_receipt_proves_sound_heard"] is False
    assert assertions["nonacoustic_account_is_acoustic_measurement"] is False
    assert assertions["public_url_is_capture_receipt"] is False
    assert assertions["reacquiring_stream_is_same_byte_relistening"] is False


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST"])
def test_owner_pool_discards_idle_eof_and_retries_only_reads_on_fresh_connection(
    monkeypatch, method
):
    import queue
    import socket
    from contextlib import ExitStack

    pool = queue.LifoQueue()
    sent = []
    with ExitStack() as stack:

        class Connection:
            def __init__(self, name):
                self.name = name
                self.sock, peer = socket.socketpair()
                stack.callback(self.sock.close)
                stack.callback(peer.close)
                if name == "idle":
                    peer.close()

            def request(self, verb, *_args, **_kwargs):
                sent.append((self.name, verb))
                if self.name != "fresh":
                    raise ConnectionResetError

            def getresponse(self):
                return SimpleNamespace(
                    status=200, version=11, read=lambda _: b"{}", getheader=lambda _: "close"
                )

            def close(self):
                self.sock.close()

        pool.put(Connection("older"))
        pool.put(Connection("raced"))
        pool.put(Connection("idle"))
        monkeypatch.setattr(sources, "_pool_for", lambda *_: pool)
        monkeypatch.setattr(
            sources.http.client, "HTTPConnection", lambda *a, **kw: Connection("fresh")
        )

        def request():
            return sources._pooled_http_request(
                "http://127.0.0.1:5191", "/test", method, {}, None, 1, 10
            )

        if method == "POST":
            with pytest.raises(ConnectionResetError):
                request()
            assert sent == [("raced", method)]
        else:
            assert request() == (200, b"{}")
            assert sent == [("raced", method), ("fresh", method)]
        assert pool.qsize() == 1
