from __future__ import annotations

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu.updates import build_router, is_newer_version, parse_semver


def test_khipu_semver_helpers() -> None:
    assert parse_semver("v0.16.0") == (0, 16, 0)
    assert is_newer_version("0.16.0", "0.15.1") is True
    assert is_newer_version("0.15.1", "0.15.1") is False


def test_khipu_updates_check_available() -> None:
    app = FastAPI()
    app.include_router(build_router())
    client = TestClient(app)

    def fake_fetch(repo: str, timeout: float = 5.0):
        if repo.endswith("/khipu"):
            return {
                "tag_name": "v9.9.9",
                "html_url": "https://github.com/sonicfieldlabs/khipu/releases/tag/v9.9.9",
            }
        return {"tag_name": "v0.11.0"}

    with patch("khipu.updates.fetch_latest_release", side_effect=fake_fetch):
        res = client.get("/api/updates/check")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["update_available"] is True
    assert body["latest_version"] == "9.9.9"
    assert body["listening_stack_tag"] == "v0.11.0"


def test_khipu_updates_check_offline() -> None:
    app = FastAPI()
    app.include_router(build_router())
    client = TestClient(app)
    with patch("khipu.updates.fetch_latest_release", side_effect=OSError("offline")):
        res = client.get("/api/updates/check")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "unavailable"
    assert body["update_available"] is False
