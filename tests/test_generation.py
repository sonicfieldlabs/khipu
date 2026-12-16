import pytest
from fastapi.testclient import TestClient

from khipu import generation, listening
from khipu.server import create_app

pytestmark = pytest.mark.usefixtures("station_transport_store")


def test_generation_private_fixed_routes_and_origin(monkeypatch):
    assert TestClient(create_app()).get("/api/owner/generation/library").status_code == 404
    calls = []

    def send(origin, path, **kwargs):
        calls.append((path, kwargs))
        if path == "/models":
            return {
                "providers": [dict(id="stable_audio_mlx", available=True, ready_models=["sm-sfx"])]
            }
        if path == "/workspace/capabilities":
            return {
                "generators": [
                    {
                        "id": "sm-sfx",
                        "provider": "stable_audio_mlx",
                        "model": "sm-sfx",
                        "available": True,
                    }
                ]
            }
        return {"status": "ready"}

    monkeypatch.setattr(generation, "owner_request", send)
    c = TestClient(create_app(owner_urls={"germ": "http://127.0.0.1:5192"}))
    assert c.post("/api/owner/generation/models/load", json={"model": "sm-sfx"}).status_code == 200
    assert calls[-1][0] == "/models/load"
    assert (
        c.post(
            "/api/owner/generation/render",
            json={},
            headers={"Origin": "https://foreign.test"},
        ).status_code
        == 403
    )
    assert c.post("/api/owner/generation/models/arbitrary", json={}).status_code == 404
    assert (
        c.post("/api/owner/generation/models/load", json={"model": "../../evil"}).status_code == 400
    )


def test_audio_range_and_upstream_escape(monkeypatch, tmp_path):
    root = tmp_path / "audio"
    root.mkdir()
    path = root / "test.wav"
    path.write_bytes(b"RIFF" + b"0" * 100)
    monkeypatch.setenv("GERM_OUTPUT_DIR", str(root))
    monkeypatch.setattr(generation, "owner_request", lambda *args, **kw: {"path": str(path)})
    c = TestClient(create_app(owner_urls={"germ": "http://127.0.0.1:5192"}))
    assert (
        c.post("/api/owner/playback-session", headers={"origin": "http://testserver"}).status_code
        == 200
    )
    result = c.get("/api/owner/generation/audio/" + "a" * 64, headers={"Range": "bytes=0-3"})
    assert result.status_code == 206
    assert result.content == b"RIFF"
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"secret")
    monkeypatch.setattr(generation, "owner_request", lambda *args, **kw: {"path": str(outside)})
    assert c.get("/api/owner/generation/audio/" + "a" * 64).status_code == 404


@pytest.mark.parametrize("kind", ["library", "simulated"])
def test_library_listening_resolves_sound_then_requests_retained_window(monkeypatch, kind):
    calls = []

    def send(origin, path, **kw):
        import json

        body = json.loads(kw["data"]) if kw.get("data") else None
        calls.append((path, body))
        if path.endswith("/resolve"):
            return {
                "path": "/allowed/sound.wav",
                "sha256": "9" * 64,
                "sound_id": "sound_parent",
                "receipt": {"simulated": {"source_type": "designed"}},
            }
        if path == "/listening/options":
            return {
                "route_presets": [{"id": "basic", "enabled_by_default": True, "moss_passes": []}],
                "controls": {"modes": []},
            }
        return {"status": "listened"}

    monkeypatch.setattr(listening, "owner_request", send)
    c = TestClient(
        create_app(
            owner_urls={
                "germ": "http://127.0.0.1:5192",
                "oida": "http://127.0.0.1:5191",
            }
        )
    )
    result = c.post(
        "/api/owner/listening/run",
        json={
            "kind": kind,
            "ref": "a" * 64,
            "label": "Sound",
            "start_seconds": 2.0,
        },
    )
    assert result.status_code == 200, result.text
    path, body = calls[-1]
    assert path == "/gateway/listen-window"
    assert body["path"] == "/allowed/sound.wav"
    assert body["expected_source_sha256"] == "9" * 64
    assert body["start_seconds"] == 2.0 and body["seconds"] == 10.0
    assert body["retain_library_audio"] is True
    assert body["library_parent_sound_id"] == "sound_parent"
    assert body["source_type"] == "file"
    resolve_path = (
        ("/workspace/simulated/sources/" if kind == "simulated" else "/library/audio/")
        + "a" * 64
        + "/resolve"
    )
    assert any(path == resolve_path for path, _ in calls)
    if kind == "simulated":
        assert result.json()["designed_source"]["simulated"]["source_type"] == "designed"


def test_job_status_survives_gateway_restart_via_germ_receipt(monkeypatch):
    from fastapi import HTTPException

    def send(origin, path, **kwargs):
        if not path.endswith("/receipt"):
            raise HTTPException(404, "job not found")
        return {
            "job_id": "old-job",
            "contract": "germ/job-lifecycle/v0.1",
            "status": "done",
            "metrics": {"execution_state": "settled"},
        }

    monkeypatch.setattr(generation, "owner_request", send)
    c = TestClient(create_app(owner_urls={"germ": "http://127.0.0.1:5192"}))
    value = c.get("/api/owner/generation/jobs/old-job").json()
    assert value["status"] == "done"
    assert value["metrics"]["receipt_ready"] is True


def test_research_origin_artifact_and_hash_boundary(monkeypatch, tmp_path):
    import hashlib

    identifier = "a" * 32
    root = tmp_path / "output"
    folder = root / "metadata/research" / identifier
    folder.mkdir(parents=True)
    path = folder / "notes.json"
    path.write_text('{"notes":[]}')
    monkeypatch.setenv("GERMINATOR_OUTPUT_DIR", str(root))
    monkeypatch.delenv("GERM_OUTPUT_DIR", raising=False)
    location = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    monkeypatch.setattr(generation, "owner_request", lambda *a, **kw: location)
    c = TestClient(create_app(owner_urls={"germ": "http://127.0.0.1:5192"}))
    base = f"/api/owner/generation/research/jobs/{identifier}/artifacts/"
    assert (
        c.post(
            "/api/owner/generation/research/run",
            json={},
            headers={"Origin": "https://foreign.test"},
        ).status_code
        == 403
    )
    assert c.get(base + "notes.json").json() == {"notes": []}
    assert c.get(base + "manifest.json").status_code == 404
    path.write_text("changed")
    assert c.get(base + "notes.json").status_code == 409
    location["path"] = str(tmp_path / "outside.json")
    assert c.get(base + "notes.json").status_code == 404


def test_matching_durable_job_only():
    from fastapi import HTTPException

    from khipu.job_status import read_generation_job, settled_job

    def read(path):
        if not path.endswith("/receipt"):
            raise HTTPException(404)
        return dict(
            contract="germ/job-lifecycle/v0.1",
            job_id="match",
            status="done",
            metrics={"execution_state": "settled"},
        )

    assert settled_job(read_generation_job(read, "match"))
    with pytest.raises(HTTPException, match="different job"):
        read_generation_job(read, "mismatch")
    for state in ("interrupted", "unknown", "future", "cancellation_requested"):
        assert not settled_job(
            dict(status="done", metrics=dict(execution_state=state, receipt_ready=True))
        )


def test_library_source_must_still_match_selection():
    from fastapi import HTTPException

    for digest in (None, "a" * 64):
        with pytest.raises(HTTPException):
            listening.resolved_digest({"sha256": digest}, "b" * 64)


def test_only_ready_checkpoint_and_supported_operations_can_render(monkeypatch):
    from fastapi import FastAPI

    from khipu.federation import _generation_rows

    provider = dict(id="ace_step", available=True, ready_models=["other"])
    controls = dict(
        operations=["generate", "inpaint"],
        min_duration=10,
        max_duration=30,
        fixed=dict(steps=8, cfg_scale=1),
        constraints=dict(negative_prompt=False, max_prompt_chars=512, max_inpaint_ranges=1),
    )
    entry = dict(
        id="ace-turbo",
        provider="ace_step",
        model="acestep-v15-turbo",
        available=True,
        capability=dict(
            identity=dict(provider="ace_step", model="acestep-v15-turbo"),
            state=dict(available=True),
            controls=controls,
        ),
        operations=["generate", "variation", "inpaint"],
    )
    assert _generation_rows(dict(generators=[entry]))[0]["capability"]["controls"] == controls
    queue = dict(outstanding=0, capacity=2)
    renders = []

    def send(origin, path, **kwargs):
        if path == "/workspace/capabilities":
            return dict(generators=[entry])
        if path == "/models":
            return dict(providers=[provider])
        if path == "/jobs/status":
            return queue
        assert path == "/workspace/render"
        renders.append(kwargs["data"])
        return dict(jobs=[])

    monkeypatch.setattr(generation, "owner_request", send)
    app = FastAPI()
    app.include_router(generation.build_router(dict(germ="http://127.0.0.1:5192")))
    client = TestClient(app)

    def submit(**patch):
        body = dict(model="ace-turbo", mode="prompt", duration=12, prompt="pulse")
        return client.post("/api/owner/generation/render", json={**body, **patch})

    assert submit().status_code == 409
    provider["ready_models"] = [entry["model"]]
    for invalid in [
        dict(duration=31),
        dict(steps=9),
        dict(cfg_scale=2),
        dict(negative_prompt="x"),
        dict(mode="audio", edit="variation"),
        dict(mode="audio", edit="inpaint", inpaint_ranges=[[0, 1], [2, 3]]),
        dict(prompt="x" * 513),
    ]:
        assert submit(**invalid).status_code == 422
    queue.update(outstanding=2)
    assert submit().status_code == 409
    queue.update(outstanding=0)
    assert submit(model="missing").status_code == 409
    assert not renders
    assert submit().status_code == 200
    entry["capability"]["usage"] = dict(execution="external", confirmation_required=True)
    assert submit(confirmed=True).status_code == 409 and len(renders) == 1
