"""Receipt-derived model activity. Proposals are not execution admissions."""

from .accounts import actual_model


def model_telemetry(chains, runs):
    activity, admitted = [], []
    for chain in chains:
        receipts = {
            receipt["decision_id"]: receipt for receipt in chain.get("decision_receipts", [])
        }
        for decision in chain.get("decisions", []):
            receipt = receipts.get(decision["id"], {})
            proposal = decision.get("proposal") or {}
            timestamp = (
                receipt.get("created_at")
                or decision.get("completed_at")
                or decision.get("created_at")
            )
            row = dict(
                id=decision["id"],
                record_id=decision.get("record_id"),
                role="decision",
                timestamp=timestamp,
                provider=decision.get("provider_id"),
                model=proposal.get("actual_model"),
                requested_model=proposal.get("requested_model") or decision.get("model_id"),
                status=decision["status"],
                admission=receipt.get("execution_state", "not_admitted"),
                execution_state=receipt.get("execution_state", "proposed"),
                usage=decision.get("usage"),
                latency_ms=decision.get("model_latency_ms", decision.get("latency_ms")),
                basis=decision.get("basis"),
            )
            activity.append(row)
            if receipt.get("execution_state") in {"admitted", "completed", "rendered", "executed"}:
                admitted.append(
                    {
                        **row,
                        "chain_id": chain["id"],
                        "action": receipt["action"],
                        "summary": receipt.get("summary", "")[:200],
                    }
                )
    for run in runs:
        results = run.get("results") or {}
        for sound in results.get("sounds", []):
            if sound.get("provider"):
                activity.append(
                    dict(
                        id=sound.get("sound_id") or sound.get("key"),
                        role="sounding",
                        timestamp=sound.get("created_at") or run.get("updated_at"),
                        provider=sound["provider"],
                        model=sound.get("model"),
                        requested_model=run.get("options", {}).get("generation_model"),
                        status="rendered",
                        admission="artifact_recovered",
                        execution_state="rendered",
                        basis="GERM output artifact receipt",
                    )
                )
        for index, receipt in enumerate(results.get("pass_provenance", [])):
            actual = actual_model(receipt)
            if isinstance(actual, dict):
                activity.append(
                    dict(
                        id=f"{run['id']}:pass:{index}",
                        role="listening",
                        harness_id="oida",
                        timestamp=receipt.get("completed_at") or run.get("updated_at"),
                        provider=actual.get("provider_id"),
                        model=actual.get("model_id"),
                        requested_model=None,
                        status="completed",
                        admission="recorded",
                        execution_state="completed",
                        basis="Owner listening-pass provenance",
                    )
                )
    activity.sort(key=lambda row: row.get("timestamp") or "", reverse=True)
    admitted.sort(key=lambda row: row.get("timestamp") or "", reverse=True)
    return {
        "model_activity": activity[:200],
        "latest_admitted_decision": admitted[0] if admitted else None,
    }


def direct_activity(request, origins):
    import json
    from datetime import UTC, datetime

    from fastapi import HTTPException

    from .direct_memory import current_records, digest, identifier, reader

    workspace = reader(request)
    runtime = getattr(request.app.state, "harness_runtime", None)
    if not workspace or not runtime or not runtime.ledger:
        return []
    activity = []
    links = {}
    for job in runtime.ledger.recent():
        target = json.loads(job["target"])
        receipt = json.loads(job["body"]) if job["body"] else {}
        rid = identifier(workspace.id, job["operation"])
        usage = receipt.get("usage") or {}
        row = dict(
            id="direct:" + digest(["activity", workspace.id, job["operation"]]),
            role=target["role"],
            harness_id=target["harness_id"],
            provider=target["provider_id"],
            model=receipt.get("effective_model"),
            requested_model=target["model_id"],
            deployment_id=target["deployment_id"],
            effort=receipt.get("effort"),
            status=job["status"],
            execution_state=job["status"],
            admission="reserved" if job["status"] == "reserved" else "recorded",
            timestamp=datetime.fromtimestamp(job["updated"], UTC).isoformat(),
            basis=receipt.get("model_basis") or "Direct harness reservation",
            usage=dict(
                input_tokens=usage.get("inputTokens"),
                output_tokens=usage.get("outputTokens"),
                total_tokens=usage.get("totalTokens"),
            )
            if usage
            else None,
        )
        if job["status"] == "complete" and receipt.get("memory_requested"):
            links[rid] = row
        activity.append(row)
    try:
        for rid in current_records(workspace, origins, list(links)):
            links[rid]["record_id"] = rid
    except HTTPException:
        pass  # Show consumption without a memory link.
    return activity
