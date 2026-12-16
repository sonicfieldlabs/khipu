"""GERM completion includes worker settlement and its durable receipt."""

from fastapi import HTTPException


def read_generation_job(call, identifier):
    """A persisted receipt proves durability only for the same terminal job."""
    path = "/jobs/" + identifier
    receipt = False
    try:
        value = call(path)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        value = call(path + "/receipt")
        receipt = True
    if not isinstance(value, dict) or value.get("job_id") != identifier:
        raise HTTPException(409, "Generation status belongs to a different job")
    metrics = value.get("metrics", {})
    if not isinstance(metrics, dict):
        raise HTTPException(409, "Invalid generation metrics")
    if receipt or metrics.get("legacy_terminal_receipt") is True:
        if value.get("status") not in {"done", "error", "cancelled"} or (
            receipt and value.get("contract") != "germ/job-lifecycle/v0.1"
        ):
            raise HTTPException(409, "Invalid generation receipt")
        return dict(value, metrics=dict(metrics, receipt_ready=True))
    return value


def settled_job(value):
    metrics = value.get("metrics", {})
    if not isinstance(metrics, dict) or metrics.get("receipt_ready", True) is not True:
        return False
    return value.get("status") in {"done", "error", "cancelled"} and (
        metrics.get("execution_state") is None
        or (
            metrics.get("execution_state") == "settled"
            and (
                metrics.get("receipt_ready") is True
                or metrics.get("legacy_terminal_receipt") is True
            )
        )
    )
