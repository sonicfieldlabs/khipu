"""Whose account a memory record is.

A record of a listening may be a machine's account, a person's, or both. A person's account is
their own words about a sound: Khipu keeps it for them and shows it on their own pages. It is not
handed to an agent and it does not travel with what the Station shares.
"""

from __future__ import annotations


def is_persons_account(record) -> bool:
    """Whether every listening this record attributes is a person's.

    Read from the record itself, as its owner wrote it: the listener types of its Auditum, and
    Oída's own namespace for a linked human account. A record that mixes a person's listening
    with a machine's is not one: it is read through its owner's disclosure like any other."""
    if not isinstance(record, dict):
        return False
    auditum = record.get("auditum")
    listenings = auditum.get("listenings") if isinstance(auditum, dict) else None
    types = {
        item.get("listener_type")
        for item in listenings or []
        if isinstance(item, dict) and item.get("listener_type")
    }
    if types:
        return types == {"human"}
    modules = record.get("listening")
    return isinstance(modules, dict) and bool(modules) and set(modules) == {"oida.human"}


def note_of(value: dict) -> str | None:
    """The listener's own note on this arrival, or None.

    A note written or corrected after delivery stands, and one withdrawn stays withdrawn. With
    neither, it is the note sent with the delivery, and only when a person's page delivered it:
    what an agent sent as a note is not the listener's words and is never read as such."""
    written = value.get("note")
    if isinstance(written, dict):
        return written.get("text") or None
    if str(value.get("delivered_by") or "").startswith("agent:"):
        return None
    return (value.get("declared") or {}).get("note") or None


def actual_model(receipt):
    """Do not manufacture a deployment from a profile, model path or selection."""
    if not isinstance(receipt, dict):
        return None
    for key in ("actual_audio_model", "actual_model", "audio_model"):
        value = receipt.get(key)
        if isinstance(value, dict) and value.get("model_id"):
            return value
    if receipt.get("contract") == "oida/pass-provenance/v1" and receipt.get("model"):
        return dict(provider_id=receipt.get("provider"), model_id=receipt.get("model"))
    return None


def comparison_attribution(provenance):
    """Preserve each owner invocation. Never bill a whole pass from its first call."""
    receipts = (
        [r for r in provenance if isinstance(r, dict)] if isinstance(provenance, list) else []
    )
    models = [actual_model(r) for r in receipts]
    only = receipts[0] if len(receipts) == 1 else {}
    return dict(
        owner_pass_provenance=receipts,
        actual_models=models,
        actual=models[0] if models and all(m == models[0] for m in models) else None,
        usage=only.get("usage"),
        estimated_cost_usd=only.get("estimated_cost_usd"),
    )


def listening_accounts(record):
    """One view per attributed report. Preserve the native record and its own claim types."""
    from akouo_contract.agent_report import AGENT_REPORT_CONTRACT

    from .direct_memory import PASS, PASS_CONTRACT, REPORT

    modules = record.get("listening") or {}
    auditum = record.get("auditum") or {}
    app = (record.get("provenance") or {}).get("originating_app")
    accounts = []
    for entry in auditum.get("listenings", []):
        if not isinstance(entry, dict):
            continue
        ns = entry.get("report_namespace")
        if not isinstance(ns, str):
            continue
        module = modules.get(ns) or {}
        payload = module.get("payload") if isinstance(module, dict) else None
        if not isinstance(payload, dict):
            continue
        invocations = []
        harness = "oida" if app == "oida" and entry.get("listener_type") == "agent" else None
        context = payload.get("listening_context") or {}
        interval = payload.get("file_window") or payload.get("live_window") or {}
        original = interval.get("source_sha256") if isinstance(interval, dict) else None
        provenance = payload.get("pass_provenance")
        for item in provenance if isinstance(provenance, list) else []:
            if isinstance(item, dict):
                invocations.append(
                    dict(
                        actual=actual_model(item),
                        input=item.get("effective_input"),
                        usage=item.get("usage"),
                        basis=item.get("contract"),
                    )
                )
        if app == "khipu" and ns == REPORT:
            proof = (modules.get(PASS) or {}).get("payload")
            if not isinstance(proof, dict) or proof.get("contract") != PASS_CONTRACT:
                continue
            target = proof["requested"]
            harness = target["harness_id"]
            context = proof["context"]
            audio = proof["audio"]
            original = audio["source_sha256"]
            interval = dict(
                samples=proof["source_interval_samples"], sample_rate_hz=audio["sample_rate"]
            )
            invocations.append(
                dict(
                    actual=dict(
                        provider_id=target["provider_id"],
                        model_id=proof["effective_model"],
                        deployment_id=target["deployment_id"],
                    ),
                    input=audio,
                    usage=proof["usage"],
                    basis=proof["model_basis"],
                    effort=proof["effort"],
                )
            )
        claims = []
        if payload.get("contract") == AGENT_REPORT_CONTRACT:
            claims = [
                {**f["claim"], "category": f.get("category", "undetermined")}
                for f in payload.get("features") or []
                if isinstance(f, dict) and isinstance(f.get("claim"), dict)
            ]
        elif isinstance(payload.get("claim_summary"), dict):
            for category, group in payload["claim_summary"].items():
                if isinstance(group, list):
                    claims.extend(
                        {
                            **(claim if isinstance(claim, dict) else {"statement": str(claim)}),
                            "category": category,
                        }
                        for claim in group[:40]
                    )
        accounts.append(
            dict(
                contract="khipu/listening-account/v1",
                record_id=record["akousma_id"],
                listening_id=entry.get("listening_id"),
                pass_ref=entry.get("listening_pass_ref"),
                listener_id=entry.get("listener_id"),
                listener_type=entry.get("listener_type"),
                report_namespace=ns,
                harness_id=harness,
                invocations=invocations,
                source_sha256=original,
                interval=interval,
                context_policy=context.get("context_policy") if isinstance(context, dict) else None,
                claims=claims,
                limitations=payload.get("limitations") or [],
            )
        )
    return accounts
