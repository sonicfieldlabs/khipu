"""The Station page's admission and its package files, through Khipu's whole app.

The Station routes follow Khipu's peer rule through the real Serve ingress
middleware, and a browser request from another site is refused.
``GET /api/owner/station/packages/{name}/{file}`` keeps what the Station's own
package server did: a manifest or a file it lists, never a symlink at any
component, a size limit by kind of file, HEAD without a body, no caching and no
sniffing. Package audio plays under Khipu's playback session, like every sound.
"""

from __future__ import annotations

import hashlib
import json
import os

import pytest
from fastapi.testclient import TestClient

from khipu.server import create_app
from khipu.station_package import CONTRACT as PACKAGE_CONTRACT
from khipu.station_settings import CONTRACT as SETTINGS_CONTRACT

ORIGIN = "https://station-node.example-tailnet.ts.net"
SERVE = {"host": "station-node.example-tailnet.ts.net"}
OWNERS = {"oida": "http://127.0.0.1:5191"}
LOOPBACK = ("127.0.0.1", 50000)
SENTINEL = "OUTSIDE-THE-PACKAGES-CANARY"
AUDIO = b"RIFF" + bytes(60)
AUDIO_PATH = f"audio/{hashlib.sha256(AUDIO).hexdigest()}.wav"
BASE = "/api/owner/station/packages"


def write_package(directory, files: dict[str, bytes]) -> bytes:
    directory.mkdir(parents=True)
    rows = []
    for path, raw in files.items():
        (directory / path).parent.mkdir(parents=True, exist_ok=True)
        (directory / path).write_bytes(raw)
        rows.append({"path": path, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
    manifest = json.dumps(
        {
            "contract": PACKAGE_CONTRACT,
            "created_at": "2026-09-25T00:00:00+00:00",
            "session": {"key": "loop:x", "kind": "loop", "id": "x"},
            "producer": {"system": "Khipu"},
            "workspace": None,
            "audience": "local",
            "sharing": {},
            "counts": {},
            "cannot_establish": [],
            "files": rows,
        }
    ).encode()
    (directory / "manifest.json").write_bytes(manifest)
    return manifest


INDEXES = {"timeline.json": b"{}", "content.json": b"{}", "audio.json": b"{}"}


@pytest.fixture
def khipu(tmp_path, monkeypatch, station_transport_store):
    station = tmp_path / "workspace" / "station"
    feed = station / "feed"
    feed.mkdir(parents=True)
    (feed / "settings.json").write_text(
        json.dumps({"contract": SETTINGS_CONTRACT, "revision": 1, "enabled": True})
    )
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(station))
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>fixture</html>")
    app = create_app(static, owner_urls=OWNERS, tailnet_origins=(ORIGIN,))
    return dict(app=app, client=TestClient(app, client=LOOPBACK), packages=feed / "packages")


def test_the_station_routes_admit_this_machine_and_the_serve_origin_only(khipu):
    client = khipu["client"]
    assert client.get("/api/station/v1/hello").status_code == 200
    assert client.get("/api/station/v1/hello", headers=SERVE).status_code == 200
    assert (
        client.get("/api/station/v1/hello", headers={**SERVE, "origin": ORIGIN}).status_code == 200
    )
    foreign = {**SERVE, "origin": "https://elsewhere.example"}
    assert client.get("/api/station/v1/hello", headers=foreign).status_code == 403
    spoofed = TestClient(khipu["app"], client=("203.0.113.4", 1234))
    assert spoofed.get("/api/station/v1/hello", headers=SERVE).status_code == 403
    assert spoofed.get("/api/station/v1/hello").status_code == 403
    for path in (
        "/api/station/v1/hello",
        "/api/owner/station/settings",
        "/api/owner/station/status",
    ):
        for site in ("cross-site", "same-site"):
            assert client.get(path, headers={"sec-fetch-site": site}).status_code == 403, path
        assert client.get(path, headers={"sec-fetch-site": "same-origin"}).status_code == 200
    assert client.post("/api/owner/station/pairing", json={}).status_code == 404
    assert client.delete("/api/owner/station/pairing/pair_000000000000").status_code == 404


def test_a_package_serves_its_manifest_and_the_files_it_lists_only(khipu):
    client = khipu["client"]
    root = khipu["packages"]
    manifest = write_package(root / "p", {**INDEXES, AUDIO_PATH: AUDIO})
    (root / "p" / "secret.txt").write_text(SENTINEL)
    (root / "p" / "other.json").write_text(json.dumps(SENTINEL))
    (root / "station.local.json").write_text(json.dumps(SENTINEL))

    served = client.get(f"{BASE}/p/manifest.json")
    assert served.status_code == 200 and served.content == manifest
    assert served.headers["content-type"].startswith("application/json")
    assert served.headers["cache-control"] == "no-store"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"{BASE}/p/timeline.json").content == b"{}"
    for path in (
        "p/secret.txt",
        "p/other.json",
        "p/%2e%2e/station.local.json",
        "%2e%2e/station.local.json",
        "missing/manifest.json",
    ):
        response = client.get(f"{BASE}/{path}")
        assert response.status_code == 404, path
        assert SENTINEL not in response.text
    assert client.post(f"{BASE}/p/timeline.json").status_code in {404, 405}
    assert client.put(f"{BASE}/p/timeline.json").status_code in {404, 405}

    for path, size in (("manifest.json", len(manifest)), ("timeline.json", 2)):
        head = client.head(f"{BASE}/p/{path}")
        assert head.status_code == 200 and head.content == b""
        assert head.headers["content-length"] == str(size)

    assert client.get(f"{BASE}/p/{AUDIO_PATH}").status_code == 403  # no playback session
    assert client.head(f"{BASE}/p/{AUDIO_PATH}").status_code == 403
    client.post("/api/owner/playback-session", headers={"origin": "http://testserver"})
    audio = client.get(f"{BASE}/p/{AUDIO_PATH}")
    assert audio.status_code == 200 and audio.content == AUDIO
    assert audio.headers["content-type"] == "audio/wav"
    assert client.get(f"{BASE}/p/audio/{'0' * 64}.wav").status_code == 404  # not listed

    cross = client.get(f"{BASE}/p/manifest.json", headers={"sec-fetch-site": "cross-site"})
    assert cross.status_code == 403
    assert client.get(f"{BASE}/p/manifest.json", headers=SERVE).status_code == 200
    assert [row["name"] for row in client.get(BASE).json()["packages"]] == ["p"]


def test_package_files_refuse_a_symlink_at_every_component_and_oversized_files(khipu, tmp_path):
    client = khipu["client"]
    root = khipu["packages"]
    outside = tmp_path / "outside"
    manifest = write_package(outside, {**INDEXES, AUDIO_PATH: AUDIO})
    (outside / "content.json").write_text(json.dumps(SENTINEL))
    write_package(root / "safe", INDEXES)

    write_package(root / "file-link", INDEXES)
    (root / "file-link" / "content.json").unlink()
    (root / "file-link" / "content.json").symlink_to(outside / "content.json")
    (root / "manifest-link").mkdir()
    (root / "manifest-link" / "manifest.json").symlink_to(outside / "manifest.json")
    (root / "directory-link").symlink_to(outside)
    write_package(root / "audio-link", INDEXES)
    (root / "audio-link" / "manifest.json").write_bytes(manifest)
    for path in INDEXES:
        (root / "audio-link" / path).write_bytes((outside / path).read_bytes())
    (root / "audio-link" / "audio").symlink_to(outside / "audio")
    write_package(root / "large", INDEXES)
    with open(root / "large" / "content.json", "wb") as handle:
        handle.truncate(32 * 1024 * 1024 + 1)
    (root / "large-manifest").mkdir()
    (root / "large-manifest" / "manifest.json").write_bytes(b" " * (1024 * 1024 + 1))

    client.post("/api/owner/playback-session", headers={"origin": "http://testserver"})
    assert client.get(f"{BASE}/safe/content.json").status_code == 200
    for path in (
        "file-link/content.json",
        "manifest-link/manifest.json",
        "directory-link/manifest.json",
        "directory-link/content.json",
        f"audio-link/{AUDIO_PATH}",
        "large/content.json",
        "large-manifest/manifest.json",
    ):
        response = client.get(f"{BASE}/{path}")
        assert response.status_code == 404, path
        assert SENTINEL not in response.text

    # The packages directory itself may not be a link either.
    real = root.with_name("packages-real")
    os.rename(root, real)
    root.symlink_to(real)
    assert client.get(f"{BASE}/safe/content.json").status_code == 404


def test_the_station_page_is_served_to_this_machine_and_the_serve_origin_only(tmp_path):
    static = tmp_path / "public"
    static.mkdir()
    (static / "index.html").write_text("<html>fixture</html>")
    app = create_app(static, tailnet_origins=(ORIGIN,))
    for public, address, headers, status in [
        (False, "127.0.0.1", {}, 200),
        (False, "127.0.0.1", SERVE, 200),
        (True, "127.0.0.1", {}, 404),
        (False, "203.0.113.4", {}, 404),
    ]:
        served = app if not public else create_app(static, public_only=True)
        with TestClient(served, client=(address, 1234)) as client:
            response = client.get("/station?mode=replay", headers=headers)
            assert response.status_code == status, (public, address, headers)
