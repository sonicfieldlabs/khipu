"""Pure transport transitions; locking, persistence and owner effects stay external."""

from dataclasses import dataclass
from typing import Literal

Mode = Literal["running", "paused", "stopped"]
ActionState = Literal["running", "capturing", "cancelling", "needs_review", "complete", "failed"]


@dataclass(frozen=True)
class Transition:
    mode: Mode
    epoch: int


def command_transition(mode: Mode, epoch: int, action: str, *, unresolved: bool = False):
    if action == "resume":
        if unresolved:
            raise ValueError("Reconcile owned operations and agenda occurrences before resuming")
        return Transition("running", epoch)
    if action == "pause":
        return Transition("stopped" if mode == "stopped" else "paused", epoch)
    if action == "stop":
        return Transition("stopped", epoch + (mode != "stopped"))
    raise ValueError("Choose pause, resume, stop or reconcile")


def action_update_allowed(prior: str | None, status: ActionState) -> bool:
    """A late cancellation acknowledgement cannot overwrite settled work."""
    return not (
        status == "cancelling"
        and prior is not None
        and prior not in {"running", "capturing", "cancelling", "needs_review"}
    )


def dispatch_failure(action: dict, status_code: int) -> ActionState:
    return (
        "failed"
        if status_code in {400, 404, 405, 409, 413, 422, 423, 429}
        and (
            action.get("settlement") == "processing"
            or not (action.get("job_id") or action.get("operation_id"))
        )
        else "needs_review"
    )
