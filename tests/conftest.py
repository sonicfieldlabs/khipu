"""Shared Control fixtures for the Central test suite."""

import copy
from types import SimpleNamespace

import pytest

import khipu.server
from khipu.control import RunOptions, RunService

# The test client's host; a running Khipu never admits it (khipu.server.TEST_HOSTS).
khipu.server.TEST_HOSTS = ("testserver",)


@pytest.fixture(autouse=True)
def isolated_workspace_binding():
    """A fixture app's workspace admission must not outlive its test."""
    from khipu.owner_binding import configure

    configure({}, None)
    yield
    configure({}, None)


def options(**changes):
    source = dict(
        kind="library",
        ref="a" * 64,
        label="Rain",
        model_id="instruct",
        route_preset="basic",
    )
    return RunOptions(source=source, **changes)


@pytest.fixture
def service(tmp_path, monkeypatch):
    calls = []
    seen = []
    record = {
        "akousma_id": "akm_run",
        "summary": "Rain on metal",
        "auditum": {"listenings": []},
    }

    def listen(source, *, operation_id):
        assert operation_id.startswith("control-")
        seen.append(source)
        return {"result": {"listening_event": {"akousma_id": "akm_run"}}}

    s = RunService(tmp_path, {}, listen)

    def follow(rid, source, **kwargs):
        calls.append(("oida", "/situated-chain", kwargs))
        return dict(
            id="chain_1",
            status="complete",
            record_id=rid,
            record_ids=[rid],
            decisions=[
                dict(
                    id="decision_1",
                    provider_id="local_structured",
                    model_id=None,
                    decision={"summary": "Metal roof resonance"},
                )
            ],
        )

    s.situated = SimpleNamespace(policy=lambda: dict(enabled=False, rules={}), follow=follow)

    @serves_by_memory
    def call(owner, path, payload=None, **kwargs):
        calls.append((owner, path, payload))
        if path == "/listening/options":
            return {
                "models": [{"id": "instruct", "available": True}],
                "route_presets": [
                    {
                        "id": "basic",
                        "enabled_by_default": True,
                        "moss_passes": ["caption"],
                    }
                ],
                "controls": {"modes": []},
            }
        if path.endswith("/resolve"):
            return {
                "sound_id": "source",
                "path": "/audio.wav",
                "sha256": "d" * 64,
                "duration": 10.0,
            }
        if path == "/reasoning/workspace/options":
            return {"providers": [{"id": "local_structured", "enabled": True}]}
        if path == "/workspace/capabilities":
            return {
                "generators": [
                    {
                        "id": m,
                        "available": True,
                        "operations": ["generate", "variation", "inpaint", "continue"],
                    }
                    for m in (
                        "sm-sfx",
                        "sm-music",
                        "medium",
                        "ace-turbo",
                        "synth-additive",
                        "synth-string",
                    )
                ]
            }
        if path == "/models":
            return {"providers": [{"id": "stable_audio_mlx", "available": True}]}
        if path == "/jobs/status":
            return {"capacity": 2, "outstanding": 0}
        if path == "/api/records/akm_run":
            return {"record": copy.deepcopy(record)}
        if path == "/reasoning/workspace/ask":
            return {"id": "reason_1"}
        if path == "/reasoning/workspace/state":
            return {
                "jobs": [
                    {
                        "id": "reason_1",
                        "status": "complete",
                        "conversation_id": "conv_1",
                    }
                ]
            }
        if path == "/reasoning/workspace/sessions/conv_1":
            return {"turns": [{"answer": "Metal roof resonance"}]}
        if path == "/workspace/library":
            return {"items": [{"key": "b" * 64, "sound_id": "clip", "memory_ids": ["akm_run"]}]}
        if path == "/workspace/render":
            return {"jobs": [{"job_id": "gen_1", "status": "queued"}]}
        if path == "/jobs/gen_1":
            return {"job_id": "gen_1", "status": "done"}
        if path == "/workspace/jobs/gen_1/sounds":
            return {"items": [{"key": "c" * 64, "sound_id": "generated"}]}
        if path == "/inputs/devices":
            return {"devices": [{"id": "0", "label": "Interface"}]}
        if path == "/inputs/start":
            return {"id": "d" * 32}
        if path.endswith("/status"):
            return {"state": "receiving", "active": True, "chunks": [{"duration": 10}]}
        if path.endswith("/stop"):
            return {}
        if path.endswith("/routing/options"):
            return {"providers": [{"id": "rules", "name": "Rules", "available": True}]}
        raise AssertionError(path)

    monkeypatch.setattr(s, "call", call)
    return s, calls, seen, record


@pytest.fixture
def station_transport_store(tmp_path, monkeypatch):
    """Direct owner panels now share the Central's durable admission latch."""
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "transport-store"))


def serves_by_memory(call):
    """Answer GERM's by-memory lookup from the same double's library listing, as GERM does."""
    import functools
    from urllib.parse import unquote

    prefix = "/workspace/library/by-memory/"

    @functools.wraps(call)
    def wrapped(owner, path, *args, **kwargs):
        if isinstance(path, str) and path.startswith(prefix):
            rid = unquote(path[len(prefix) :])
            listing = call(owner, "/workspace/library", *args, **kwargs) or {}
            items = [
                dict(
                    key=item["key"],
                    title=item.get("title") or "Retained listening audio",
                    memory_ids=[rid],
                    duration=item.get("duration"),
                )
                for item in listing.get("items", [])
                if rid in (item.get("memory_ids") or [])
            ][:1]
            return {"items": items, "count": len(items)}
        return call(owner, path, *args, **kwargs)

    return wrapped
