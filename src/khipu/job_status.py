"""GERM completion includes worker settlement and its durable receipt."""


def settled_job(value):
    metrics = value.get("metrics") or {}
    return (
        value.get("status") in {"done", "error", "cancelled"}
        and metrics.get("execution_state")
        not in {"admitted", "running", "cancellation_requested", "interrupted", "unknown"}
        and (metrics.get("execution_state") != "settled" or metrics.get("receipt_ready"))
    )
