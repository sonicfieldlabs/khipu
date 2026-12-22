"""Source-specific permissions across control, direct listening and session decisions."""

from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from khipu import listening, recursion, source_registry
from khipu.external_access import check_audio, check_budget, check_policy, same_source
from khipu.listening import Selection, prepare_relistening
from khipu.run_contracts import RunOptions, Start
from khipu.server import create_app
from khipu.sessions import Recursion

CLOUD = dict(provider_id="groq", model_id="fixture", deployment_id="ext")
ORIGIN = dict(kind="file", ref="one.wav")
SOURCE = dict(**ORIGIN, label="Recording", audio_model=CLOUD)
GRANT = dict(**ORIGIN, speech=True)
AUTHORIZED = dict(SOURCE, allow_external_audio=True, external=GRANT)
CONTROLS = dict(
    route_presets=[dict(id="basic", moss_passes=["caption"], enabled_by_default=True)],
    models=[dict(id="ext", audio_model=CLOUD, available=True), dict(id="instruct", available=True)],
    controls=dict(modes=[]),
)


@pytest.mark.parametrize("kind", ["file", "library", "simulated", "microphone", "radio", "cosmic"])
@pytest.mark.parametrize("provider", ["google", "alibaba", "groq", "stepfun", "new_provider"])
def test_no_source_consent_no_capture_even_with_global_switch(service, kind, provider):
    station, calls, seen, _ = service
    source = dict(SOURCE, kind=kind, audio_model=dict(CLOUD, provider_id=provider))
    value = RunOptions(source=source, allow_external_audio=True)
    assert station.preview_plan(value)["status"] == "refused"
    calls.clear()
    with pytest.raises(HTTPException):
        station.start(Start(request_id="refusal", options=value))
    assert not calls and not seen and not station.state()["runs"]


def test_file_and_mic_grants_are_strict_and_source_specific():
    for value in ("yes", 1):
        with pytest.raises(ValidationError):
            Selection(**dict(AUTHORIZED, external=dict(GRANT, speech=value)))
    for change in (dict(ref="other"), dict(kind="microphone")):
        with pytest.raises(HTTPException, match="different source"):
            check_audio(Selection(**dict(AUTHORIZED, **change)))
    with pytest.raises(HTTPException, match="speech"):
        check_audio(Selection(**dict(SOURCE, allow_external_audio=True)))
    source = Selection(**AUTHORIZED)
    assert check_audio(source)
    assert check_audio(same_source(source, kind="library", ref="b" * 64))
    assert not check_audio(Selection(**dict(AUTHORIZED, audio_model=None, model_id="instruct")))


def test_radio_analysis_is_not_permission_for_external_processing():
    for state in ("unchecked", "admitted"):
        station = next(s for s in source_registry.load().sources if s.state == state)
        assert source_registry.allowed(station, "analysis")[0]
        assert not source_registry.allowed(station, "external_processing")[0]
        source = Selection(
            **dict(
                AUTHORIZED,
                kind="radio",
                ref=station.id,
                external=dict(GRANT, kind="radio", ref=station.id),
            )
        )
        with pytest.raises(HTTPException, match="Radio terms"):
            check_audio(source)


def test_informed_comparison_needs_memory_and_text_and_live_budget():
    source = Selection(**dict(AUTHORIZED, audio_model=None, model_id="instruct"))
    policy = dict(
        relistening=dict(
            enabled=True, steps=[dict(id="informed", audio_model=CLOUD, context_policy="informed")]
        )
    )
    with pytest.raises(HTTPException, match="text"):
        prepare_relistening(source, policy, CONTROLS)
    source.external = source.external.model_copy(update={"text": True})
    with pytest.raises(HTTPException, match="memory"):
        prepare_relistening(source, policy, CONTROLS)
    source.external = source.external.model_copy(update={"memory": True})
    with pytest.raises(HTTPException, match="budget"):
        prepare_relistening(source, policy, CONTROLS, budget=lambda: dict(enabled=False))
    assert prepare_relistening(
        source, policy, CONTROLS, budget=lambda: dict(enabled=True, remaining_usd=1)
    )


@pytest.mark.parametrize("balance", [None, True, "2", 0, -1, float("nan"), float("inf")])
def test_missing_or_invalid_balance_fails_closed(balance):
    with pytest.raises(HTTPException):
        check_budget(dict(enabled=True, remaining_usd=balance))


def test_text_memory_web_and_decision_fallback_are_independent():
    source = Selection(**dict(AUTHORIZED, audio_model=None, model_id="instruct"))
    policy = dict(
        enabled=True, provider_id="google", model_id="sample", context=dict(memories=True)
    )
    with pytest.raises(HTTPException, match="text"):
        check_policy(source, policy)
    source.external = source.external.model_copy(update=dict(text=True))
    with pytest.raises(HTTPException, match="memory"):
        check_policy(source, policy)
    source.external = source.external.model_copy(update=dict(memory=True))
    check_policy(source, policy)
    with pytest.raises(HTTPException, match="web"):
        check_policy(source, dict(policy, provider_id="local_structured", context=dict(web=True)))
    decision = dict(
        enabled=True,
        provider_id="akouo",
        fallback="provider",
        fallback_provider_id="google",
        fallback_model_id="g",
    )
    with pytest.raises(HTTPException, match="decision"):
        check_policy(source, dict(enabled=False, decision=decision))
    check_policy(source, dict(enabled=False, decision=dict(decision, allow_external_text=True)))


def test_external_recursion_keeps_model_and_permission_only_on_primary():
    raw = dict(
        enabled=True,
        decider="provider:google",
        model_id="fixture",
        allow_external_text=True,
        allow_external_speech=True,
        allow_external_memory=True,
    )
    for key in (
        "model_id",
        "allow_external_text",
        "allow_external_memory",
        "allow_external_speech",
    ):
        partial = deepcopy(raw)
        del partial[key]
        with pytest.raises(ValidationError):
            Recursion(**partial)
    value = dict(id="ses_a", order=dict(recursion=Recursion(**raw).model_dump()))

    def settings(provider):
        return recursion.routing_request(
            value,
            provider=provider,
            record_id="r",
            offered=[dict(action="stop")],
            circuit=None,
            comparison_ids=[],
            step=1,
        )["settings"]

    assert settings("google")["model_id"] == "fixture" and settings("google")["allow_external_text"]
    assert settings("akouo")["model_id"] is None and not settings("akouo")["allow_external_text"]


def test_direct_listen_refuses_before_io_and_owner_is_rechecked(
    monkeypatch, station_transport_store
):
    sent = []

    def owner(origin, path, **kw):
        sent.append(path)
        raise AssertionError(path)

    monkeypatch.setattr(listening, "owner_request", owner)
    c = TestClient(
        create_app(owner_urls={"oida": "http://127.0.0.1:5191"}), client=("127.0.0.1", 51000)
    )
    for s in [
        SOURCE,
        dict(AUTHORIZED, ref="other.wav"),
        dict(AUTHORIZED, focus_question="describe"),
    ]:
        assert c.post("/api/owner/listening/run", json=s).status_code == 403
    assert not sent
    assert (
        c.post("/api/owner/research/local/ask", json=dict(scope=dict(web=True))).status_code == 403
    )
    assert c.get("/api/owner/harnesses/usage").json()["providers"] == []
    assert c.post("/api/owner/harnesses/jobs/absent/cancel", json={}).status_code == 409
    assert (
        c.post(
            "/api/owner/routing/jobs",
            json=dict(settings=dict(provider_id="google", allow_external_text=True)),
        ).status_code
        == 403
    )
    assert (
        c.post("/api/owner/research/local/ask", json=dict(provider_id="google")).status_code == 403
    )


def test_legacy_owner_never_gets_unscoped_consent(monkeypatch):
    import json

    sent = []

    def owner(origin, path, **kw):
        if path == "/listening/options":
            return CONTROLS
        if path == "/reasoning/budget":
            return dict(enabled=True, remaining_usd=1)
        if path == "/gateway/listen-window":
            sent.append(json.loads(kw["data"]))
            return {"akousma_id": "test"}
        raise AssertionError(path)

    monkeypatch.setattr(listening, "owner_request", owner)
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    router.execute_selection(Selection(**dict(AUTHORIZED, audio_model=None, model_id="instruct")))
    router.execute_selection(Selection(**AUTHORIZED))
    assert [s["allow_external_audio"] for s in sent] == [False, True]
    assert all("external" not in s for s in sent)
    assert sent[1]["allow_external_speech"] is True
    assert sent[1]["allow_external_text"] is sent[1]["allow_external_memory"] is False


def test_new_provider_is_outside_the_agent_envelope():
    from khipu.preparation import envelope_problems

    problems = envelope_problems(dict(kind="run", options=dict(source=SOURCE)), "mac", "mac", 10)
    assert any("groq" in reason for reason in problems)


@pytest.mark.parametrize("ingress", ["unknown", "tailnet"])
def test_source_grant_must_come_from_loopback(service, ingress):
    station, calls, seen, _ = service
    with pytest.raises(HTTPException, match="local operator"):
        station.start(
            Start(request_id="refusal", options=RunOptions(source=AUTHORIZED)),
            request_origin=dict(ingress=ingress),
        )
    assert not calls and not seen


def test_ollama_endpoint_and_cloud_tag_are_rechecked():
    source = Selection(**dict(SOURCE, audio_model=None, model_id="instruct"))
    policy = dict(enabled=True, provider_id="ollama", model_id="fixture")
    row = dict(id="ollama", locality="local")

    def owner(path):
        assert path == "/reasoning/workspace/options"
        return dict(providers=[row])

    check_policy(source, policy, call=owner)
    for model in ("fixture:1b-cloud", None):
        with pytest.raises(HTTPException, match="text"):
            check_policy(source, dict(policy, model_id=model), call=owner)
    row["locality"] = "external"
    with pytest.raises(HTTPException, match="text"):
        check_policy(source, policy, call=owner)
