import copy
import threading

import pytest
from conftest import options
from fastapi import HTTPException
from fastapi.testclient import TestClient

from khipu.control import RunService, Start
from khipu.server import create_app


def test_run_reuses_listener_and_owners_in_order_with_lineage(service):
    s, calls, seen, record = service
    before = copy.deepcopy(record)
    req = Start(
        request_id="run_one",
        options=options(reasoning=True, generation="listening", direction="Slow and airy"),
    )
    s.start(req)
    s.thread.join(5)
    run = s.get("run_one")
    assert run["status"] == "complete", run
    assert [v["stage"] for v in run["steps"]] == [
        "source",
        "listening",
        "memory",
        "reasoning",
        "generation",
    ]
    assert run["results"]["sounds"][0]["sound_id"] == "generated"
    assert seen[0].retain_library_audio
    render = next(b for o, p, b in calls if p == "/workspace/render")
    assert render["record_ids"] == ["akm_run"] and render["reasoning_decision_id"] == "decision_1"
    assert render["reasoning_summary"] == "Metal roof resonance"
    reason = next(b for o, p, b in calls if p == "/situated-chain")
    assert reason["policy"]["context"] == {
        "sound": True,
        "memories": True,
        "web": False,
    }
    assert reason["allow_generation"] is False
    assert record == before
    s.start(req)
    assert len(seen) == 1
    with pytest.raises(HTTPException) as err:
        s.start(Start(request_id="run_one", options=options()))
    assert err.value.status_code == 409


def test_relistening_keeps_initial_account_when_final_subject_changes(service):
    s, _, _, record = service
    original_call = s.call

    def follow(rid, source, **kwargs):
        return dict(
            id="relistened",
            status="complete",
            record_id="akm_final",
            record_ids=[rid, "akm_final"],
            decisions=[],
        )

    def call(owner, path, payload=None, **kwargs):
        if path == "/api/records/akm_final":
            return {"record": {**record, "akousma_id": "akm_final"}}
        return original_call(owner, path, payload, **kwargs)

    s.situated.follow = follow
    s.call = call
    s.start(Start(request_id="initial-final", options=options(reasoning=True)))
    s.thread.join(5)
    run = s.get("initial-final")
    assert run["status"] == "complete", run
    assert run["results"]["listening_record_id"] == "akm_run"
    assert run["results"]["record_id"] == "akm_final"


def test_memory_only_skips_reasoning_generation_and_extra_clip(service):
    s, calls, seen, _ = service
    s.start(Start(request_id="record_only", options=options(memory="record")))
    s.thread.join(5)
    assert s.get("record_only")["status"] == "complete"
    assert s.get("record_only")["results"]["listening_record_id"] == "akm_run"
    assert not seen[0].retain_library_audio
    assert not any(p in {"/workspace/render", "/reasoning/workspace/ask"} for _, p, _ in calls)


def test_uncertain_listening_is_not_retried_after_restart(service):
    s, _, _, _ = service
    s.listen = lambda r, **kwargs: (_ for _ in ()).throw(TimeoutError("unknown outcome"))
    s.start(Start(request_id="timeout", options=options()))
    s.thread.join(5)
    assert s.get("timeout")["status"] == "needs_review"
    restored = RunService(s.root, {}, s.listen)
    assert restored.get("timeout")["status"] == "needs_review"
    assert restored.thread is None


def test_a_listening_its_owner_says_failed_ends_the_run_failed_not_for_review(service):
    """14 November 2026: the network went for a few minutes during a long session; Oída answered
    that the capture failed (its receipt finished, nothing published), and Khipu left the run
    for review, which held admission and ended the session. A known failure is a failed run."""
    from khipu.listening import OwnerFailed

    s, _, _, _ = service
    receipt = {
        "id": "control-x",
        "status": "failed",
        "reason": "acquisition or listening failed (TimeoutError: timed out)",
        "finished_at": "2026-11-14T02:45:52+00:00",
    }
    s.listen = lambda r, **kwargs: (_ for _ in ()).throw(OwnerFailed(receipt))
    s.start(Start(request_id="owner-failed", options=options()))
    s.thread.join(5)
    run = s.get("owner-failed")
    assert run["status"] == "failed", run
    assert run["results"]["listening_failure"]["owner_receipt"]["status"] == "failed"
    # A receipt that names a published record is not a known failure.
    s.listen = lambda r, **kwargs: (_ for _ in ()).throw(
        OwnerFailed({**receipt, "akousma_id": "akm_x"})
    )
    s.start(Start(request_id="owner-published", options=options()))
    s.thread.join(5)
    assert s.get("owner-published")["status"] == "needs_review"


@pytest.mark.parametrize(
    "case",
    [
        "acknowledged",
        "wrong_id",
        "published",
        "published_event",
        "wrong_contract",
        "running",
        "unavailable",
        "not_requested",
    ],
)
def test_cancelled_listening_requires_exact_settled_owner_receipt(service, case):
    s, _, _, _ = service
    original_call = s.call
    owner_reads = []

    def listen(source, **kwargs):
        if case != "not_requested":
            s.events["cancel-ack"].set()
        raise HTTPException(409, "operation cancelled; late output discarded")

    def call(owner, path, payload=None, **kwargs):
        if path.startswith("/operations/"):
            owner_reads.append(path)
            if case == "unavailable":
                raise HTTPException(503, "owner unavailable")
            receipt = {
                "contract": "oida/operation-receipt/v1",
                "id": path.rsplit("/", 1)[-1],
                "status": "cancelled",
            }
            if case == "wrong_id":
                receipt["id"] = "another-operation"
            if case == "published":
                receipt["akousma_id"] = "akm_retained"
            if case == "published_event":
                receipt["event_id"] = "evt_retained"
            if case == "wrong_contract":
                receipt["contract"] = "unknown"
            if case == "running":
                receipt["status"] = "running"
            return receipt
        return original_call(owner, path, payload, **kwargs)

    s.listen, s.call = listen, call
    s.start(Start(request_id="cancel-ack", options=options(memory="record")))
    s.thread.join(5)
    run = s.get("cancel-ack")
    assert run["status"] == ("stopped" if case == "acknowledged" else "needs_review")
    assert not run["results"].get("record_id")
    if case == "acknowledged":
        assert run["results"]["listening_cancellation"]["owner_receipt"]["status"] == "cancelled"
    if case == "not_requested":
        assert not owner_reads


def test_stop_preserves_completed_memory_and_prevents_next_step(service):
    s, calls, _, _ = service

    def listen(r, **kwargs):
        s.events["stop"].set()
        return {"result": {"listening_event": {"akousma_id": "akm_run"}}}

    s.listen = listen
    s.start(Start(request_id="stop", options=options(reasoning=True)))
    s.thread.join(5)
    run = s.get("stop")
    assert run["status"] == "stopped"
    assert run["results"]["record_id"] == "akm_run"
    assert not any(p == "/reasoning/workspace/ask" for _, p, _ in calls)


def test_second_run_refused_while_active(service):
    s, _, _, _ = service
    release = threading.Event()

    def listen(r, **kwargs):
        release.wait(3)
        return {"result": {"listening_event": {"akousma_id": "akm_run"}}}

    s.listen = listen
    try:
        s.start(Start(request_id="first", options=options()))
        with pytest.raises(HTTPException) as err:
            s.start(Start(request_id="second", options=options()))
        assert err.value.status_code == 409
    finally:
        release.set()
        s.thread.join(5)


def test_audio_variation_uses_new_capture_and_mac_session_closes(service):
    s, calls, seen, _ = service
    o = options(generation="audio")
    o.source.kind = "microphone"
    o.source.ref = "0"
    s.start(Start(request_id="mic", options=o))
    s.thread.join(5)
    assert s.get("mic")["status"] == "complete"
    assert seen[0].ref == "d" * 32
    assert any(p.endswith("/stop") for _, p, _ in calls)
    assert next(b for _, p, b in calls if p == "/workspace/render")["sound_keys"] == ["b" * 64]


def test_failed_reasoning_prevents_generation(service, monkeypatch):
    s, calls, _, _ = service
    monkeypatch.setattr(
        s.situated,
        "follow",
        lambda *a, **kw: dict(status="failed", error="provider unavailable"),
    )
    s.start(Start(request_id="fail", options=options(reasoning=True, generation="listening")))
    s.thread.join(5)
    assert s.get("fail")["status"] == "failed"
    assert s.get("fail")["results"]["record_id"] == "akm_run"
    assert not any(p == "/workspace/render" for _, p, _ in calls)


def test_presets_and_owner_boundary(tmp_path, monkeypatch):
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    client = TestClient(create_app(owner_urls={"oida": "http://127.0.0.1:5191"}))
    payload = dict(id="radio", name="Radio and listening", options=options().model_dump())
    assert client.post("/api/owner/control/presets", json=payload).status_code == 200
    assert client.get("/api/owner/control/state").json()["presets"] == [payload]
    assert (
        client.post(
            "/api/owner/control/presets",
            headers={"origin": "https://evil.test"},
            json=payload,
        ).status_code
        == 403
    )
    assert client.post("/api/owner/control/run", content="x" * (1024 * 1024 + 1)).status_code == 413
    assert client.post("/api/owner/control/run", json={}).status_code == 422
    assert (
        TestClient(create_app(public_only=True)).get("/api/owner/control/state").status_code == 404
    )
    restored = RunService(tmp_path / "control", {}, lambda r: None)
    assert restored.state()["presets"] == [payload]


def test_invalid_run_configuration_names_the_field_not_its_value(tmp_path, monkeypatch):
    # K-01/K-09 (29 Sept 2026): a bare "Extra inputs are not permitted" hid which field failed.
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "store"))
    client = TestClient(create_app(owner_urls={"oida": "http://127.0.0.1:5191"}))
    body = options().model_dump()
    body["decision"] = {"_revision": "secret-looking-value"}
    for path, payload in [
        ("/api/owner/control/plan/preview", body),
        ("/api/owner/control/run", {"request_id": "k09", "options": body}),
    ]:
        response = client.post(path, json=payload)
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert "decision._revision: Extra inputs are not permitted" in detail
        assert "secret-looking-value" not in detail


def test_stack_and_legacy_control_redirect_remain_private(tmp_path):
    (tmp_path / "index.html").write_text("<html>Control</html>")
    local = TestClient(create_app(tmp_path), client=("127.0.0.1", 1234))
    assert local.get("/stack").status_code == 200
    redirect = local.get("/control", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/stack#listening-run"
    assert local.get("/dashboard", follow_redirects=False).headers["location"] == "/stack"
    for client in [
        TestClient(create_app(tmp_path, public_only=True), client=("127.0.0.1", 1234)),
        TestClient(create_app(tmp_path), client=("203.0.113.4", 1234)),
    ]:
        assert client.get("/stack").status_code == 404
        assert client.get("/control").status_code == 404


def test_reconcile_reads_completed_generation_without_reexecution(service):
    s, calls, seen, _ = service
    s.start(Start(request_id="reconcile", options=options(generation="listening")))
    s.thread.join(5)
    run = s.get("reconcile")
    run["status"] = "failed"
    run["error"] = "Temporary result retrieval failure"
    run["results"].pop("sounds")
    s.save(run)
    before = len([p for _, p, _ in calls if p == "/workspace/render"])
    result = s.reconcile("reconcile")
    assert result["status"] == "complete" and len(result["results"]["sounds"]) == 1
    assert len(seen) == 1
    assert len([p for _, p, _ in calls if p == "/workspace/render"]) == before


def test_shared_generation_prompt_and_parameters_reach_owner(service):
    s, calls, _, _ = service
    s.start(
        Start(
            request_id="shared_prompt",
            options=options(
                generation="prompt",
                direction="A quiet glass resonance",
                duration=12,
                generation_steps=20,
                generation_guidance=2.5,
                generation_seed=42,
                generation_negative="speech",
            ),
        )
    )
    s.thread.join(5)
    assert s.get("shared_prompt")["status"] == "complete"
    render = next(payload for _, path, payload in calls if path == "/workspace/render")
    assert render["mode"] == "prompt" and render["prompt"] == "A quiet glass resonance"
    assert (
        render["steps"],
        render["cfg_scale"],
        render["seed"],
        render["negative_prompt"],
    ) == (20, 2.5, 42, "speech")


def test_shared_generation_uses_selected_library_parents(service):
    s, calls, _, _ = service
    parents = ["d" * 64, "e" * 64]
    s.start(
        Start(
            request_id="shared_audio",
            options=options(
                generation="audio",
                generation_audio_keys=parents,
                memory="record",
            ),
        )
    )
    s.thread.join(5)
    assert s.get("shared_audio")["status"] == "complete"
    render = next(payload for _, path, payload in calls if path == "/workspace/render")
    assert render["mode"] == "audio" and render["sound_keys"] == parents


def test_shared_generation_validation_matches_model_and_input_limits():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        options(generation="prompt", direction=" ")
    # T7: the hardcoded 120 s cap is gone; the deployment range is validated
    # at preflight against GERM's admitted range. sm-music's field bound is
    # 380 s, so a 121 s option no longer raises at the model level.
    with pytest.raises(ValidationError):
        options(generation_audio_keys=["not-a-sound-key"])
    assert options(generation_model="medium", duration=380).duration == 380


def test_completed_handles_are_released_and_receipts_remain(service):
    s, _, _, _ = service
    for i in range(4):
        s.start(Start(request_id=f"cleanup-{i}", options=options()))
        s.thread.join(5)
    assert not s.threads and not s.events and not s.guards
    assert len(s.index()) == 4 and s.get("cleanup-0")["status"] == "complete"


def test_generation_waits_for_settlement_and_receipt(monkeypatch):
    from khipu.control import RunService

    states = iter(
        [
            dict(
                status="cancelled",
                metrics=dict(execution_state="cancellation_requested"),
            ),
            dict(
                status="cancelled",
                metrics=dict(execution_state="settled", receipt_ready=False),
            ),
            dict(
                status="cancelled",
                metrics=dict(execution_state="settled", receipt_ready=True),
            ),
        ]
    )
    monkeypatch.setattr("khipu.control.time.sleep", lambda _: None)
    result = RunService.poll(None, lambda: next(states), {"done", "error", "cancelled"})
    assert result["metrics"]["receipt_ready"] is True


def test_new_generator_uses_shared_controls_and_keeps_saved_sa_parameters(service):
    s, calls, _, _ = service
    selected = options(
        generation="audio",
        generation_model="ace-turbo",
        generation_edit="inpaint",
        generation_ranges=[(2, 4)],
        generation_music={"bpm": 100},
        generation_steps=24,
        generation_guidance=3,
        generation_negative="noise",
        duration=10,
    )
    before = selected.model_dump()
    s.start(Start(request_id="ace_controls", options=selected))
    s.thread.join(5)
    assert s.get("ace_controls")["status"] == "complete"
    body = next(v for _, p, v in calls if p == "/workspace/render")
    assert body["model"] == "ace-turbo" and body["edit"] == "inpaint"
    assert body["inpaint_ranges"] == [(2, 4)] and body["music"] == {"bpm": 100}
    assert body["steps"] == 8 and body["cfg_scale"] == 1 and body["negative_prompt"] == ""
    assert selected.model_dump() == before


# --- T7: capability-driven duration validation and generation context --------


def test_preflight_validates_duration_against_the_germ_entry():
    from types import SimpleNamespace

    from conftest import options as make_options

    options = make_options(
        generation="prompt",
        generation_model="sm-sfx",
        duration=150,
        direction="Rain on glass, slowly changing",
    )
    calls = []

    def call(owner, path, payload=None, **kwargs):
        calls.append(path)
        if path == "/listening/options":
            return {
                "route_presets": [
                    dict(id="basic", name="Basic", moss_passes=["caption"], enabled_by_default=True)
                ],
                "controls": {"modes": []},
                "models": [{"id": "instruct", "available": True}],
            }
        if path == "/workspace/capabilities":
            return {
                "generators": [
                    dict(
                        id="sm-sfx",
                        available=True,
                        operations=["generate"],
                        min_duration=0.1,
                        max_duration=120,
                    )
                ]
            }
        if path == "/jobs/status":
            return {"outstanding": 0, "capacity": 8}
        if path.startswith("/library/audio/"):
            return {"path": "/tmp/fixture.wav", "sound_id": "sound-1", "sha256": "d" * 64}
        raise AssertionError(path)

    service = SimpleNamespace(call=call)
    try:
        RunService.preflight(service, options)
        raise AssertionError("expected refusal")
    except HTTPException as exc:
        assert exc.status_code == 422
        assert "120" in str(exc.detail)


def test_an_owner_job_is_read_soon_and_then_about_once_a_second(monkeypatch):
    pauses = []
    states = iter([dict(status="running")] * 8 + [dict(status="done", metrics={})])
    monkeypatch.setattr("khipu.control.time.sleep", pauses.append)
    RunService.poll(None, lambda: next(states), {"done", "error", "cancelled"})
    assert pauses[0] == 0.1 and pauses == sorted(pauses) and pauses[-1] == 1.0
