"""Bounded owner reconciliation over declared contracts, with injected I/O.

The caller owns locks and persistence. Cancellation is recorded before polling;
an acknowledgement alone never proves a job settled. Capture status is not
polled because that would renew its lease.
"""

import re
from collections.abc import Callable

from fastapi import HTTPException

from .job_status import read_generation_job
from .owner_operations import routes, settlement
from .transport_lifecycle import ActionState


def poll_owner(
    action: dict, call: Callable, *, cancel: bool, on_cancelling: Callable
) -> ActionState | None:
    job, operation = action.get("job_id"), action.get("operation_id")
    if (job and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", str(job))) or (
        operation and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", str(operation))
    ):
        return None
    capture = action.get("capture_id")
    if capture and re.fullmatch(r"[a-f0-9]{32}", str(capture)):
        if cancel:
            result = call(f"/inputs/{capture}/stop", data=b"{}", timeout=5)
            if result.get("stopped"):
                return "complete"
        return None
    route, cancel_route = routes(action)
    if not route:
        return None  # Unsupported cancellation remains visible; no guessed path.
    generation = action["owner"] == "germ" and job
    if action.get("settlement") == "processing":
        # Confirm the bound request before cancelling a job at the second owner.
        current = settlement(action, call(route, timeout=5))
        if current != "running" or not cancel:
            return current
    if cancel and cancel_route:
        try:
            call(cancel_route, data=b"{}", timeout=5)
        except HTTPException as exc:
            if not generation or exc.status_code != 404:
                raise
            # A restarted worker may only have the durable receipt. Never
            # record a cancellation acknowledgement for a missing job.
        else:
            on_cancelling()
    if generation:
        result = read_generation_job(lambda path: call(path, timeout=5), job)
    else:
        result = call(route, timeout=5)
    if action.get("settlement") == "acoustic":
        jobs = result.get("jobs") if isinstance(result, dict) else None
        result = (
            next(
                (
                    job
                    for job in jobs
                    if isinstance(job, dict) and job.get("id") == action["job_id"]
                ),
                {},
            )
            if isinstance(jobs, list)
            else {}
        )
    return settlement(action, result)
