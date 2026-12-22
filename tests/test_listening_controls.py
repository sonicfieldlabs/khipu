import json

import pytest
from fastapi.testclient import TestClient

from khipu import listening
from khipu.server import create_app


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.setattr("khipu.situated.SituatedRunner.after_listen", lambda *a: None)
    calls = []

    def send(origin, path, **kw):
        body = json.loads(kw["data"]) if kw.get("data") else None
        calls.append((path, body))
        if path == "/listening/options":
            return dict(
                models=[dict(id="thinking", available=True)],
                route_presets=[
                    dict(id="basic", enabled_by_default=True, moss_passes=["caption"]),
                    dict(id="signal", enabled_by_default=True, moss_passes=[]),
                ],
                controls=dict(modes=["voice-speech-listening"]),
            )
        if path == "/sources/capture":
            return dict(
                sources=[
                    dict(
                        id="dublab",
                        revision="configured-fixture",
                        consent="granted",
                        consent_ref="fixture-permission",
                    )
                ]
            )
        if path.endswith("/status"):
            return dict(
                active=True,
                state="receiving",
                session_id="ring-1",
                device=dict(id="0", label="Mac interface"),
            )
        if path == "/live/capture":
            return dict(
                path="/local/buffer.wav",
                capture_seconds=10.0,
                segment=dict(duration_ms=6000),
            )
        if path == "/api/signals":
            return dict(signals=[dict(id="solar", sourceId="noaa_swpc_solar_wind_speed")])
        if path.endswith("/dublab/listen"):
            return dict(receipt=dict(status="complete"), result=dict(status="listened"))
        return dict(status="listened")

    monkeypatch.setattr(listening, "owner_request", send)
    c = TestClient(
        create_app(
            owner_urls=dict(oida="http://127.0.0.1:5191", cosmoaudition="http://127.0.0.1:5193")
        )
    )
    return c, calls


pytestmark = pytest.mark.usefixtures("station_transport_store")


def payload(**kw):
    return (
        dict(
            kind="file",
            ref="/uploaded/tone.wav",
            label="tone.wav",
            model_id="thinking",
            listening_mode="voice-speech-listening",
        )
        | kw
    )


def test_options_never_listens_and_listening_opt_in(harness):
    c, calls = harness
    assert c.get("/api/owner/listening/options").status_code == 200
    assert calls == [("/listening/options", None), ("/sources/capture", None)]
    assert TestClient(create_app()).get("/api/owner/listening/options").status_code == 404


def test_file_preserves_selection_without_changing_engine(harness):
    c, calls = harness
    assert c.post("/api/owner/listening/run", json=payload()).status_code == 200
    path, body = calls[-1]
    assert path == "/gateway/listen-window"
    assert body["path"] == "/uploaded/tone.wav"
    assert body["model_id"] == "thinking" and body["listening_mode"] == "voice-speech-listening"
    assert body["remember"] is True
    assert body["response_mode"] == "summary" and body["seconds"] == 10.0
    assert all(p != "/engine/model" for p, _ in calls)


def test_model_and_mode_rejected_before_capture(harness):
    c, calls = harness
    for kw in [
        dict(model_id="invented"),
        dict(listening_mode="invented"),
        dict(route_preset="invented"),
    ]:
        assert (
            c.post(
                "/api/owner/listening/run",
                json=payload(kind="radio", ref="dublab", **kw),
            ).status_code
            == 400
        )
    assert all(
        p in {"/listening/options", "/reasoning/workspace/situated/config"} for p, _ in calls
    )


@pytest.mark.parametrize(
    "kind,ref", [("file", "/uploaded/tone.wav"), ("radio", "dublab"), ("microphone", "a" * 32)]
)
def test_specialist_selection_reaches_existing_capture_routes(harness, kind, ref):
    c, calls = harness
    tasks = ["tag_events", "track_beats"]
    response = c.post(
        "/api/owner/listening/run", json=payload(kind=kind, ref=ref, specialist_tasks=tasks)
    )
    assert response.status_code == 200
    assert calls[-1][1]["specialist_tasks"] == tasks
    assert calls[-1][1]["model_id"] == "thinking"
    assert all(path != "/engine/model" for path, _ in calls)


def test_microphone_uses_mac_buffer_and_actual_capture_duration(harness):
    c, calls = harness
    assert (
        c.post(
            "/api/owner/listening/run", json=payload(kind="microphone", ref="a" * 32)
        ).status_code
        == 200
    )
    assert calls[-2] == (
        "/live/capture",
        dict(session_id="ring-1", seconds=10.0, analyze=False),
    )
    body = calls[-1][1]
    assert body["source_type"] == "live_input" and body["path"] == "/local/buffer.wav"
    assert body["capture_seconds"] == 6.0 and body["capture_direction"] == "past"


def test_radio_is_bounded_and_uses_existing_owner_capture(harness):
    c, calls = harness
    assert (
        c.post("/api/owner/listening/run", json=payload(kind="radio", ref="dublab")).status_code
        == 200
    )
    path, body = calls[-1]
    assert path == "/sources/capture/dublab/listen" and body["seconds"] == 10.0
    assert body["model_id"] == "thinking"
    assert body["response_mode"] == "summary" and body["remember"] is True
    assert (
        c.post(
            "/api/owner/listening/run",
            json=payload(kind="radio", ref="https://evil.test"),
        ).status_code
        == 400
    )


def test_temporary_radio_refuses_retained_audio_before_capture(harness, monkeypatch):
    client, calls = harness
    owner = listening.owner_request

    def temporary(origin, path, **kwargs):
        if path == "/sources/capture":
            return {
                "sources": [
                    {
                        "id": "dublab",
                        "consent": "granted",
                        "retention": "temp_only",
                        "revision": "temporary-fixture",
                    }
                ]
            }
        return owner(origin, path, **kwargs)

    monkeypatch.setattr(listening, "owner_request", temporary)
    response = client.post(
        "/api/owner/listening/run",
        json=payload(kind="radio", ref="dublab", retain_library_audio=True),
    )
    assert response.status_code == 409
    assert "temporary capture only" in response.json()["detail"]
    assert not any(path.endswith("/dublab/listen") for path, _body in calls)


def test_cosmic_is_observation_never_audio(harness):
    c, calls = harness
    assert (
        c.post(
            "/api/owner/listening/run",
            json=payload(kind="cosmic", ref="solar", mode="fixture"),
        ).json()["kind"]
        == "observation"
    )
    path, body = calls[-1]
    assert path == "/sources/cosmoaudition/poll"
    assert body["mode"] == "fixture" and body["signal_id"] == "solar"
    assert "model_id" not in body and body["remember"] is True
    assert all(p not in ["/gateway/listen", "/engine/model"] for p, _ in calls)


def test_reject_foreign_origin_and_oversize_before_owner(harness):
    c, calls = harness
    assert (
        c.post(
            "/api/owner/listening/run",
            headers={"Origin": "https://foreign.test"},
            json=payload(),
        ).status_code
        == 403
    )
    assert c.post("/api/owner/listening/run", content=b"x" * 8193).status_code == 413
    assert not calls


def test_file_window_uses_explicit_player_position(harness):
    c, calls = harness
    assert c.post("/api/owner/listening/run", json=payload(start_seconds=12.25)).status_code == 200
    assert calls[-1][1]["start_seconds"] == 12.25
    assert calls[-1][1]["seconds"] == 10.0
    assert c.post("/api/owner/listening/run", json=payload(start_seconds=-1.0)).status_code == 422


def test_record_only_does_not_request_extra_audio_copy(harness):
    client, calls = harness
    assert (
        client.post(
            "/api/owner/listening/run", json=payload(retain_library_audio=False)
        ).status_code
        == 200
    )
    assert calls[-1][1]["remember"] is True
    assert calls[-1][1]["retain_library_audio"] is False


@pytest.mark.parametrize(
    "kind,ref,field",
    [
        ("file", "/uploaded/tone.wav", "operation_id"),
        ("radio", "dublab", "acquisition_id"),
        ("cosmic", "solar", "operation_id"),
    ],
)
def test_control_operation_attribution_reaches_each_owner(harness, kind, ref, field):
    _, calls = harness
    router = listening.build_router(
        dict(oida="http://127.0.0.1:5191", cosmoaudition="http://127.0.0.1:5193")
    )
    router.execute_selection(
        listening.Selection(**payload(kind=kind, ref=ref)),
        operation_id="control-attribution",
    )
    assert calls[-1][1][field] == "control-attribution"


def test_signal_sequence_resolves_followup_model_before_capture():
    from fastapi import HTTPException

    controls = dict(
        models=[dict(id="thinking", available=True)],
        route_presets=[
            dict(id="signal", enabled_by_default=True, moss_passes=[]),
            dict(id="deep", enabled_by_default=True, moss_passes=["caption"]),
        ],
    )
    source = listening.Selection(kind="file", ref="/tone.wav", label="tone", route_preset="signal")
    policy = dict(relistening=dict(enabled=True, modalities=["deep"]))
    selected = listening.prepare_relistening(source, policy, controls)
    assert selected.route_preset == "signal" and selected.model_id == "thinking"
    controls["models"] = []
    with pytest.raises(HTTPException, match="audio model"):
        listening.prepare_relistening(source, policy, controls)


@pytest.mark.parametrize(
    "kind,ref", [("file", "/a.wav"), ("radio", "dublab"), ("microphone", "a" * 32)]
)
def test_p3_duration_and_speech_settings_forward_without_model_switch(harness, kind, ref):
    client, calls = harness
    response = client.post(
        "/api/owner/listening/run",
        json=payload(
            kind=kind,
            ref=ref,
            seconds=30.0,
            specialist_tasks=["transcribe"],
            speech_vad=False,
            speech_alignment=True,
            speech_language="Spanish",
        ),
    )
    assert response.status_code == 200, response.text
    body = calls[-1][1]
    assert (
        body["speech_language"] == "Spanish" and body["speech_alignment"] and not body["speech_vad"]
    )
    assert body["specialist_tasks"] == ["transcribe"]
    if kind == "microphone":
        assert calls[-2][1]["seconds"] == 20  # Current Mac ring limit
    else:
        assert body["seconds"] == 30


def test_p3_old_presets_keep_ten_second_default():
    from khipu.listening import Selection

    value = Selection.model_validate(payload())
    assert value.seconds == 10 and value.specialist_tasks == []
    with pytest.raises(ValueError):
        Selection.model_validate(payload(seconds=61.0))


@pytest.mark.parametrize(
    "kind,ref", [("file", "/uploaded/tone.wav"), ("radio", "dublab"), ("microphone", "a" * 32)]
)
def test_explicit_deployment_forwarded_without_legacy_override(harness, monkeypatch, kind, ref):
    c, calls = harness
    selected = dict(provider_id="oida_moss", model_id="fixture-audio", deployment_id="fixture")
    send = listening.owner_request

    def qualified(origin, path, **kw):
        result = send(origin, path, **kw)
        if path == "/listening/options":
            result["models"].append(dict(id="fixture", audio_model=selected, available=True))
        return result

    monkeypatch.setattr(listening, "owner_request", qualified)
    monkeypatch.setattr("khipu.situated.owner_request", qualified)
    response = c.post(
        "/api/owner/listening/run",
        json=payload(kind=kind, ref=ref, model_id=None, audio_model=selected),
    )
    assert response.status_code == 200, response.text
    assert calls[-1][1]["audio_model"] == selected
    assert calls[-1][1]["model_id"] is None
    calls.clear()
    assert c.post("/api/owner/listening/run", json=payload(audio_model=selected)).status_code == 422
    assert not calls


# --- T5: specialist deployment selection -------------------------------------


def selection(**changes):
    base = dict(
        kind="library",
        ref="a" * 64,
        label="Rain",
        model_id="instruct",
        route_preset="basic",
        specialist_tasks=["tag_events"],
    )
    return base | changes


def test_selection_validates_deployment_identity():
    from khipu.listening import Selection

    assert Selection(**selection(specialist_deployments={"tag_events": "efficientat-mn04"}))
    # A deployment for an unselected task is a shape error, not a silent drop.
    with pytest.raises(ValueError, match="was not selected"):
        Selection(**selection(specialist_deployments={"track_beats": "beat-this-small"}))
    with pytest.raises(ValueError, match="Invalid specialist deployment identity"):
        Selection(**selection(specialist_deployments={"tag_events": "../escape"}))


def test_selection_forwards_deployment_ids_to_the_owner(monkeypatch):
    import khipu.listening as listening_module
    from khipu.listening import Selection

    captured = {}
    advertised = {}

    def fake_owner_request(origin, path, data=None, **kwargs):
        payload = json.loads(data) if data is not None else None
        if path == "/listening/options":
            return {
                **advertised,
                "route_presets": [
                    dict(
                        id="basic",
                        name="Basic",
                        moss_passes=["caption"],
                        enabled_by_default=True,
                    )
                ],
                "controls": {"modes": []},
                "models": [{"id": "instruct", "available": True}],
            }
        if path.startswith("/library/audio/"):
            return {"path": "/tmp/fixture.wav", "sound_id": "sound-1", "sha256": "d" * 64}
        captured["listen"] = payload
        return {"akousma_id": "akm_t5", "status": "complete"}

    monkeypatch.setattr(listening_module, "owner_request", fake_owner_request)
    router = listening_module.build_router(
        {"oida": "http://127.0.0.1:8865", "germ": "http://127.0.0.1:5278"}
    )
    source = Selection(
        **selection(
            specialist_deployments={"tag_events": "efficientat-mn04"},
            seconds=10.0,
        )
    )
    # Older owners can still receive task-only requests. A pin requires a matching row.
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="tag_events"):
        router.execute_selection(source)
    assert not captured
    router.execute_selection(Selection(**selection()))
    assert "specialist_deployments" not in captured.pop("listen")
    advertised["specialist_tasks"] = [
        dict(
            id="tag_events",
            available=True,
            deployments=[dict(id="efficientat-mn04", available=True, default=True)],
        )
    ]
    result = router.execute_selection(source)
    assert captured["listen"]["specialist_deployments"] == {"tag_events": "efficientat-mn04"}
    settings = result["selection"]
    assert settings["specialist_deployments"] == {"tag_events": "efficientat-mn04"}


# --- T6: evidence bundles and the Auditum stack view -------------------------


def bundle_stub():
    record = dict(
        akousma_id="akm_1",
        summary="Rain on glass, intermittent",
        auditum=dict(
            listenings=[
                dict(
                    listening_id="lst_1",
                    listener_id="oida:instruct",
                    route="basic",
                    report_namespace="Intermittent impacts; cause uncertain",
                )
            ],
            honest_absences=[
                dict(id="abs_1", attributed_to="raw-audio policy", note="effective policy: temp")
            ],
            disagreements=[dict(id="dis_1", summary="Two passes disagree about rhythm")],
        ),
        listening={
            "akouo.spectral-cartographer": dict(
                claim_summary=dict(measured=[dict(statement="RMS -24 dBFS")])
            )
        },
        lineage=dict(parent_akousma_ids=["akm_parent"], operation="generation_review"),
    )
    return record


def test_bundle_is_hashed_and_bounded():
    from khipu.evidence_bundles import build_bundle

    record = bundle_stub()
    bundle = build_bundle(lambda owner, path: {"record": record}, "akm_1")
    assert bundle["contract"] == "telar/evidence-bundle/v1"
    assert bundle["ref"] == "bundle-" + bundle["sha256"][:16]
    kinds = [item["kind"] for item in bundle["items"]]
    assert "interpretation" in kinds and "absence" in kinds and "contradiction" in kinds
    assert "analysis" in kinds  # the spectral module output
    # Descendant lineage is not silently flattened into independent evidence.
    assert bundle["record_id"] == "akm_1"


def test_bundle_rechecks_visibility_and_drops_revoked_comparisons():
    from khipu.evidence_bundles import build_bundle

    record = bundle_stub()
    reads = []

    def flaky(owner, path):
        reads.append(path)
        if path.endswith("akm_gone"):
            raise RuntimeError("revoked")
        return {"record": record}

    bundle = build_bundle(flaky, "akm_1", comparison_ids=["akm_gone", "akm_1"])
    comparisons = [i for i in bundle["items"] if i["kind"] == "comparison"]
    assert any("unavailable at assembly time" in (i.get("note") or "") for i in comparisons)
    # The record itself is the anchor; self-comparison is skipped entirely.
    assert not any(i["kind"] == "comparison" and i["ref"] == "akm_1" for i in bundle["items"])


def test_bundle_refuses_when_the_record_is_gone():
    from khipu.evidence_bundles import build_bundle

    with pytest.raises(ValueError, match="no evidence bundle was built"):
        build_bundle(lambda owner, path: (_ for _ in ()).throw(RuntimeError("revoked")), "akm_x")


def test_retrieval_candidates_enter_the_bundle_as_hypotheses():
    from khipu.evidence_bundles import build_bundle

    retrieval = dict(
        status="complete",
        results=[dict(library_key="b" * 64, title="Distant thunder", score=0.6)],
    )
    bundle = build_bundle(
        lambda owner, path: {"record": bundle_stub()}, "akm_1", retrieval=retrieval
    )
    row = next(i for i in bundle["items"] if i["kind"] == "retrieval")
    assert row["ref"] == "b" * 64
    assert "resemblance hypothesis" in row["note"]


def test_stack_view_assembles_attributed_layers(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import khipu.memory as memory_module

    record = bundle_stub()
    monkeypatch.setattr(
        memory_module,
        "owner_request",
        lambda origin, path, **kw: {
            "record": record,
            "view": {"contract": "earworm/auditum-view/v1", "state": "available", "references": []},
        },
    )
    app = FastAPI()
    app.include_router(
        memory_module.build_router(
            {"oida": "http://127.0.0.1:8865", "akousmata": "http://127.0.0.1:8866"}
        )
    )
    http = TestClient(app)
    value = http.get("/api/owner/memory/akm_1/stack").json()
    assert value["contract"] == "telar/auditum-stack/v1"
    layers = [layer["layer"] for layer in value["layers"]]
    assert "interpretation" in layers and "contradiction" in layers and "absence" in layers
    assert value["quantitative"][0]["measured"] == ["RMS -24 dBFS"]
    assert "not independent corroboration" in (value["lineage"]["note"] or "")
    assert "no Auditum was rewritten" in value["source"]
