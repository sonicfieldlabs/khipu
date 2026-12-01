"""What one listen-reason-decide cycle costs, and where it is recorded (Phase 3, 24 Sept 2026).

A cycle listed GERM's whole library up to three times (10-14 s each) to find one clip, and
nothing said where a listening's time went beyond the model's own generation.
"""

from __future__ import annotations

import pytest

from khipu.control import Start
from khipu.situated import ChainLibrary, retained_clip


def test_a_run_keeps_the_owner_timings_of_its_listening(service):
    from conftest import options

    s, _, _, _ = service
    timings = {
        "contract": "oida/listen-timings/v1",
        "total_ms": 5200,
        "stages": [{"stage": "model_load", "ms": 3100}, {"stage": "generate", "ms": 1900}],
    }

    def listen(source, *, operation_id):
        return {"result": {"listening_event": {"akousma_id": "akm_run"}, "timings": timings}}

    s.listen = listen
    s.start(Start(request_id="timed", options=options()))
    s.thread.join(5)
    recorded = s.get("timed")["results"]["listening_timings"]
    assert recorded["total_ms"] == 5200 and recorded["stages"][0]["stage"] == "model_load"


def test_a_preserved_run_asks_for_its_clip_instead_of_listing_the_library(service):
    from conftest import options

    s, _, _, _ = service
    original = s.call
    paths = []

    def call(owner, path, payload=None, **kwargs):
        paths.append(path)
        return original(owner, path, payload, **kwargs)

    s.call = call
    s.start(
        Start(
            request_id="preserved",
            options=options(memory="record_audio", retention_mode="preserve"),
        )
    )
    s.thread.join(5)
    run = s.get("preserved")
    assert "/workspace/library/by-memory/akm_run" in paths
    assert "/workspace/library" not in paths
    assert run["retention_receipt"]["status"] == "retained"


def test_a_chain_reads_the_library_once_until_it_generates_or_a_minute_passes(monkeypatch):
    reads = []

    def call(owner, path, **kwargs):
        reads.append(path)
        return {"items": [{"key": "a" * 64}]}

    library = ChainLibrary(call)
    for _ in range(4):
        library.items(0)
    assert len(reads) == 1
    library.items(1)
    assert len(reads) == 2, "a generation adds sounds, so the next step reads again"
    import khipu.situated as situated

    later = situated.time.monotonic() + ChainLibrary.TTL_SECONDS + 1
    monkeypatch.setattr(situated.time, "monotonic", lambda: later)
    library.items(1)
    assert len(reads) == 3


@pytest.mark.parametrize("found", [True, False])
def test_retained_clip_names_one_record(found):
    asked = []

    def call(owner, path, **kwargs):
        asked.append((owner, path))
        return {"items": [{"key": "b" * 64, "memory_ids": ["akm:1"]}] if found else []}

    clip = retained_clip(call, "akm:1")
    assert asked == [("germ", "/workspace/library/by-memory/akm%3A1")]
    assert (clip["key"] == "b" * 64) if found else clip is None


def test_owner_calls_are_profiled_by_shape_without_record_names():
    from khipu import owner_timing

    profile = owner_timing.begin()
    import time as clock

    started = clock.perf_counter()
    owner_timing.observe(
        "germ", "/workspace/library/by-memory/akm_01M3AQK5M4VMWY548ZQMQX7ANR", started
    )
    owner_timing.observe(
        "germ", "/workspace/library/by-memory/akm_01M3AQK5M4VMWY548ZQMQX7ANX", started, 3.0
    )
    summary = profile.end()
    assert summary["count"] == 2 and summary["identity_checks"] == 1
    assert summary["by_path"][0]["path"] == "/workspace/library/by-memory/:id"
    assert "akm_01M3" not in str(summary)
    started = clock.perf_counter()
    owner_timing.observe("germ", "/after", started)  # outside a run: nothing is kept
    assert profile.summary()["count"] == 2


def test_oida_is_sent_only_the_situated_fields_it_defines():
    """24 Sept: a program's limits carried `deadline` into Oída's strict boundaries; every
    discovery decision was refused with a 422, and more than seven comparisons would be too."""
    from khipu.situated import OIDA_BOUNDARY_KEYS, situated_request

    request = dict(
        request_id="r",
        settings=dict(
            enabled=True, boundaries=dict(time_seconds=900, scope="discovery", deadline="cancel")
        ),
        comparison_ids=[f"akm_{i}" for i in range(8)],
    )
    sent = situated_request(request)
    assert sent["settings"]["boundaries"] == {"time_seconds": 900, "scope": "discovery"}
    assert sent["comparison_ids"] == [f"akm_{i}" for i in range(1, 8)]
    assert request["settings"]["boundaries"]["deadline"] == "cancel", (
        "Khipu's own copy is untouched"
    )
    assert "deadline" not in OIDA_BOUNDARY_KEYS
