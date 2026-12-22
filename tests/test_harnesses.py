"""Harness identity, owner observations and admission, without CLI or model access."""

import json
from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from khipu import federation, listening
from khipu.harnesses import bind_listeners, check_listener
from khipu.model_contracts import FederatedCatalog, HarnessTarget, selection_identity
from khipu.preparation import envelope_problems
from khipu.programs import Plan
from khipu.run_contracts import Preset, RunOptions, Start
from khipu.server import create_app
from khipu.sessions import SessionError, SessionService

SOURCE = dict(kind="file", ref="/fixture/tone.wav", label="Synthetic")
INSTRUCT = dict(
    provider_id="oida_moss", model_id="example/4B-Instruct", deployment_id="dep-instruct"
)
THINKING = dict(
    provider_id="oida_moss", model_id="example/4B-Thinking", deployment_id="dep-thinking"
)
LOCAL = dict(harness_id="oida", transport="oida_http", role="listening", **INSTRUCT)
CODEX = dict(
    harness_id="codex",
    transport="codex_app_server",
    provider_id="openai",
    model_id="test-gpt",
    deployment_id="test-account",
    role="listening",
)
AGY = dict(
    harness_id="antigravity",
    transport="antigravity_acp",
    provider_id="google",
    model_id="test-gemini",
    deployment_id="test-account",
    role="listening",
)


def model(selector, operations):
    return dict(
        id=selector["model_id"].split("-")[-1].lower(),
        available=True,
        audio_model=selector,
        capabilities=["audio"],
        capability=dict(
            identity=dict(
                provider=selector["provider_id"],
                model=selector["model_id"],
                deployment=selector["deployment_id"],
                task="listen",
            ),
            controls=dict(operations=operations),
            usage=dict(execution="local"),
            state=dict(available=True),
            evidence=dict(qualification="local_runtime_detected", verified=False),
        ),
    )


def catalog():
    return dict(
        models=[
            model(INSTRUCT, ["fast_perception", "transcription"]),
            model(THINKING, ["deep_perception", "music_analysis"]),
        ],
        route_presets=[
            dict(
                id="basic",
                enabled_by_default=True,
                moss_passes=["caption"],
                direct_moss_modes=["environment"],
            ),
            dict(id="music", enabled_by_default=True, moss_passes=["music", "caption"]),
            dict(id="signal", enabled_by_default=True, moss_passes=[]),
        ],
        controls=dict(modes=["music"]),
    )


def test_legacy_options_stay_byte_compatible_and_named_profiles_own_their_routes():
    legacy = RunOptions(source=SOURCE | {"model_id": "instruct"})
    controls = catalog()
    # Oída accepts the legacy profile on Basic, even though the narrower
    # deployment lacks the form of deep perception needed by the default route.
    check_listener(legacy.source, controls["route_presets"][0], controls)
    assert "harness" not in legacy.model_dump_json()
    assert RunOptions.model_validate_json(legacy.model_dump_json()) == legacy
    selection = dict(route_preset="basic", listening_mode=None, audio_model=INSTRUCT)
    baseline = selection_identity(**selection)
    assert baseline == selection_identity(**selection, harness=None)
    assert baseline["sha256"] != selection_identity(**selection, harness=LOCAL)["sha256"]


@pytest.mark.parametrize(
    "patch",
    [
        {"transport": "antigravity_acp"},
        {"provider_id": "google"},
        {"model_id": " "},
        {"deployment_id": ""},
        {"deployment_id": "https://host"},
        {"role": "sounding"},
        {"available": True},
        {"authenticated": True},
        {"api_key": "fixture"},
    ],
)
def test_pins_are_exact_and_cannot_claim_readiness(patch):
    with pytest.raises(ValidationError):
        HarnessTarget.model_validate(CODEX | patch)


def test_pin_binds_source_and_cannot_enable_another_role():
    source = listening.Selection(**SOURCE, harness=LOCAL)
    assert source.audio_model.model_dump() == INSTRUCT
    for change in (
        {"model_id": "instruct"},
        {"audio_model": THINKING},
        {"kind": "cosmic"},
        {"harness": CODEX, "audio_model": INSTRUCT},
        {"harness": dict(LOCAL, role="decision")},
    ):
        with pytest.raises(ValidationError):
            listening.Selection.model_validate(SOURCE | {"harness": LOCAL} | change)
    for params in (
        dict(reasoning_harness=CODEX),
        dict(reasoning=True, reasoning_harness=dict(CODEX, role="reasoning")),
        dict(decision_harness=dict(AGY, role="decision")),
        dict(
            decision_harness=dict(AGY, role="decision"),
            decision=dict(
                enabled=True,
                provider_id="google",
                model_id="test-gemini",
                fallback="provider",
                fallback_provider_id="rules",
            ),
        ),
    ):
        with pytest.raises(ValidationError):
            RunOptions(source=source, **params)


def test_cross_model_pins_roundtrip_as_data_without_an_execution_path(service):
    control, calls, seen, _ = service
    options = RunOptions(
        source=dict(SOURCE, harness=LOCAL, explicit_passes=["caption"]),
        reasoning=True,
        provider_id="openai",
        model_id=CODEX["model_id"],
        reasoning_harness=dict(CODEX, role="reasoning"),
        decision=dict(enabled=True, provider_id="google", model_id=AGY["model_id"]),
        decision_harness=dict(AGY, role="decision"),
    )
    preset = Preset(id="mixed", name="Mixed", options=options)
    step = Plan.model_validate_json(Plan(steps=[preset.options]).model_dump_json()).steps[0]
    assert step == options
    with control.db() as db:
        db.execute("INSERT INTO presets VALUES (?,?)", ("mixed", preset.model_dump_json()))
    assert control.state()["presets"][0] == preset.model_dump(mode="json")
    with pytest.raises(SessionError, match="codex.*disabled"):
        SessionService(control)._preset("mixed")
    preview = control.preview_plan(step)
    assert preview["status"] == "refused"
    assert preview["harnesses"]["listening"] == LOCAL
    assert preview["harnesses"]["reasoning"]["transport"] == "codex_app_server"
    assert preview["harnesses"]["decision"]["transport"] == "antigravity_acp"
    with pytest.raises(HTTPException, match="codex.*disabled"):
        control.start(Start(request_id="mixed", options=step))
    assert not calls and not seen and not control.state()["runs"]


@pytest.mark.parametrize("target", [CODEX, AGY])
@pytest.mark.parametrize("role", ["listening", "reasoning", "decision"])
def test_disabled_role_stops_before_owner_calls_and_never_falls_back(service, target, role):
    control, calls, seen, _ = service
    pin = dict(target, role=role)
    text = dict(provider_id=pin["provider_id"], model_id=pin["model_id"])
    options = RunOptions(
        source=dict(SOURCE, harness=pin)
        if role == "listening"
        else dict(SOURCE, model_id="instruct"),
        **(dict(reasoning=True, reasoning_harness=pin, **text) if role == "reasoning" else {}),
        **(
            dict(decision=dict(enabled=True, **text), decision_harness=pin)
            if role == "decision"
            else {}
        ),
    )
    with pytest.raises(HTTPException, match="disabled") as refused:
        control.start(Start(request_id="unavailable", options=options))
    assert refused.value.status_code == 409
    assert not seen and not calls
    problems = envelope_problems(dict(kind="run", options=options.model_dump()), "mac", "mac", 10)
    assert any("direct harness" in p for p in problems)
    if role == "listening":
        route = control.preview_plan(options)["model_route"]
        assert route["catalogue_state"] == "unverified" and route["states"]["listed"] is None
        assert route["deployment_owner"] == pin["harness_id"]
        with pytest.raises(HTTPException, match="disabled"):
            bind_listeners({"oida": control.listen})(options.source, operation_id="control-refused")
        assert not seen


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "model",
        "identity",
        "operation",
        "audio",
        "provider",
        "state",
        "auth",
        "missing",
    ],
)
def test_pinned_listening_refuses_conflicting_or_incomplete_owner_data(change):
    controls = catalog()
    row = controls["models"][0]
    if change == "duplicate":
        controls["models"].append(deepcopy(row))
    if change == "model":
        row["audio_model"] = dict(INSTRUCT, model_id="other")
    if change == "identity":
        row["capability"]["identity"]["provider"] = "other"
    if change == "operation":
        row["capability"]["controls"]["operations"] = ["music_analysis"]
    if change == "audio":
        row["capabilities"] = ["text"]
    if change == "provider":
        row["provider_available"] = False
    if change == "state":
        row["capability"]["state"]["available"] = False
    if change == "auth":
        row["authenticated"] = False
    if change == "missing":
        row.pop("capability")
    with pytest.raises(HTTPException):
        check_listener(
            listening.Selection(**SOURCE, harness=LOCAL, explicit_passes=["caption"]),
            controls["route_presets"][0],
            controls,
        )


def test_legacy_explicit_deployment_uses_owner_operations_when_supplied():
    controls = catalog()
    source = listening.Selection(**SOURCE, audio_model=INSTRUCT)
    with pytest.raises(HTTPException, match="deep_perception"):
        check_listener(source, controls["route_presets"][0], controls)
    controls["models"][0].pop("capability")
    check_listener(source, controls["route_presets"][0], controls)


def test_inherited_compared_roles_refused_before_first_capture(service):
    control, calls, seen, _ = service
    controls = catalog()
    policy = dict(
        relistening=dict(
            enabled=True, steps=[dict(id="second", route_preset="music", audio_model=THINKING)]
        )
    )
    control.situated.policy = lambda: policy
    control.situated.prepare = lambda source, config: listening.prepare_relistening(
        source, config, controls
    )
    control.call = lambda owner, path, **kw: (
        controls if path == "/listening/options" else pytest.fail(path)
    )
    options = RunOptions(source=dict(SOURCE, audio_model=INSTRUCT, explicit_passes=["caption"]))
    preview = control.preview_plan(options)
    assert preview["status"] == "refused" and "second" in preview["refusal_reasons"][0]
    with pytest.raises(HTTPException, match="second.*fast_perception"):
        control.start(Start(request_id="mismatch", options=options))
    assert not seen and not control.state()["runs"]
    policy["relistening"]["steps"][0]["audio_model"] = INSTRUCT
    assert control.preview_plan(options)["status"] == "admissible"


@pytest.mark.usefixtures("station_transport_store")
def test_pinned_listening_http_routes_only_the_legacy_selector_to_oida(monkeypatch):
    calls = []

    def owner(origin, path, **kwargs):
        calls.append((path, json.loads(kwargs["data"]) if kwargs.get("data") else None))
        if path == "/listening/options":
            return catalog()
        return {"status": "listened"}

    monkeypatch.setattr(listening, "owner_request", owner)
    monkeypatch.setattr("khipu.situated.SituatedRunner.policy", lambda self: {})
    monkeypatch.setattr(
        "khipu.situated.SituatedRunner.call", lambda self, *args, **kwargs: catalog()
    )
    monkeypatch.setattr("khipu.situated.SituatedRunner.after_listen", lambda *args: None)
    client = TestClient(create_app(owner_urls=dict(oida="http://127.0.0.1:5191")))
    path = "/api/owner/listening/run"
    assert client.post(path, json=dict(SOURCE, harness=AGY)).status_code == 409
    assert not calls
    reply = client.post(path, json=dict(SOURCE, harness=LOCAL, explicit_passes=["caption"]))
    assert reply.status_code == 200, reply.text
    body = calls[-1][1]
    assert body["audio_model"] == INSTRUCT and body["passes"] == ["caption"]
    assert body.get("model_id") is None and "harness" not in body


def test_federation_keeps_owner_and_direct_harness_distinct(monkeypatch):
    def read(origins, owner, path, **kwargs):
        if path == "/listening/options":
            return catalog()
        if path.endswith("/routing/options"):
            return dict(
                providers=[dict(id="codex", name="Owner text", enabled=True, available=True)]
            )
        if path == "/reasoning/workspace/options":
            return dict(
                providers=[
                    dict(
                        id="codex",
                        name="Owner text",
                        enabled=True,
                        available=True,
                        authenticated=False,
                        locality="external",
                    )
                ]
            )
        if path.startswith("/reasoning/workspace/models?"):
            return dict(
                models=[
                    dict(
                        id="chat",
                        capabilities=["text"],
                        metadata={"discovered": True, "available": False},
                    )
                ]
            )
        return {}

    monkeypatch.setattr(federation, "_safe_call", read)
    fed = FederatedCatalog.model_validate(federation.federated_catalog({"oida": "fixture"}))
    status = {s.harness_id: s for s in fed.harnesses}
    assert status["oida"].available is True
    for name in ("codex", "antigravity"):
        assert not status[name].enabled and status[name].available is None
    rows = {r.id: r for r in fed.rows}
    offer = rows["instruct"].harness
    assert offer.target.model_dump() == LOCAL and offer.locality == "local"
    assert offer.verified is False and offer.qualification == "local_runtime_detected"
    assert offer.authenticated is None and offer.audio_input is True
    text = rows["codex:chat"]
    assert not text.available and text.harness.provider_available is True
    assert text.harness.authenticated is False and text.harness.target is None
    assert text.harness.harness_id == "oida" and text.harness.audio_input is False
    assert rows["routing:codex"].harness.role == "decision"
    assert not any(r.harness and r.harness.harness_id != "oida" for r in fed.rows)


def test_unavailable_reasoning_list_does_not_disable_decisions_or_listeners(monkeypatch):
    def read(origins, owner, path, **kwargs):
        if path == "/listening/options":
            return catalog()
        if path.endswith("/options"):
            return dict(
                providers=[dict(id="example", name="Example", enabled=True, available=True)]
            )
        raise TimeoutError()

    monkeypatch.setattr(federation, "_safe_call", read)
    fed = federation.federated_catalog({"oida": "fixture"})
    rows = {r["id"]: r for r in fed["rows"]}
    assert not rows["example"]["available"] and rows["routing:example"]["available"]
    assert rows["instruct"]["available"]
    assert not federation.federated_catalog({})["rows"]


def test_profile_is_usable_but_not_an_exact_pin():
    controls = catalog()
    alias = dict(INSTRUCT, model_id="instruct")
    controls["models"][0] = model(alias, ["fast_perception"])
    row = federation._listening_rows(controls)[0]
    assert row["deployment"] == alias and row["available"] and row["harness"]["target"] is None
    legacy = listening.Selection(**SOURCE, audio_model=alias, explicit_passes=["caption"])
    check_listener(legacy, controls["route_presets"][0], controls)
    pin = listening.Selection(**SOURCE, harness=LOCAL | alias, explicit_passes=["caption"])
    with pytest.raises(HTTPException, match="registered deployment"):
        check_listener(pin, controls["route_presets"][0], controls)


@pytest.mark.parametrize("locality", ["external", "unknown"])
def test_pins_require_positive_locality_without_changing_legacy_owner_paths(locality):
    controls = catalog()
    controls["models"][0]["capability"]["usage"]["execution"] = locality
    source = listening.Selection(**SOURCE, harness=LOCAL, explicit_passes=["caption"])
    with pytest.raises(HTTPException, match="local deployment"):
        check_listener(source, controls["route_presets"][0], controls)


def test_local_text_without_deployment_never_substitutes_a_provider(service):
    control, calls, seen, _ = service
    options = RunOptions(
        source=dict(SOURCE, model_id="instruct"),
        reasoning=True,
        model_id="deterministic",
        reasoning_harness=dict(
            LOCAL, role="reasoning", provider_id="local_structured", model_id="deterministic"
        ),
    )
    with pytest.raises(HTTPException, match="cannot pin a text deployment"):
        control.preflight(options)
    assert not seen and not calls


def test_pinned_preset_survives_reload_and_session_window(service):
    control, *_ = service
    preset = Preset(
        id="local",
        name="Local",
        options=RunOptions(source=dict(SOURCE, harness=LOCAL, explicit_passes=["caption"])),
    )
    with control.db() as db:
        db.execute("INSERT INTO presets VALUES (?,?)", (preset.id, preset.model_dump_json()))
    service = SessionService(control)
    _, base = service._preset(preset.id)
    selected = service._window_options({"plan": {"base": base}}, {"start_seconds": 3, "seconds": 1})
    assert selected.source.harness.model_dump() == LOCAL
    assert selected.source.audio_model.model_dump() == INSTRUCT
    assert selected.source.explicit_passes == ["caption"]
    assert selected.source.start_seconds == 3
    assert not selected.reasoning and selected.decision is None


def test_exact_selection_is_rechecked_and_role_conflicts_stay_local():
    controls = catalog()
    source = listening.Selection(**SOURCE, harness=LOCAL, explicit_passes=["caption"])
    check_listener(source, controls["route_presets"][0], controls)
    changed = deepcopy(controls)
    changed["models"][0]["available"] = False
    with pytest.raises(HTTPException, match="unavailable"):
        check_listener(source, controls["route_presets"][0], changed)
    rows = federation._listening_rows(controls)
    rows[0]["harness"]["target"]["deployment_id"] = "changed"
    with pytest.raises(ValidationError, match="deployment disagree"):
        FederatedCatalog(observed_at="now", sources={}, rows=rows)


def test_bad_deployment_does_not_hide_unrelated_catalog_rows():
    controls = catalog()
    controls["models"][0]["capability"]["identity"]["deployment"] = "changed"
    broken, good = federation._listening_rows(controls)
    assert not broken["available"] and broken["harness"] is None
    assert good["available"] and good["harness"]["target"]["model_id"] == THINKING["model_id"]
    controls = catalog()
    controls["models"].append(deepcopy(controls["models"][0]))
    duplicate, good, other = federation._listening_rows(controls)
    assert not duplicate["available"] and not other["available"] and good["available"]


def test_exact_request_cannot_go_to_an_unbound_listener():
    with pytest.raises(HTTPException, match="not connected"):
        bind_listeners({})(listening.Selection(**SOURCE, harness=LOCAL))
