"""A running Khipu admits only its loopback names and its Tailnet origins, never the test host."""

from fastapi.testclient import TestClient

import khipu.server
from khipu.server import create_app


def test_the_test_host_is_admitted_only_under_test(monkeypatch):
    with TestClient(create_app()) as client:
        assert client.get("/runtime.json").status_code == 200
    monkeypatch.setattr(khipu.server, "TEST_HOSTS", ())
    with TestClient(create_app()) as client:
        assert client.get("/runtime.json").status_code == 400
        assert client.get("/runtime.json", headers={"host": "127.0.0.1"}).status_code == 200
