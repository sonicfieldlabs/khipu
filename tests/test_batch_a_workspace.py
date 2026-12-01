"""Batch A requests pass the real workspace middleware with disposable owner fixtures."""

import hashlib
import json
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from khipu import generation, memory, source_inputs
from khipu.server import create_app
from khipu.workspace import WorkspaceRegistry


@pytest.fixture
def workspace_client(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "operator", tmp_path / "trials")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="g1")
    root = context.paths["akousmata"] / "exports"
    root.mkdir(parents=True, exist_ok=True)
    archive = root / ("bundle-" + "a" * 24 + ".zip")
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("fixture.json", '{"evidence_class":"fixture"}')
    monkeypatch.setenv("AKOUSMATA_PATH", str(context.paths["akousmata"]))
    calls = []

    def owner(origin, path, **kwargs):
        calls.append((path, kwargs))
        if path == "/api/bundles/export":
            return {
                "archive": str(archive),
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            }
        if path == "/workspace/spectral/sources":
            return {"sources": []}
        if path.startswith("/workspace/spectral/"):
            return {"job_id": "fixture-job"}
        if path.endswith("/stop"):
            return {"id": "a" * 32, "active": False}
        raise AssertionError(f"Unexpected owner call: {path}")

    for module in (generation, memory, source_inputs):
        monkeypatch.setattr(module, "owner_request", owner)
    app = create_app(
        owner_urls={
            "germ": "http://127.0.0.1:5191",
            "akousmata": "http://127.0.0.1:5190",
            "oida": "http://127.0.0.1:8865",
        },
        workspace_registry=registry,
        workspace_context=context,
    )
    with TestClient(app) as client:
        yield client, context, calls, archive.read_bytes()


@pytest.mark.parametrize(
    "path,body,owner_path",
    [
        ("/api/owner/memory/export", {"record_ids": ["akm_fixture"]}, "/api/bundles/export"),
        (
            "/api/owner/generation/spectral/frame",
            {"selection": {"record_ref": "akm_fixture", "frame": 0}},
            "/workspace/spectral/frame",
        ),
        (
            "/api/owner/generation/spectral/audify",
            {"selection": {"record_ref": "akm_fixture", "series_id": "fixture"}},
            "/workspace/spectral/audify",
        ),
        ("/api/owner/sources/mic/" + "a" * 32 + "/stop", {}, "/inputs/" + "a" * 32 + "/stop"),
    ],
)
def test_workspace_actions_accept_current_identity_and_reject_stale(
    workspace_client, path, body, owner_path
):
    client, context, calls, archive = workspace_client
    for headers in (
        {},
        {"X-Khipu-Workspace": context.id, "X-Khipu-Generation": "old"},
        {"X-Khipu-Workspace": "ws_wrong", "X-Khipu-Generation": "g1"},
    ):
        assert client.post(path, json=body, headers=headers).status_code == 409
    assert calls == [], "rejected mutations must never reach an owner"
    headers = {"X-Khipu-Workspace": context.id, "X-Khipu-Generation": "g1"}
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["X-Khipu-Workspace"] == context.id
    assert response.headers["X-Khipu-Generation"] == "g1"
    assert "no-store" in response.headers["Cache-Control"]
    assert calls[0][0] == owner_path
    if path.endswith("/export"):
        assert response.headers["content-type"] == "application/zip"
        assert response.content == archive
    elif "spectral/" in path:
        assert json.loads(calls[0][1]["data"]) == body
    else:
        assert calls[0][1]["data"] == b"{}"
    before = len(calls)
    assert (
        client.post(
            path, json=body, headers={**headers, "Origin": "https://other.test"}
        ).status_code
        == 403
    )
    assert len(calls) == before


def test_spectral_source_read_has_current_workspace_identity(workspace_client):
    client, context, calls, _ = workspace_client
    response = client.get("/api/owner/generation/spectral/sources")
    assert response.status_code == 200 and response.json() == {"sources": []}
    assert response.headers["X-Khipu-Workspace"] == context.id
    assert calls[0][0] == "/workspace/spectral/sources"
    assert calls[0][1]["response_limit"] == 2 * 1024 * 1024
