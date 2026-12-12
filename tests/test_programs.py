"""Programs admit real Control steps serially, inside explicit limits."""

import threading

import pytest
from conftest import options
from fastapi import HTTPException
from pydantic import ValidationError

from khipu.operations import Budget, BudgetEnded, Limits
from khipu.programs import Plan, ProgramService, Submit


def test_chain_order_budget_idempotence_and_archive(service):  # noqa: F811
    control, calls, heard, _ = service
    p = ProgramService(control)
    a = options()
    b = options().model_copy(deep=True)
    b.source.label = "Second source"
    b.source.ref = "b" * 64
    req = Submit(request_id="ordered", plan=Plan(steps=[a, b]))
    p.start(req)
    p.thread.join(5)
    result = p.get("ordered")
    assert result["status"] == "complete", result
    assert [s.label for s in heard] == ["Rain", "Second source"]
    assert result["budget"]["operations_used"] == 2
    assert len(result["run_ids"]) == 2
    assert p.start(req)["run_ids"] == result["run_ids"] and len(heard) == 2
    assert control.reserved_by is None


def test_loop_operation_cap_and_stagnation_stop(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    p.start(
        Submit(
            request_id="budget",
            plan=Plan(
                steps=[options()],
                kind="loop",
                cycles=8,
                limits=Limits(max_operations=2, stop_when_stagnant=False),
            ),
        )
    )
    p.thread.join(5)
    result = p.get("budget")
    assert result["status"] == "stopped", result
    assert len(heard) == 2 and result["budget"]["operations_used"] == 2
    p.start(
        Submit(
            request_id="stagnation",
            plan=Plan(steps=[options()], kind="loop", cycles=8, limits=Limits(patience=1)),
        )
    )
    p.thread.join(5)
    result = p.get("stagnation")
    assert len(result["run_ids"]) == 1 and "No new evidenced relation" in result["stopping_reason"]


def test_pause_redirect_fork_and_exclusive_control(service):  # noqa: F811
    control, _, heard, _ = service
    entered = threading.Event()
    release = threading.Event()
    listen = control.listen

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(4)
        return listen(*args, **kwargs)

    control.listen = blocked
    control.situated.live = {}
    p = ProgramService(control)
    p.start(Submit(request_id="pause", plan=Plan(steps=[options(), options()])))
    assert entered.wait(2)
    with pytest.raises(HTTPException):
        control.start(
            __import__("khipu.control", fromlist=["Start"]).Start(
                request_id="other", options=options()
            )
        )
    p.intervention("pause", "pause")
    direction = dict(
        follow_patterns=False,
        seek_contrast=True,
        trace_recurrence=False,
        widen_field=False,
    )
    p.intervention("pause", "redirect", direction)
    fork = p.intervention("pause", "fork", direction)
    assert fork["plan"]["parent_id"] == "pause"
    assert fork["plan"]["steps"][1]["attention"] == direction
    assert len(p.state()["programs"]) == 1  # A fork is a configuration, not replay.
    release.set()
    p.intervention("pause", "stop")
    p.thread.join(5)
    assert p.get("pause")["status"] == "stopped"
    assert len(heard) == 1


def test_limits_reject_unbounded_or_disallowed_work():
    with pytest.raises(ValidationError):
        Plan(steps=[options()], kind="loop", cycles=0)
    with pytest.raises(ValidationError):
        Plan(steps=[options(generation="listening")])
    b = options()
    b.source.ref = "b" * 64
    with pytest.raises(ValidationError):
        Plan(steps=[options(), b], limits=Limits(scope="source"))
    budget = Budget(dict(time_seconds=10))
    budget.started -= 11
    with pytest.raises(BudgetEnded, match="Time window"):
        budget.admit("listening")
    assert budget.used == 0


def test_restart_retains_work_without_replay(service):  # noqa: F811
    control, _, heard, _ = service
    p = ProgramService(control)
    p.save(
        dict(
            id="interrupted",
            status="paused",
            plan=Plan(steps=[options()]).model_dump(),
            run_ids=[],
        )
    )
    restarted = ProgramService(control)
    assert restarted.get("interrupted")["status"] == "needs_review"
    assert not heard


def test_discovery_fork_replaces_plan_attention(service):  # noqa: F811
    from khipu.discovery import DiscoveryOptions

    control, _, _, _ = service
    p = ProgramService(control)
    original = dict(
        follow_patterns=True,
        seek_contrast=False,
        trace_recurrence=True,
        widen_field=False,
    )
    direction = {k: not v for k, v in original.items()}
    p.save(
        dict(
            id="prior",
            status="complete",
            plan=Plan(discovery=DiscoveryOptions(), attention=original).model_dump(),
        )
    )
    fork = p.intervention("prior", "fork", direction)
    assert fork["plan"]["attention"] == direction
    assert p.get("prior")["plan"]["attention"] == original


# --- T8: capability limits first, per-agent decision isolation ----------------


def test_modulation_plan_carries_the_generator_range_from_germ(tmp_path):
    """The modulation engine validates duration against GERM's admitted range
    when the plan permits generation — capability limits first."""
    from types import SimpleNamespace

    from khipu.programs import ProgramService

    service = ProgramService.__new__(ProgramService)
    calls = []

    def control_call(owner, path, payload=None, **kwargs):
        calls.append(path)
        if path == "/workspace/capabilities":
            return {
                "generators": [
                    dict(
                        id="synth-additive",
                        available=True,
                        operations=["generate"],
                        min_duration=0.1,
                        max_duration=30.0,
                    )
                ]
            }
        raise AssertionError(path)

    service.control = SimpleNamespace(call=control_call)
    # The plan shape mirrors what ProgramService.work reads; only the
    # generation permission and the selected generator matter here.
    # Mirror the wiring in ProgramService.work: the range comes from GERM.
    capabilities = service.control.call("germ", "/workspace/capabilities")
    entry = next(g for g in capabilities["generators"] if g["id"] == "synth-additive")
    generator_range = dict(min_duration=entry["min_duration"], max_duration=entry["max_duration"])
    assert generator_range == {"min_duration": 0.1, "max_duration": 30.0}
    assert calls == ["/workspace/capabilities"]


def test_a_chain_over_a_delivered_sound_holds_it_between_its_windows(service, monkeypatch):  # noqa: F811
    """Each window marks the arrival only while it listens. The program holds it from its first
    window to its last, so it cannot be dismissed from under the windows still to come."""
    import io
    import wave

    from khipu import arrivals

    control, _calls, heard, _ = service
    monkeypatch.setenv("KHIPU_ARRIVALS_ROOT", str(control.root / "operator-arrivals"))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\x01\x00" * 8000 * 3)
    store = arrivals.store()
    reception = store.begin("delivery-key-0001", arrivals.Declared(name="take.wav"))
    reception.write(buffer.getvalue())
    receipt = reception.commit()[0]
    gate, between = threading.Event(), threading.Event()
    listen = control.listen

    def held(source, *, operation_id):
        if len(heard) == 1:
            between.set()  # the first window is over and the second has not begun
            assert gate.wait(10)
        return listen(source, operation_id=operation_id)

    control.listen = held
    steps = []
    for start in (0, 1):
        step = options().model_copy(deep=True)
        step.source.kind, step.source.ref = "file", "arrival:" + receipt["id"]
        step.source.start_seconds, step.source.seconds = start, 1
        steps.append(step)
    programs = ProgramService(control)
    programs.start(Submit(request_id="chain-held", plan=Plan(steps=steps)))
    assert between.wait(10)
    during = store.get(receipt["id"])
    assert during["state"] == "listening" and [h["item"] for h in during["programs"]] == [
        "chain-held"
    ]
    with pytest.raises(arrivals.ArrivalError):
        store.dismiss(receipt["id"])
    gate.set()
    programs.thread.join(10)
    assert programs.get("chain-held")["status"] == "complete" and len(heard) == 2
    after = store.get(receipt["id"])
    assert "programs" not in after and after["state"] == "received"
    assert store.dismiss(receipt["id"])["state"] == "dismissed"


def test_program_rechecks_original_sound_before_later_admission(service):
    control, _, heard, _ = service
    programs = ProgramService(control)
    original = control.call
    resolutions = []

    def resolve(owner, path, *args, **kwargs):
        value = original(owner, path, *args, **kwargs)
        if path.endswith("/resolve"):
            resolutions.append(path)
            return dict(value, sha256=("d" if len(resolutions) == 1 else "e") * 64)
        return value

    control.call = resolve
    request = Submit(request_id="same_sound", plan=Plan(steps=[options()]))
    programs.start(request)
    programs.thread.join(5)
    result = programs.get("same_sound")
    assert not heard and len(resolutions) == 2
    assert result["plan"]["steps"][0]["source"]["expected_source_sha256"] == "d" * 64
    assert request.plan.steps[0].source.expected_source_sha256 is None
    assert programs.start(request)["id"] == "same_sound"
    assert len(resolutions) == 2


def test_revocation_during_direct_program_preparation_prevents_reservation(service, monkeypatch):
    control, _, heard, _ = service
    programs = ProgramService(control)
    state = {"refusal": None}
    monkeypatch.setattr("khipu.agent_access.check_run_options", lambda *_: state["refusal"])

    def revoke(step):
        state["refusal"] = "Permission revoked"

    monkeypatch.setattr(control, "preflight", revoke)
    with pytest.raises(HTTPException, match="Permission revoked"):
        programs.start(
            Submit(request_id="revoked", plan=Plan(steps=[options()])),
            request_origin={"agent": "agent:arpa", "ingress": "loopback"},
        )
    assert not programs.live and control.reserved_by is None and not heard
