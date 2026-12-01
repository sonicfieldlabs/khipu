"""A listening may bound its model passes: the bounds reach Oída, or the listening is refused.

Oída's recipes fix 1,024 to 2,048 new tokens a pass whatever the window's length, and an older
Oída ignores a field it does not know. So Khipu sends the bounds only to an Oída that says it
applies them, and a record never implies a bound that was not applied.
"""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from khipu import listening
from khipu.model_contracts import selection_identity

pytestmark = pytest.mark.usefixtures("station_transport_store")


def owner(calls, *, bounds=True):
    def send(origin, path, **kw):
        body = json.loads(kw["data"]) if kw.get("data") else None
        calls.append((path, body))
        if path == "/listening/options":
            return dict(
                models=[dict(id="thinking", available=True), dict(id="instruct", available=True)],
                route_presets=[
                    dict(id="basic", enabled_by_default=True, moss_passes=["caption"]),
                    dict(id="auto", enabled_by_default=True, moss_passes=["caption"]),
                    dict(id="auto-speech", enabled_by_default=True, moss_passes=["caption"]),
                ],
                controls=dict(modes=["corpus-listening", "transcribe"]),
                **(
                    {"pass_limits": {"max_new_tokens": [16, 4096], "thinking_budget": [0, 4096]}}
                    if bounds
                    else {}
                ),
            )
        if path == "/sources/capture":
            return dict(sources=[])
        return dict(status="listened")

    return send


def selection(**limits):
    return listening.Selection.model_validate(
        {
            **dict(
                kind="file",
                ref="/uploaded/tone.wav",
                label="tone.wav",
                model_id="thinking",
                listening_mode="corpus-listening",
                seconds=1,
            ),
            **limits,
        }
    )


def listened(monkeypatch, chosen, *, bounds=True):
    calls = []
    monkeypatch.setattr(listening, "owner_request", owner(calls, bounds=bounds))
    monkeypatch.setattr("khipu.situated.SituatedRunner.after_listen", lambda *a: None)
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    try:
        router.execute_selection(chosen, operation_id="control-limits")
    finally:
        sent = [body for path, body in calls if path.startswith("/gateway/")]
    return sent


def test_the_bounds_travel_with_the_listening(monkeypatch):
    (body,) = listened(monkeypatch, selection(max_new_tokens=768, thinking_budget=512))
    assert (body["max_new_tokens"], body["thinking_budget"]) == (768, 512)


def test_a_listening_without_bounds_sends_none(monkeypatch):
    (body,) = listened(monkeypatch, selection(), bounds=False)
    assert "max_new_tokens" not in body and "thinking_budget" not in body


def test_an_oida_that_does_not_bound_passes_is_not_asked_to(monkeypatch):
    calls = []
    monkeypatch.setattr(listening, "owner_request", owner(calls, bounds=False))
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    with pytest.raises(HTTPException) as refused:
        router.execute_selection(selection(max_new_tokens=384), operation_id="control-limits")
    assert refused.value.status_code == 409 and "does not bound" in refused.value.detail
    assert not [path for path, _ in calls if path.startswith("/gateway/")], "nothing was heard"


def test_a_budget_must_leave_room_for_an_answer():
    with pytest.raises(ValueError, match="room for an answer"):
        selection(max_new_tokens=256, thinking_budget=256)
    with pytest.raises(ValueError):
        selection(max_new_tokens=8)


def test_an_unbounded_selection_keeps_the_identity_it_had():
    base = dict(route_preset="basic", listening_mode="corpus-listening", model_id="thinking")
    before = selection_identity(**base)
    assert selection_identity(**base, max_new_tokens=None, thinking_budget=None) == before
    assert "max_new_tokens" not in before["identity"]
    bounded = selection_identity(**base, max_new_tokens=768, thinking_budget=512)
    assert bounded["sha256"] != before["sha256"]
    assert bounded["identity"]["max_new_tokens"] == 768


def test_a_listening_that_sets_no_bound_gets_the_measured_ceilings(monkeypatch):
    (body,) = listened(monkeypatch, selection(model_id="instruct"))
    assert body["max_new_tokens"] == 640 and "thinking_budget" not in body
    (informed,) = listened(monkeypatch, selection(model_id="instruct", context_refs=["akousma:1"]))
    assert informed["max_new_tokens"] == 512
    (thinking,) = listened(monkeypatch, selection())
    assert (thinking["max_new_tokens"], thinking["thinking_budget"]) == (768, 512)
    # A bound asked for is the bound sent; speech is left to Oída's recipes.
    (asked,) = listened(monkeypatch, selection(model_id="instruct", max_new_tokens=900))
    assert asked["max_new_tokens"] == 900
    (speech,) = listened(monkeypatch, selection(model_id="instruct", listening_mode="transcribe"))
    assert "max_new_tokens" not in speech
    monkeypatch.setenv("KHIPU_CALIBRATED_PASS_LIMITS", "0")
    (off,) = listened(monkeypatch, selection(model_id="instruct"))
    assert "max_new_tokens" not in off


def test_an_auto_route_asks_oida_to_decide_and_speech_keeps_the_recipes_limits(monkeypatch):
    (plain,) = listened(monkeypatch, selection(model_id="instruct", route_preset="auto"))
    assert plain["route_preset"] == "auto" and plain["max_new_tokens"] == 640
    # "auto-speech" lets the audio choose the speech route, whose transcripts grow with the window.
    (speech,) = listened(monkeypatch, selection(model_id="instruct", route_preset="auto-speech"))
    assert speech["route_preset"] == "auto-speech" and "max_new_tokens" not in speech
