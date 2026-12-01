import pytest
from fastapi.testclient import TestClient

from khipu.owners import checked_origin
from khipu.server import create_app


def test_owner_controls_are_opt_in_and_public_only_refuses_them():
    assert TestClient(create_app()).get("/api/owner/capabilities").status_code == 404
    with pytest.raises(ValueError, match="Public-only"):
        create_app(public_only=True, owner_urls={"germ": "http://127.0.0.1:1"})


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org",
        "http://192.168.1.2:1",
        "http://127.0.0.1:1/path",
        "http://user:pass@localhost:1",
        "http://localhost:1/?query=1",
    ],
)
def test_proxy_has_no_arbitrary_remote_surface(url):
    with pytest.raises(ValueError):
        checked_origin(url)


def test_capabilities_list_owners_and_no_generic_proxy_exists():
    client = TestClient(create_app(owner_urls={"germ": "http://127.0.0.1:1"}))
    value = client.get("/api/owner/capabilities").json()
    assert value["owners"] == ["germ"]
    assert value["public_execution"] is False
    # Retired generic operations are gone; unknown owner paths fall through to 404.
    for path in ("/api/owner/voice", "/api/owner/bundle", "/api/owner/not-allowed"):
        assert client.post(path, json={}).status_code == 404
    with pytest.raises(ValueError, match="Unknown owner"):
        create_app(owner_urls={"mystery": "http://127.0.0.1:1"})
