"""Compatibility and cancellation ordering at extracted boundaries."""

from khipu import control, program_contracts, programs, run_contracts
from khipu.owner_adapters import poll_owner
from telar import control as legacy_control


def test_legacy_request_imports_share_class_identity():
    assert legacy_control is control
    for name in ("RunOptions", "Start", "Preset"):
        assert getattr(control, name) is getattr(run_contracts, name)
    for name in ("Plan", "Submit", "SwarmSubmit", "Saved"):
        assert getattr(programs, name) is getattr(program_contracts, name)


def test_cancel_is_durable_before_status_read_and_ack_is_not_settlement():
    action = {"owner": "germ", "job_id": "fixture_job", "settlement": "germ"}
    events = []

    def call(path, **kwargs):
        events.append(path)
        return {
            "job_id": "fixture_job",
            "status": "cancelled",
            "metrics": {"execution_state": "cancellation_requested"},
        }

    state = poll_owner(
        action, call, cancel=True, on_cancelling=lambda: events.append("durable-cancelling")
    )
    assert events == ["/jobs/fixture_job/cancel", "durable-cancelling", "/jobs/fixture_job"]
    assert state == "running"


def test_capture_read_does_not_renew_lease_and_unknown_routes_do_not_dispatch():
    calls = []

    def send(path, **kwargs):
        calls.append(path)

    assert (
        poll_owner(
            {"owner": "oida", "capture_id": "a" * 32},
            send,
            cancel=False,
            on_cancelling=lambda: None,
        )
        is None
    )
    assert (
        poll_owner(
            {"owner": "unknown", "job_id": "retained_unknown"},
            send,
            cancel=True,
            on_cancelling=lambda: None,
        )
        is None
    )
    assert calls == []


def test_restart_recovers_only_a_matching_germ_receipt_when_stopping():
    import pytest
    from fastapi import HTTPException

    from khipu.job_status import settled_job

    action = {"owner": "germ", "job_id": "owned", "settlement": "germ"}
    receipt = dict(
        contract="germ/job-lifecycle/v0.1",
        job_id="owned",
        status="cancelled",
        metrics={"execution_state": "settled"},
    )

    def send(path, **kwargs):
        if path == "/jobs/owned/receipt":
            return receipt
        raise HTTPException(404, "no live worker")

    def stop():
        return poll_owner(
            action, send, cancel=True, on_cancelling=lambda: pytest.fail("no acknowledgement")
        )

    assert stop() == "complete"
    assert not settled_job(dict(status="done", metrics=dict(receipt_ready=False)))
    for field in ("contract", "job_id"):
        original = receipt.pop(field)
        with pytest.raises(HTTPException) as error:
            stop()
        assert error.value.status_code == 409
        receipt[field] = original
