# ruff: noqa: F811
import pytest
from fastapi.testclient import TestClient
from test_station_feed import share, world  # noqa: F401

from khipu.package_reader import build_reader
from khipu.station_package import build


def test_reader_is_a_frozen_escaped_copy_with_no_control_or_external_ingress(world, tmp_path):
    service = world["service"]
    share(world)
    package = tmp_path / "reader-package"
    build(service, "swarm:swarm-synthetic", package, include_audio=False)
    clock = [0.0]
    app = build_reader(package, clock=lambda: clock[0])
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1")
    response = client.get("/")
    assert response.status_code == 200 and "Listening package reader" in response.text
    assert "form-action 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"
    assert client.post("/api/owner/listen", json={}).status_code == 405
    assert client.get("/api/owner/capabilities").status_code == 404
    assert client.get("/", headers={"origin": "https://foreign.example"}).status_code == 403
    assert client.get("/", headers={"host": "attacker.example"}).status_code == 403
    remote = TestClient(app, client=("203.0.113.1", 50000), base_url="http://127.0.0.1")
    assert remote.get("/").status_code == 403
    # No filesystem reads after the frozen, verified snapshot.
    (package / "content.json").write_text("malicious replacement")
    assert client.get("/").text == response.text
    clock[0] = 31
    assert client.get("/").status_code == 410


def test_reader_refuses_unapproved_audiences_and_package_tampering(world, tmp_path):
    service = world["service"]
    share(world)
    package = tmp_path / "reader-package"
    build(service, "swarm:swarm-synthetic", package, include_audio=False)
    with pytest.raises(ValueError):
        build_reader(package, audience="public")
    with pytest.raises(ValueError):
        build_reader(package, audience="editorial")
    (package / "content.json").write_text("{}")
    with pytest.raises(ValueError):
        build_reader(package)
