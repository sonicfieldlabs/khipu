import json
import wave

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu import folders, listening, source_inputs
from khipu.signal_directory import Directory


@pytest.fixture
def sounds(tmp_path, monkeypatch):
    root = tmp_path / "sounds"
    root.mkdir()
    monkeypatch.setenv("LISTENINGSTACK_FOLDER_ROOTS", str(root))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    for name in ("b.wav", "a.wav", ".hidden.wav"):
        with wave.open(str(root / name), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * 8000)
    return root


def test_folder_frozen_bytes_sweeps_and_changed_file(sounds):
    indexed = folders.refresh(sounds)
    assert [r["name"] for r in indexed["files"]] == ["a.wav", "b.wav"]
    assert indexed["files"][0]["sample_rate"] == 8000
    sweep = dict(mode="random_file", membership=indexed["membership"], seed=42)
    first = [folders.sweep_selection(sweep, i, 0.5) for i in range(8)]
    assert first == [folders.sweep_selection(sweep, i, 0.5) for i in range(8)]
    sweep.update(mode="random_window", membership=indexed["membership"][:1])
    assert 0 <= folders.sweep_selection(sweep, 0, 0.5)["start_seconds"] <= 0.5
    reference = "folder:" + indexed["membership"][0]
    with folders.frozen(reference) as (path, row):
        assert open(path, "rb").read() == (sounds / "a.wav").read_bytes()
        assert row["duration"] == 1
    (sounds / "a.wav").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        with folders.frozen(reference):
            pass
    assert folders.refresh(sounds)["membership"] != indexed["membership"]
    assert folders.entry(indexed["membership"][0])["sha256"]  # old plan identity retained


def test_folder_rejects_escapes_fifo_and_bounds(sounds, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="allowed"):
        folders.refresh(tmp_path)
    (sounds / "escape.wav").symlink_to(tmp_path / "secret.wav")
    (tmp_path / "secret.wav").write_bytes(b"secret")
    import os

    os.mkfifo(sounds / "pipe.wav")
    assert folders.refresh(sounds)["skipped"] == 2
    monkeypatch.setattr(folders, "SCAN_BYTES", 20000)
    assert len(folders.refresh(sounds)["files"]) == 1
    monkeypatch.setattr(folders, "MAX_BYTES", 10)
    assert folders.refresh(sounds)["files"] == []


def test_folder_execution_rechecks_and_clamps_before_owner(sounds, monkeypatch):
    reference = "folder:" + folders.refresh(sounds)["membership"][0]
    seen = []

    def owner(origin, path, **kwargs):
        if path == "/listening/options":
            return dict(
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=[])],
                controls=dict(modes=[]),
            )
        seen.append(json.loads(kwargs["data"]))
        assert not seen[-1]["path"].startswith("folder:")
        return dict(status="listened")

    monkeypatch.setattr(listening, "owner_request", owner)
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    result = router.execute_selection(
        listening.Selection(kind="file", ref=reference, label="a", seconds=10.0, start_seconds=0.5)
    )
    assert seen[0]["seconds"] == 0.5
    assert result["folder_receipt"]["effective_seconds"] == 0.5


def test_directory_cache_limits_and_search_has_no_clicks():
    class Fetcher:
        def __init__(self):
            self.calls = []

        def json(self, url, **kwargs):
            self.calls.append(url)
            return [
                dict(
                    name="Radio",
                    homepage="https://station.org",
                    url_resolved="https://station.org/live.mp3",
                    stationuuid="a" * 36,
                    codec="MP3",
                    hls=0,
                ),
                dict(name="HLS", codec="AAC", hls=1),
            ]

    fetcher = Fetcher()
    directory = Directory(fetcher)
    directory.host = "https://de1.api.radio-browser.info"
    assert len(directory.search()["results"]) == 1
    assert directory.search()["cached"] is True
    assert len(fetcher.calls) == 1 and "/json/url/" not in fetcher.calls[0]
    with pytest.raises(HTTPException) as error:
        directory.search(name="different")
    assert error.value.status_code == 429


def test_registration_proxies_exact_owner_contract(monkeypatch):
    calls = []
    monkeypatch.setattr(
        source_inputs,
        "owner_request",
        lambda *args, **kw: calls.append((args, kw)) or {"id": "registered"},
    )
    app = FastAPI()
    app.include_router(source_inputs.build_router({"oida": "http://127.0.0.1:5191"}))
    client = TestClient(app)
    body = {"url": "https://radio.org/live", "consent": "granted", "retention": "temp_only"}
    assert client.post("/api/owner/sources/registered", json=body).status_code == 200
    assert calls[0][0][1] == "/sources/capture/register"
    assert json.loads(calls[0][1]["data"]) == body
    assert (
        client.post(
            "/api/owner/sources/registered", json=body, headers={"Origin": "https://elsewhere.org"}
        ).status_code
        == 403
    )


def test_folder_program_persists_membership_and_sweep_receipts(service, sounds):
    from conftest import options

    from khipu.operations import Limits
    from khipu.programs import Plan, ProgramService, Submit

    control, _, heard, _ = service
    indexed = folders.refresh(sounds)
    selected = options()
    selected.source = listening.Selection(
        kind="file",
        ref="folder:" + indexed["membership"][0],
        label="a.wav",
        model_id="instruct",
        folder_sweep=folders.FolderSweep(membership=indexed["membership"], seed=42),
    )
    plan = Plan(steps=[selected], kind="loop", cycles=3, limits=Limits(stop_when_stagnant=False))
    assert plan.folder_sweep.membership == indexed["membership"]
    assert plan.steps[0].source.folder_sweep is None
    programs = ProgramService(control)
    programs.start(Submit(request_id="folder-loop", plan=plan))
    programs.thread.join(5)
    result = programs.get("folder-loop")
    assert result["status"] == "complete", result
    expected = [indexed["membership"][i % 2] for i in range(3)]
    assert [source.ref for source in heard] == ["folder:" + key for key in expected]
    receipts = [e for e in result["events"] if e["type"] == "folder_sweep"]
    assert [e["selected"] for e in receipts] == ["folder:" + key for key in expected]
    assert result["plan"]["folder_sweep"]["seed"] == 42


def test_three_roles_keep_the_same_folder_snapshot(sounds):
    from conftest import options

    from khipu.swarm_recipes import recipes

    indexed = folders.refresh(sounds)
    selected = options()
    selected.source = listening.Selection(
        kind="file",
        ref="folder:" + indexed["membership"][0],
        label="folder",
        folder_sweep=folders.FolderSweep(membership=indexed["membership"], seed=12),
    )
    roles = recipes(
        selected,
        {
            "specialist_tasks": [
                {"id": task, "available": True} for task in ["tag_events", "track_beats"]
            ],
            "route_presets": [{"id": "signal", "enabled_by_default": True}],
        },
    )
    assert [role["role"] for role in roles] == ["field", "archive", "material"]
    assert all(role["folder_sweep"]["membership"] == indexed["membership"] for role in roles)
    assert all(role["folder_sweep"]["seed"] == 12 for role in roles)
