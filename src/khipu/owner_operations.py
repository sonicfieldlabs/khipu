"""Owner identity and settlement contracts used by Transport.

Only declared status/cancel routes are constructed. Missing identity, interrupted
owners and cancellation acknowledgments do not establish settled execution.
"""

import math
import re

from .job_status import settled_job

IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,100}")
_CONTROL = {
    "germ": re.compile(r"/(?:jobs/[A-Za-z0-9_-]{1,100}|process/results/kp_[a-f0-9]{32})/cancel"),
    "oida": re.compile(
        r"/(?:embeddings/jobs/[a-f0-9]{32}/cancel(?:\?model_id=[A-Za-z0-9._~%+-]{1,360})?|operations/[A-Za-z0-9_-]{1,100}/cancel|inputs/[a-f0-9]{32}/stop|reasoning/workspace/(?:routing/)?jobs/[A-Za-z0-9_-]{1,100}/cancel|reasoning/workspace/routing/costs/[A-Za-z0-9_-]{1,100}/reconcile)"
    ),
    "akousmata": re.compile(
        r"/api/acoustic/jobs/[a-f0-9]{32}/cancel(?:\?model_id=[A-Za-z0-9._~%+-]{1,360})?"
    ),
}


def owner_control(owner, path):
    pattern = _CONTROL.get(owner)
    return bool(pattern and pattern.fullmatch(path))


def identity(owner, path, body):
    operation = body.get("operation_id")
    kind = "operation" if owner == "oida" and operation else "sync"
    job = None
    if owner == "oida" and path == "/process/handoff":
        from .processing import request_hash

        return dict(
            settlement="processing",
            job_id=body.get("request_id"),
            operation_id=None,
            processing_hash=request_hash(body),
        )
    if owner == "oida" and path == "/embeddings/index":
        kind = "acoustic"
    elif owner == "oida" and path == "/representations/execute":
        kind, operation = "inscription", body.get("operation_ref")
    elif owner == "oida" and path in {
        "/reasoning/workspace/routing/jobs",
        "/reasoning/workspace/routing/decide",
    }:
        kind, job = "routing", body.get("request_id")
    elif owner == "oida" and path == "/reasoning/workspace/ask":
        kind = "reasoning"
    elif owner == "oida" and path in {"/inputs/start", "/inputs/system-output/start"}:
        kind = "capture"
    elif owner == "akousmata" and path == "/api/acoustic/backfill":
        kind = "acoustic"
    elif owner == "germ" and path in {
        "/jobs/submit",
        "/workspace/render",
        "/workspace/simulated/render",
        "/workspace/spectral/audify",
        "/workspace/spectral/frame",
        "/research/run",
    }:
        kind = "germ"
    return dict(settlement=kind, operation_id=operation, job_id=job)


def outcome(action, result):
    """Bind an accepted response, preserving any identity sent before dispatch."""
    kind = action["settlement"]
    if kind == "processing":
        if (
            isinstance(result, dict)
            and result.get("outcome") == "refused"
            and "group" not in result
        ):
            return "complete"
        return settlement(action, result.get("group") if isinstance(result, dict) else None)
    if kind == "inscription":
        receipt = result.get("execution") if isinstance(result, dict) else None
        return settlement(action, receipt)
    if not isinstance(result, dict):
        return "complete" if kind == "sync" else "needs_review"
    field = "job_id" if kind == "germ" else "id"
    if kind in {"routing", "acoustic", "reasoning", "germ", "capture"}:
        key = "capture_id" if kind == "capture" else "job_id"
        returned = result.get(field)
        if returned is not None:
            if not isinstance(returned, str) or not IDENTIFIER.fullmatch(returned):
                action["identity_error"] = True
                return "needs_review"
            if action.get(key) and action[key] != returned:
                action["identity_error"] = True
                return "needs_review"
            action[key] = returned
        if not action.get(key):
            return "needs_review"
        if kind == "capture":
            if not re.fullmatch(r"[a-f0-9]{32}", action[key]):
                action["identity_error"] = True
                return "needs_review"
            return "capturing"
        # /decide waits for the queue before returning the decision, whose
        # completion fields differ from the asynchronous queue job's fields.
        if kind == "routing" and action["path"] == "/reasoning/workspace/routing/decide":
            return "complete" if result.get("status") in {"complete", "failed"} else "needs_review"
        return settlement(action, result)
    if result.get("job_id") or result.get("status") in {
        "queued",
        "running",
        "pending",
        "checking",
        "loading",
        "starting",
        "rebooting",
        "stopping",
        "accepted",
        "cancelling",
        "cancelled",
        "interrupted",
        "needs_review",
    }:
        return "needs_review"  # Unknown async contracts are never silently complete.
    return "complete"


def routes(action):
    """Return (status, cancel) paths, including legacy receipt compatibility."""
    if action.get("identity_error"):
        return None, None
    owner, job, operation = action["owner"], action.get("job_id"), action.get("operation_id")
    if any(
        value is not None and (not isinstance(value, str) or not IDENTIFIER.fullmatch(value))
        for value in (job, operation)
    ):
        return None, None
    kind = action.get("settlement")
    if owner == "oida" and job and kind == "processing" and re.fullmatch("kp_[a-f0-9]{32}", job):
        route = "/process/results/" + job
        return route, route + "/cancel"
    if owner == "oida" and job and kind == "acoustic" and re.fullmatch("[a-f0-9]{32}", job):
        return "/embeddings/status", "/embeddings/jobs/" + job + "/cancel"
    if owner == "oida" and operation and kind == "inscription":
        return "/representations/executions/" + operation, None
    if owner == "germ" and job and kind in {None, "germ"}:
        route = "/jobs/" + job
    elif owner == "oida" and job and kind in {"routing", "reasoning"}:
        route = "/reasoning/workspace/" + ("routing/" if kind == "routing" else "") + "jobs/" + job
    elif owner == "akousmata" and job and kind == "acoustic" and re.fullmatch(r"[a-f0-9]{32}", job):
        return "/api/acoustic/status", "/api/acoustic/jobs/" + job + "/cancel"
    elif owner == "oida" and operation and kind in {None, "operation"}:
        route = "/operations/" + operation
    else:
        return None, None
    return route, route + "/cancel"


def settlement(action, result):
    if not isinstance(result, dict):
        return "needs_review"
    for key in ("job_id", "operation_id"):
        if action.get(key) and result.get(key) is not None and result[key] != action[key]:
            return "needs_review"
    kind = action.get("settlement")
    status = result.get("status")
    if kind == "inscription":
        return (
            "complete"
            if result.get("contract") == "oida/representation-execution/v1"
            and result.get("operation_ref") == action.get("operation_id")
            and status in {"completed", "no_response", "failed", "blocked"}
            and isinstance(result.get("finished_at"), str)
            else "needs_review"
        )
    if status in {"interrupted", "needs_review"}:
        return "needs_review"
    if kind == "processing":
        if (
            not action.get("processing_hash")
            or result.get("request_hash") != action["processing_hash"]
            or result.get("id") != action.get("job_id")
        ):
            return "needs_review"
        return (
            "complete"
            if status in {"done", "cancelled", "failed"}
            else "running"
            if status == "running"
            else "needs_review"
        )
    if action["owner"] == "germ":
        if not action.get("job_id") or result.get("job_id") != action["job_id"]:
            return "needs_review"
        metrics = result.get("metrics", {})
        if not isinstance(metrics, dict) or metrics.get("execution_state") in {
            "interrupted",
            "unknown",
        }:
            return "needs_review"
        return "complete" if settled_job(result) else "running"
    if kind in {"routing", "acoustic"}:
        if result.get("id") != action.get("job_id"):
            return "needs_review"
        if status in {"complete", "partial", "failed", "cancelled", "expired"}:
            finished = result.get("finished_at")
            return (
                "complete"
                if type(finished) in {int, float} and math.isfinite(finished) and finished >= 0
                else "needs_review"
            )
        return "running"
    if status in {"done", "error", "failed", "complete", "completed", "refused"}:
        return "complete"
    if (
        action["owner"] == "oida"
        and status == "cancelled"
        and result.get("worker_settled") is True
        and result.get("execution_state") == "settled"
    ):
        return "complete"
    # Oída operation cancellation alone does not establish worker settlement.
    return "running"
