"""Control-plane tests. No specialist weights, user libraries or owner processes."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu import analysis, listening, processing
from khipu.model_contracts import selection_identity
from khipu.owner_adapters import poll_owner
from khipu.owner_operations import identity, outcome, owner_control
from khipu.specialists import SPECIALIST_TASKS, check_specialists, listening_options, with_tasks

BASE = "/api/owner/analysis"
REQUEST = "kp_" + "1" * 32
KEY = hashlib.sha256(b"original").hexdigest()
DIGEST = "e" * 64


def options():
    tasks = [
        dict(
            id=task,
            available=True,
            deployments=[dict(id=task + "-1", default=True, available=True, max_input_seconds=12)],
        )
        for task in (*SPECIALIST_TASKS, "aesthetics", "unknown")
    ]
    next(t for t in tasks if t["id"] == "transcribe")["deployments"].append(
        dict(
            id="whisper",
            available=True,
            tasks=["transcribe", "translate"],
            adapter="openai-whisper",
        )
    )
    return dict(
        specialist_tasks=tasks,
        specialist_registry=dict(
            contract="oida/listening-specialists/v1", tasks=list(SPECIALIST_TASKS), max_tasks=3
        ),
        route_presets=[dict(id="signal", enabled_by_default=True, moss_passes=[])],
        processing_handoff=True,
    )


def selection(**kw):
    return listening.Selection(
        **dict(
            dict(
                kind="library",
                ref=KEY,
                expected_source_sha256=DIGEST,
                label="tone",
                route_preset="signal",
            ),
            **kw,
        )
    )


@pytest.mark.parametrize("task", SPECIALIST_TASKS)
def test_all_listening_tasks_cross_the_gateway(task, monkeypatch):
    controls = options()
    catalog = listening_options(controls)
    assert [r["id"] for r in catalog["specialist_tasks"]] == list(SPECIALIST_TASKS)
    assert catalog["specialist_registry"]["max_tasks"] == 3
    assert {r["id"] for r in catalog["specialist_registry"]["evaluations"]} == {
        "speech_quality",
        "aesthetics",
    }
    calls = []

    def send(_origin, path, **kwargs):
        if path == "/listening/options":
            return controls
        if path.endswith("/resolve"):
            return dict(sound_id="original", path="/tone.wav", sha256=DIGEST, duration=12)
        if path == "/gateway/listen-window":
            calls.append(json.loads(kwargs["data"]))
            return {"status": "complete"}
        return {}

    monkeypatch.setattr(listening, "owner_request", send)
    source = selection(
        specialist_tasks=[task],
        specialist_deployments={task: "whisper" if task == "transcribe" else task + "-1"},
        speech_task="translate" if task == "transcribe" else "transcribe",
    )
    listener = listening.build_router(
        dict(oida="http://127.0.0.1:5001", germ="http://127.0.0.1:5002")
    )
    listener.execute_selection(source)
    assert len(calls) == 1
    body = calls[0]
    assert body["specialist_tasks"] == [task] and body["speech_task"] == source.speech_task
    assert body["specialist_deployments"] == source.specialist_deployments
    assert body["expected_source_sha256"] == DIGEST


def test_specialist_limits_translation_and_draft_changes():
    for tasks in [["aesthetics"], ["transcribe"] * 2, list(SPECIALIST_TASKS[:4])]:
        with pytest.raises(ValueError):
            selection(specialist_tasks=tasks)
    with pytest.raises(ValueError):
        selection(speech_task="translate")
    source = selection(specialist_tasks=["transcribe"], speech_task="translate")
    for opts in (options(), {}, dict(specialist_tasks=[])):
        with pytest.raises(HTTPException):
            check_specialists(source, opts)
    source.specialist_deployments = {"transcribe": "whisper"}
    check_specialists(source, options())
    source.speech_alignment = True
    with pytest.raises(HTTPException):
        check_specialists(source, options())
    changed = listening.Selection.model_validate(with_tasks(source.model_dump(), ["omni_3b"]))
    assert changed.specialist_deployments == {} and changed.speech_task == "transcribe"
    for opts in [options(), dict(options(), specialist_registry={"contract": "future"})]:
        with pytest.raises(HTTPException):
            check_specialists(selection(seconds=15, specialist_tasks=["omni_3b"]), opts)
    params = dict(route_preset="signal", listening_mode=None, specialist_tasks=["transcribe"])
    assert (
        selection_identity(**params)["sha256"]
        != selection_identity(**params, speech_task="translate")["sha256"]
    )


def body(**kwargs):
    return dict(
        dict(
            request_id=REQUEST,
            source_key=KEY,
            sha256=DIGEST,
            grant="derive-and-retain",
            consent_granted=True,
            expected_revision="fixture-v1",
            operation="enhance",
            model="mock",
            start=1,
            seconds=2,
        ),
        **kwargs,
    )


@pytest.fixture
def owners(tmp_path, monkeypatch):
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    monkeypatch.setenv("GERM_OUTPUT_DIR", str(tmp_path))
    state = dict(calls=[], mode="done", digest=DIGEST)
    audio = tmp_path / "tone.wav"
    audio.write_bytes(b"fixture")

    def send(origin, path, **kw):
        data = json.loads(kw["data"]) if kw.get("data") else None
        state["calls"].append((path, data))
        if path == "/listening/options":
            return options()
        if path == "/process/models":
            return {
                "models": [
                    dict(operation="enhance", model="mock", revision="fixture-v1", available=True)
                ]
            }
        if path.startswith("/library/audio/"):
            if state.get("revoked"):
                raise HTTPException(403, "withdrawn")
            output = not path.startswith("/library/audio/" + KEY)
            return dict(
                path=str(audio),
                duration=8,
                sha256="d" * 64 if output else state["digest"],
                sound_id="harvest-" + REQUEST + "-enhanced" if output else "original",
            )
        if path.startswith("/judge/"):
            return dict(mock=True, authoritative=False)
        if path == "/process/handoff":
            group = dict(
                id=REQUEST,
                request_hash=processing.request_hash(data),
                source_sha256=DIGEST,
                status="done",
                revision="fixture-v1",
                model="mock",
                operation="enhance",
                source_interval=dict(start_frame=16000, end_frame=48000, sample_rate=16000),
                outputs=[
                    dict(
                        sha256="d" * 64,
                        role="enhanced",
                        file=str(audio),
                        sound_id="harvest-" + REQUEST + "-enhanced",
                        parents=["sha256:" + DIGEST, "original"],
                    )
                ],
            )
            state["group"] = group
            if state["mode"] == "lost":
                raise HTTPException(502, "lost response")
            if state["mode"] == "declined":
                return dict(outcome="refused")
            return dict(group=group)
        if path == "/process/results/" + REQUEST + "/cancel":
            state["group"].update(status="cancelled")
            return dict(id=REQUEST, status="cancelling")
        if path == "/process/results/" + REQUEST:
            return state["group"]
        raise AssertionError(path)

    monkeypatch.setattr(analysis, "owner_request", send)
    app = FastAPI()
    app.include_router(
        analysis.build_router(dict(oida="http://127.0.0.1:5191", germ="http://127.0.0.1:5192"))
    )
    return TestClient(app), state


def test_evaluation_does_not_listen_or_accept_paths(owners):
    client, state = owners
    data = dict(
        task="aesthetics",
        asset_id="library:" + KEY,
        model_id="mock",
        prompt="water",
        consent_granted=True,
    )
    for patch in (
        dict(consent_granted=False),
        dict(audio_path="/tone.wav"),
        dict(prompt=" "),
        dict(asset_id="/tone.wav"),
        dict(threshold=1),
    ):
        assert client.post(BASE + "/evaluate", json={**data, **patch}).status_code == 422
    assert (
        client.post(
            BASE + "/evaluate", json=data, headers={"x-khipu-agent": "test-agent"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            BASE + "/evaluate", json=data, headers={"origin": "http://elsewhere"}
        ).status_code
        == 403
    )
    assert (
        client.post(BASE + "/embeddings/search", json={"audio_path": "/tone.wav"}).status_code
        == 422
    )
    assert state["calls"] == []
    assert not client.post(BASE + "/evaluate", json=data).json()["authoritative"]
    assert [p for p, _ in state["calls"]] == ["/judge/aesthetics"]
    assert "metrics" not in state["calls"][0][1]


def test_recovery_after_response_loss_and_no_duplicate_dispatch(owners, tmp_path):
    client, state = owners
    state["mode"] = "lost"
    assert client.post(BASE + "/process", json=body()).status_code == 502
    recovered = client.post(BASE + "/process", json=body())
    assert recovered.status_code == 200 and str(tmp_path) not in recovered.text
    result = recovered.json()
    item = result["outputs"][0]
    assert result["status"] == "done" and item["sha256"] == "d" * 64
    assert client.get(BASE + "/sources/" + item["key"]).json()["depth"] == 2
    assert client.post(BASE + "/process", json=body(seconds=3)).status_code == 409
    assert sum(p == "/process/handoff" for p, _ in state["calls"]) == 1
    state["digest"] = "b" * 64
    assert client.get(BASE + "/processing/" + REQUEST).status_code == 409
    state["revoked"] = True
    assert client.get(BASE + "/processing/" + REQUEST).status_code == 403


def test_stop_checks_contract_before_signalling_and_waits_for_settlement(owners):
    client, state = owners
    state["mode"] = "lost"
    client.post(BASE + "/process", json=body())
    group = state["group"]
    group.update(status="running")
    saved = group["request_hash"]
    group["request_hash"] = "f" * 64
    url = BASE + "/processing/" + REQUEST + "/cancel"
    assert client.post(url, json={}).status_code == 409
    assert not any(p.endswith("/cancel") for p, _ in state["calls"])
    group["request_hash"] = saved
    req = processing.Processing.model_validate(body())
    action = dict(owner="oida", **identity("oida", "/process/handoff", req.wire()))
    assert outcome(action, dict(group=group)) == "running"
    assert owner_control("germ", "/process/results/" + REQUEST + "/cancel")
    assert (
        poll_owner(action, lambda *a, **kw: group, cancel=True, on_cancelling=lambda: None)
        == "running"
    )
    assert client.post(url, json={}).json()["status"] == "cancelled"
    assert outcome(action, dict(group=group)) == "complete"
    assert client.post(BASE + "/process", json=body()).json()["status"] == "cancelled"


def test_admission_and_recursive_worker_budgets(owners):
    client, state = owners
    for patch in (
        dict(grant="other"),
        dict(source="/secret.wav"),
        dict(consent_granted=False),
        dict(count=4),
        dict(operation="harvest"),
        dict(operation="harvest", anchors=[dict(start=1, end=3, polarity="+")]),
    ):
        assert client.post(BASE + "/process", json=body(**patch)).status_code == 422
    assert client.post(BASE + "/process", json=body(expected_revision="wrong")).status_code == 409
    assert all(p != "/process/handoff" for p, _ in state["calls"])
    req = processing.Processing.model_validate(body())
    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(processing.reserve, [req] * 10)) == 1
    rows = dict(
        models=[dict(operation="stems", available=True, model="mock", revision="fixture-v1")]
    )
    assert "review_stems" in processing.review_offers(lambda *a, **kw: rows, selection())
    for step in range(2, 5):
        key = str(step) * 64
        processing.remember(req, "done", [dict(key=key, sha256=DIGEST)])
        req = processing.Processing.model_validate(
            body(source_key=key, request_id="kp_" + str(step) * 32)
        )
        if step == 4:
            with pytest.raises(HTTPException):
                processing.reserve(req)
            assert not processing.review_offers(lambda *a, **kw: rows, selection(ref=key))
        else:
            assert processing.reserve(req)


def test_catalog_only_preserves_deployment_selector_and_does_not_request_index(monkeypatch):
    app = FastAPI()
    app.include_router(analysis.build_router(dict(oida="http://127.0.0.1:5191")))
    seen = []

    def send(origin, path, **kwargs):
        seen.append(path)
        return {"encoder_deployments": []}

    monkeypatch.setattr(analysis, "owner_request", send)
    with TestClient(app) as client:
        path = "/embeddings/status?model_id=clap%40second&catalog_only=true"
        assert client.get(BASE + path).status_code == 200
        assert seen == [path]


@pytest.mark.parametrize("variant", ["audio-flamingo-3", "audio-flamingo-3-think"])
def test_exact_pins_and_refusals_before_dispatch(variant, monkeypatch):
    from khipu.federation import _listening_rows

    task = "audio_flamingo"
    catalog = options()
    selected = next(t for t in catalog["specialist_tasks"] if t["id"] == task)
    selected["deployments"] = [
        dict(
            id=name,
            default=i == 0,
            available=True,
            capability=dict(
                identity=dict(task=task, deployment=name),
                state=dict(available=True),
                controls=dict(max_input_seconds=10),
            ),
        )
        for i, name in enumerate(["audio-flamingo-3", "audio-flamingo-3-think"])
    ]
    current = next(d for d in selected["deployments"] if d["id"] == variant)
    sent = []

    def send(_origin, path, **kwargs):
        if path == "/listening/options":
            return catalog
        if path.endswith("/resolve"):
            return dict(sound_id="source", path="/tone.wav", sha256=DIGEST, duration=15)
        assert path == "/gateway/listen-window"
        sent.append(json.loads(kwargs["data"]))
        return {"status": "complete"}

    monkeypatch.setattr(listening, "owner_request", send)
    route = listening.build_router(dict(oida="http://127.0.0.1:5001", germ="http://127.0.0.1:5002"))
    source = selection(
        specialist_tasks=[task],
        specialist_deployments={
            task: dict(provider_id="oida_specialists", model_id=task, deployment_id=variant)
        },
    )
    route.execute_selection(source)
    assert sent[0]["specialist_deployments"] == {task: variant}
    with pytest.raises(HTTPException):
        route.execute_selection(source.model_copy(update={"seconds": 11}))
    current["catalog_check"] = {"stale": True}
    with pytest.raises(HTTPException):
        route.execute_selection(source)
    current.pop("catalog_check")
    for message in ("Research disabled", "Queue busy", "Over budget"):
        current["capability"]["state"] = dict(available=False, reason=message)
        row = next(d for d in _listening_rows(catalog) if d.get("deployment_id") == variant)
        assert not row["available"] and row["unavailable_reason"] == message
        with pytest.raises(HTTPException, match=message):
            route.execute_selection(source)
    selected["deployments"].remove(current)
    with pytest.raises(HTTPException):
        route.execute_selection(source)
    with pytest.raises(HTTPException):
        check_specialists(source, {})
    check_specialists(selection(specialist_tasks=[task]), {})
    assert len(sent) == 1
