import json
import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from khipu import __version__
from khipu.runtime_identity import snapshot
from khipu.server import create_app


def test_identity_is_private_path_free_and_version_matches():
    root = Path(__file__).parents[1]
    assert __version__ == tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    assert __version__ == json.loads((root / "package.json").read_text())["version"]
    value = snapshot()
    assert len(value["source_sha256"]) == 64 and value["source_files"] > 0
    assert str(root) not in json.dumps(value)
    assert "not in-memory code" in value["scope"]


def test_runtime_identity_is_fixed_at_app_construction(monkeypatch):
    from khipu import runtime_identity

    monkeypatch.setattr(runtime_identity, "snapshot", lambda: {"source_sha256": "initial"})
    app = create_app()
    monkeypatch.setattr(runtime_identity, "snapshot", lambda: {"source_sha256": "changed"})
    with TestClient(app) as client:
        response = client.get("/runtime.json")
    assert response.json()["identity"] == {"source_sha256": "initial"}
    assert response.headers["cache-control"] == "no-store"


def test_dependency_identity_fits_the_frontend_runtime_limit():
    with TestClient(create_app()) as client:
        response = client.get("/runtime.json")
    assert response.status_code == 200
    assert len(response.content) <= 4096
    identity = response.json()["identity"]
    assert "akouo-contract" in identity["distribution_versions"]
    assert identity["local_packages"]["status"] == "verified"
