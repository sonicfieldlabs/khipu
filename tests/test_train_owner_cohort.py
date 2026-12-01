"""Installed-owner transport qualification; deterministic audio, no model weights."""

import hashlib
import json
import time
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from khipu import owner_binding
from khipu.compatibility import legacy_environment_names
from khipu.train.service import Train
from khipu.workspace import WorkspaceRegistry


def test_train_transport_reaches_the_supervised_owner_with_its_real_binding(tmp_path, monkeypatch):
    server = pytest.importorskip("oida.server", reason="run in the installed research cohort")
    registry = WorkspaceRegistry(tmp_path / "workspaces", tmp_path / "trials")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="cohort-fixture")
    for name, value in {
        "KHIPU_WORKSPACE_ID": context.id,
        "KHIPU_WORKSPACE_GENERATION": context.generation,
        "OIDA_DATA_DIR": context.paths["oida"],
        "OIDA_AUDIO_DIR": context.paths["oida_audio"],
        "OIDA_TRIAL_DIR": context.trial_root,
        "AKOUSMATA_PATH": context.paths["akousmata"],
        "OIDA_MOSS_PREWARM": "0",
        "OIDA_JOBS_WORKER": "0",
        "AKOUSMATA_WATCHER": "0",
    }.items():
        monkeypatch.setenv(name, str(value))
        for legacy in legacy_environment_names(name) if name.startswith("KHIPU_") else ():
            monkeypatch.setenv(legacy, str(value))
    app = server.create_app(profile="stub")
    origin = "http://127.0.0.1:8765"
    owner = TestClient(app, base_url=origin)
    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        stream.writeframes(b"\0\0" * 8000)
    request = dict(
        path=str(path),
        privacy_mode="incognito",
        raw_audio_policy="not_stored",
        source_type="file",
        expected_source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    assert owner.post("/listen-event", json=request).status_code == 409

    class Identity:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, limit):
            return json.dumps(owner.get("/owner/identity").json()).encode()[:limit]

    class Opener:
        def open(self, *args, **kwargs):
            return Identity()

    owner_binding.configure({"oida": origin}, context)
    monkeypatch.setattr(owner_binding, "build_opener", lambda *args: Opener())
    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.ASGITransport(app=app), **kw)
    )
    try:
        headers = owner_binding.admission_headers(origin, "/listen-event")
        response = Train(None, None)._request_listening(
            origin, request, headers, time.monotonic() + 30
        )
        assert response.status_code == 200, response.text
        assert response.json()["listening_event"]["privacy_mode"] == "incognito"
    finally:
        owner.close()
        owner_binding.configure({}, None)
