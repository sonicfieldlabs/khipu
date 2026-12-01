"""What a program's time window means, and how its deadline reaches Oída (V04).

On 24 September an inquiry attempt stopped at 429 s against a 360-second window: the window was
an admission window, so the listening already admitted ran to completion. That is still the
default, and now says so. A plan may instead make the window a deadline that Khipu sends with
the listening, so Oída stops work that cannot finish in time.
"""

from __future__ import annotations

import json
import time

import pytest

from khipu import listening
from khipu.operations import POLICIES, Budget, Limits, deadline_scope, owner_deadline
from khipu.programs import Plan

pytestmark = pytest.mark.usefixtures("station_transport_store")


def test_the_time_window_is_an_admission_window_by_default_and_says_so():
    budget = Budget({})
    assert Limits().deadline == "admission"
    assert budget.deadline_at() is None
    snapshot = budget.snapshot()
    assert snapshot["deadline"] == "admission" and snapshot["policy"] == POLICIES["admission"]


def test_a_cancel_window_is_a_deadline_counted_from_the_start():
    budget = Budget({"time_seconds": 120, "deadline": "cancel"})
    deadline = budget.deadline_at()
    assert deadline is not None and 115 < deadline - time.time() <= 120
    assert budget.snapshot()["policy"] == POLICIES["cancel"]
    budget.started -= 200
    assert budget.deadline_at() <= time.time() + 0.01, "an elapsed window is a deadline now"


def test_plans_accept_the_deadline_choice_and_refuse_anything_else():
    step = {"source": {"kind": "file", "ref": "/uploaded/tone.wav", "label": "tone.wav"}}
    plan = Plan.model_validate(
        {"name": "p", "steps": [step], "limits": {"time_seconds": 60, "deadline": "cancel"}}
    )
    assert plan.limits.deadline == "cancel"
    with pytest.raises(ValueError):
        Plan.model_validate({"name": "p", "steps": [step], "limits": {"deadline": "maybe"}})


def owner(calls):
    def send(origin, path, **kw):
        body = json.loads(kw["data"]) if kw.get("data") else None
        calls.append((path, body))
        if path == "/listening/options":
            return dict(
                models=[dict(id="instruct", available=True)],
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=["caption"])],
                controls=dict(modes=["corpus-listening"]),
            )
        if path == "/sources/capture":
            return dict(sources=[])
        return dict(status="listened")

    return send


def selection():
    return listening.Selection.model_validate(
        dict(
            kind="file",
            ref="/uploaded/tone.wav",
            label="tone.wav",
            model_id="instruct",
            listening_mode="corpus-listening",
            seconds=1,
        )
    )


def test_a_deadline_in_scope_travels_with_the_listening_request(monkeypatch):
    calls = []
    monkeypatch.setattr(listening, "owner_request", owner(calls))
    monkeypatch.setattr("khipu.situated.SituatedRunner.after_listen", lambda *a: None)
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    deadline = time.time() + 90
    with deadline_scope(deadline):
        router.execute_selection(selection(), operation_id="control-deadline")
    path, body = next(c for c in reversed(calls) if c[0].startswith("/gateway/"))
    assert path == "/gateway/listen-window" and body["deadline_at"] == deadline
    assert owner_deadline.get() is None, "the scope ends with the listening"
    calls.clear()
    router.execute_selection(selection(), operation_id="control-admission")
    path, body = next(c for c in reversed(calls) if c[0].startswith("/gateway/"))
    assert "deadline_at" not in body, "an admission window sends no deadline"


def test_a_program_guard_opens_the_deadline_scope_around_the_run_listening(service):
    from conftest import options

    from khipu.control import Start

    s, _, _, _ = service
    seen = []
    listen = s.listen

    def recording(source, **kwargs):
        seen.append(owner_deadline.get())
        return listen(source, **kwargs)

    s.listen = recording
    deadline = time.time() + 300

    def guard(operation=None):
        return None

    guard.deadline_at = lambda: deadline
    s.start(Start(request_id="run-deadline", options=options()), guard=guard)
    s.thread.join(5)
    assert s.get("run-deadline")["status"] == "complete"
    assert seen == [deadline]


def test_the_situated_follow_up_listens_under_the_same_deadline(service):
    """S11, 25 September: a router's re-listening ran outside the run's deadline scope, sent no
    deadline, and Oída cut it at its own 120 s per pass inside a 2100 s window."""
    from conftest import options

    from khipu.control import Start

    s, _, _, _ = service
    follow = s.situated.follow
    seen = []

    def recording(rid, source, **kwargs):
        seen.append(owner_deadline.get())
        return follow(rid, source, **kwargs)

    s.situated.follow = recording
    deadline = time.time() + 300

    def guard(operation=None):
        return None

    guard.deadline_at = lambda: deadline
    s.start(Start(request_id="run-follow-deadline", options=options(reasoning=True)), guard=guard)
    s.thread.join(5)
    assert s.get("run-follow-deadline")["status"] == "complete"
    assert seen == [deadline]
    assert owner_deadline.get() is None


@pytest.mark.parametrize(
    "receipt_reason,published,expected",
    [
        ("deadline", False, "stopped"),
        (None, False, "needs_review"),
        ("deadline", True, "needs_review"),
    ],
)
def test_a_listening_stopped_at_the_deadline_settles_only_on_the_owners_exact_receipt(
    service, receipt_reason, published, expected
):
    from conftest import options
    from fastapi import HTTPException

    from khipu.control import Start

    s, _, _, _ = service
    original_call = s.call

    def listen(source, **kwargs):
        raise HTTPException(
            409, "operation deadline reached during generation; the partial output was discarded"
        )

    def call(owner, path, payload=None, **kwargs):
        if path.startswith("/operations/"):
            receipt = {
                "contract": "oida/operation-receipt/v1",
                "id": path.rsplit("/", 1)[-1],
                "status": "cancelled",
            }
            if receipt_reason:
                receipt["reason"] = receipt_reason
            if published:
                receipt["akousma_id"] = "akm_retained"
            return receipt
        return original_call(owner, path, payload, **kwargs)

    def guard(operation=None):
        return None

    guard.deadline_at = lambda: time.time() + 30
    s.listen, s.call = listen, call
    s.start(Start(request_id="deadline-settle", options=options(memory="record")), guard=guard)
    s.thread.join(5)
    run = s.get("deadline-settle")
    assert run["status"] == expected
    if expected == "stopped":
        settled = run["results"]["listening_cancellation"]
        assert settled["deadline"] is True and settled["requested"] is False


def test_a_radio_listening_stopped_at_the_deadline_settles_on_its_acquisition_receipt(service):
    """Phase 3: a radio listening is an acquisition; its deadline stop is read from there."""
    from conftest import options
    from fastapi import HTTPException

    from khipu.control import Start

    s, _, _, _ = service
    original_call = s.call
    asked = []

    def listen(source, **kwargs):
        raise HTTPException(
            409, "operation deadline reached during the radio capture or its listening"
        )

    def call(owner, path, payload=None, **kwargs):
        if path.startswith("/sources/acquisitions/"):
            asked.append(path)
            return {
                "id": path.rsplit("/", 1)[-1],
                "status": "expired",
                "reason": "deadline elapsed before publication",
                "reason_code": "deadline",
            }
        if path.startswith("/operations/"):
            raise AssertionError("a radio listening has no operation receipt")
        if path in ("/sources/capture", "/sources/capture/registered"):
            return {"sources": [{"id": "somafm-groovesalad", "retention": "temp_only"}]}
        return original_call(owner, path, payload, **kwargs)

    def guard(operation=None):
        return None

    guard.deadline_at = lambda: time.time() + 30
    s.listen, s.call = listen, call
    radio = options(memory="record")
    radio.source.kind = "radio"
    radio.source.ref = "somafm-groovesalad"
    s.start(Start(request_id="radio-deadline", options=radio), guard=guard)
    s.thread.join(5)
    run = s.get("radio-deadline")
    assert run["status"] == "stopped" and asked
    assert run["results"]["listening_cancellation"]["deadline"] is True


def test_a_radio_capture_carries_the_deadline_and_reads_its_expiry(monkeypatch):
    from fastapi import HTTPException

    calls = []

    def send(origin, path, **kw):
        body = json.loads(kw["data"]) if kw.get("data") else None
        calls.append((path, body))
        if path == "/listening/options":
            return dict(
                models=[dict(id="instruct", available=True)],
                route_presets=[dict(id="basic", enabled_by_default=True, moss_passes=["caption"])],
                controls=dict(modes=["corpus-listening"]),
            )
        if path == "/sources/capture":
            return dict(sources=[dict(id="station", retention="temp_only", max_seconds=30)])
        if path.endswith("/listen"):
            return dict(receipt=dict(status="expired", reason_code="deadline"), result=None)
        return {}

    monkeypatch.setattr(listening, "owner_request", send)
    monkeypatch.setattr("khipu.situated.SituatedRunner.after_listen", lambda *a: None)
    router = listening.build_router({"oida": "http://127.0.0.1:5191"})
    radio = listening.Selection.model_validate(
        dict(
            kind="radio",
            ref="station",
            label="Station",
            model_id="instruct",
            listening_mode="corpus-listening",
            seconds=5,
            retention_mode="do_not_preserve",
        )
    )
    deadline = time.time() + 60
    with deadline_scope(deadline), pytest.raises(HTTPException) as stopped:
        router.execute_selection(radio, operation_id="control-radio")
    assert stopped.value.status_code == 409
    path, body = next(c for c in calls if c[0].endswith("/listen"))
    assert path == "/sources/capture/station/listen" and body["deadline_at"] == deadline
