"""Receipt-derived model activity. Proposals are not execution admissions."""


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
            actual = receipt.get("actual_model") or receipt.get("audio_model")
            if receipt.get("contract") == "oida/pass-provenance/v1":
                actual = {"provider_id": receipt.get("provider"), "model_id": receipt.get("model")}
            if isinstance(actual, dict):
                activity.append(
                    dict(
                        id=f"{run['id']}:pass:{index}",
                        role="listening",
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
