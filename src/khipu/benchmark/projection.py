"""Allowlisted observational metadata; no prompts, answers, gold or cached audio."""

from __future__ import annotations

import json
import math
from datetime import datetime
from urllib.parse import urlencode

from ..station_projection import ROUTING_DECISION, leaf
from .sources import digest


def obj(value):
    return value if isinstance(value, dict) else {}


def array(value):
    return value if isinstance(value, list) else []


def text(value):
    return value[:240] if isinstance(value, str) and value else None


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value if parsed.tzinfo else None
    except ValueError:
        return None


def dependencies(payload):
    records = set()
    decisions = set()
    links = set()
    pending = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if value.get("contract") == ROUTING_DECISION and isinstance(value.get("id"), str):
                decisions.add(value["id"])
            for key, child in value.items():
                if key in {
                    "gold",
                    "reference_assets",
                    "reference_units",
                    "expected_answer",
                    "judge_results",
                }:
                    continue
                if key in {"decision_id", "routing_decision_id"} and isinstance(child, str):
                    decisions.add(child)
                if key in {"record_id", "record_ref", "akousma_id"} and isinstance(child, str):
                    records.add(child)
                elif key in {"record_ids", "memory_ids", "context_record_refs"} and isinstance(
                    child, list
                ):
                    records.update(i for i in child if isinstance(i, str))
                elif key in {"run_ids", "agent_ids"} and isinstance(child, list):
                    links.update(i for i in child if isinstance(i, str))
                elif key in {
                    "reasoning_chain_id",
                    "execution_id",
                    "program_id",
                    "run_id",
                } and isinstance(child, str):
                    links.add(child)
                if isinstance(child, (dict, list)):
                    pending.append(child)
        elif isinstance(value, list):
            pending.extend(child for child in value if isinstance(child, (dict, list)))
    return records, decisions, links


def accessible(receipts, reads):
    """Fresh owner proofs, including explicitly linked child dependencies.

    Permission failures exclude entire dependent receipts from every projection,
    filter and aggregate. No content-bearing derived cache needs to be purged.
    """
    deps = [r["deps"] if "deps" in r else dependencies(r["payload"]) for r in receipts]
    all_records = set().union(*(d[0] for d in deps)) if deps else set()
    all_decisions = set().union(*(d[1] for d in deps)) if deps else set()
    try:
        visibility = reads.visibility(sorted(all_records)) if all_records else {}
    except Exception:
        visibility = {}
    try:
        disclosed = reads.routing_disclosed(sorted(all_decisions)) if all_decisions else {}
    except Exception:
        disclosed = {}
    withheld = {
        i
        for i, (records, decisions, _) in enumerate(deps)
        if any(visibility.get(r) != "available" for r in records)
        or any(disclosed.get(d) is not True for d in decisions)
    }
    # A parent depending on a withdrawn child cannot expose its cached projection.
    while True:
        blocked_ids = {receipts[i]["id"] for i in withheld}
        more = {i for i, (_, _, links) in enumerate(deps) if links & blocked_ids}
        if more <= withheld:
            break
        withheld |= more
    return [r for i, r in enumerate(receipts) if i not in withheld], withheld, deps


def model_label(value):
    """A model named by a local path shows only its last component; ids keep their owner."""
    if not isinstance(value, str) or not value:
        return None
    local = value.startswith(("/", "~", "\\")) or value[1:3] in (":\\", ":/")
    return text(leaf(value) if local else value)


def activity(payload, source, receipt_key):
    """Keep evidence units separate; a pass/artifact is not a physical model call."""
    result = obj(payload.get("results"))
    out = []

    def add(
        unit,
        native_id,
        value,
        provider=None,
        model=None,
        deployment=None,
        requested=None,
        timing=None,
        timing_basis=None,
    ):
        usage = obj(value.get("usage"))
        out.append(
            dict(
                key=digest(
                    json.dumps(
                        [unit, native_id, value, payload.get("evidence_class", "observational")],
                        sort_keys=True,
                        default=str,
                    ).encode()
                ),
                receipt_key=receipt_key,
                unit=unit,
                evidence_class="fixture"
                if payload.get("evidence_class") == "fixture"
                else "observational",
                provider=text(provider),
                model=model_label(model),
                deployment=text(deployment),
                requested_model=model_label(requested),
                status=text(value.get("status")) or "unknown",
                latency_ms=number(timing),
                latency_basis=timing_basis if number(timing) is not None else None,
                input_tokens=number(usage.get("input_tokens")),
                output_tokens=number(usage.get("output_tokens")),
                cost_usd=number(value.get("reported_cost_usd", value.get("cost_usd"))),
                physical_model_calls=None,
            )
        )

    if source == "runs":
        record = text(result.get("record_id"))
        for index, raw in enumerate(array(result.get("pass_provenance"))):
            if not isinstance(raw, dict):
                continue
            p = obj(raw)
            actual = obj(
                p.get("actual_audio_model") or p.get("actual_model") or p.get("audio_model")
            )
            add(
                "listening_pass",
                p.get("pass_id") or f"{record or receipt_key}:{index}",
                p,
                provider=actual.get("provider_id") or p.get("provider"),
                model=actual.get("model_id") or p.get("model"),
                deployment=actual.get("deployment_id"),
                requested=obj(p.get("requested_audio_model")).get("model_id"),
                timing=p.get("model_latency_ms"),
                timing_basis="model",
            )
        for index, raw in enumerate(array(result.get("sounds"))):
            if not isinstance(raw, dict):
                continue
            sound = obj(raw)
            add(
                "output_artifact",
                sound.get("sound_id") or sound.get("key") or f"{receipt_key}:{index}",
                {**sound, "status": "rendered"},
                provider=sound.get("provider"),
                model=sound.get("model"),
            )
    if source == "attention":
        for index, raw in enumerate(array(payload.get("decisions"))):
            if not isinstance(raw, dict):
                continue
            decision = obj(raw)
            actual = obj(decision.get("proposal")).get("actual_model")
            identity = obj(actual)
            add(
                "decision",
                decision.get("id") or f"{receipt_key}:{index}",
                decision,
                provider=identity.get("provider_id") or decision.get("provider_id"),
                model=identity.get("model_id") or (actual if isinstance(actual, str) else None),
                deployment=identity.get("deployment_id"),
                requested=decision.get("model_id"),
                timing=decision.get("model_latency_ms"),
                timing_basis="model",
            )
    if source == "operations":
        # observe() records the whole owner operation's wall time, not model time.
        add(
            "owner_operation",
            receipt_key,
            payload,
            provider=payload.get("owner"),
            model=payload.get("model"),
            timing=payload.get("latency_ms"),
            timing_basis="owner_wall",
        )
    return out


def project(receipt, deps):
    p = receipt["payload"]
    kind = receipt["kind"]
    if kind == "program":
        proposed = obj(p.get("plan")).get("kind")
        kind = proposed if proposed in {"chain", "loop"} else "program"
    status = text(p.get("status")) or "unknown"
    # A snapshot captures other receipts; it is not another execution.
    if kind == "snapshot":
        status = "retained"
    created = timestamp(p.get("created_at") or p.get("captured_at"))
    completed = timestamp(p.get("completed_at"))
    duration = None
    if created and completed:
        duration = number(
            (
                datetime.fromisoformat(completed.replace("Z", "+00:00"))
                - datetime.fromisoformat(created.replace("Z", "+00:00"))
            ).total_seconds()
            * 1000
        )
    can_history = kind in {"run", "chain", "loop", "swarm", "attention", "discovery", "schedule"}
    can_station = kind in {"run", "chain", "loop", "swarm", "attention", "discovery"}
    key = f"{kind}:{receipt['id']}"
    rows = activity(p, receipt["source"], receipt["key"])
    return dict(
        key=receipt["key"],
        source=receipt["source"],
        id=receipt["id"],
        kind=kind,
        status=status,
        created_at=created,
        updated_at=timestamp(p.get("updated_at")),
        completed_at=completed,
        duration_ms=duration,
        duration_basis="end_to_end" if duration is not None else None,
        sha256=receipt["sha256"],
        payload_sha256=receipt["payload_sha256"],
        hash_basis="SHA-256 of compact JSON [payload_sha256, source id, authoritative status column]",
        source_contract=text(p.get("contract")),
        origin="retained_khipu_activity",
        evidence_class="fixture" if p.get("evidence_class") == "fixture" else "observational",
        evaluation_level="unscored",
        exercise=None,
        condition=None,
        disclosure="available",
        input_availability="not_checked",
        record_ids=sorted(deps[0]),
        decision_count=len(deps[1]),
        activities=rows,
        history_url="/history?" + urlencode({"execution": key}) if can_history else None,
        station_url="/station?" + urlencode({"mode": "replay", "session": key})
        if can_station
        else None,
    )


def summarize(rows):
    statuses, groups, seen = {}, {}, set()
    for row in rows:
        statuses[row["status"]] = statuses.get(row["status"], 0) + 1
        for a in row["activities"]:
            if a["key"] in seen:
                continue
            seen.add(a["key"])
            group_key = model_key(a)
            group = groups.setdefault(
                group_key,
                dict(
                    key=group_key,
                    unit=a["unit"],
                    evidence_class=a["evidence_class"],
                    provider=a["provider"],
                    model=a["model"],
                    deployment=a["deployment"],
                    count=0,
                    statuses={},
                    model_ms=[],
                    owner_ms=[],
                    input_tokens=[],
                    output_tokens=[],
                    costs=[],
                ),
            )
            group["count"] += 1
            group["statuses"][a["status"]] = group["statuses"].get(a["status"], 0) + 1
            if a["latency_basis"] == "model":
                group["model_ms"].append(a["latency_ms"])
            if a["latency_basis"] == "owner_wall":
                group["owner_ms"].append(a["latency_ms"])
            for key, source in (
                ("input_tokens", "input_tokens"),
                ("output_tokens", "output_tokens"),
                ("costs", "cost_usd"),
            ):
                if a[source] is not None:
                    group[key].append(a[source])
    result = []
    for group in groups.values():
        for values, target in (
            ("model_ms", "model_latency_ms"),
            ("owner_ms", "owner_wall_ms"),
            ("input_tokens", "input_tokens"),
            ("output_tokens", "output_tokens"),
            ("costs", "cost_usd"),
        ):
            reported = group.pop(values)
            group[target] = dict(
                reported=len(reported),
                missing=group["count"] - len(reported),
                value=(sum(reported) / len(reported) if "ms" in values else sum(reported))
                if reported
                else None,
                aggregation="mean" if "ms" in values else "reported_sum",
            )
        result.append(group)
    return dict(
        receipts=len(rows),
        statuses=statuses,
        models=sorted(result, key=lambda g: (-g["count"], g["key"])),
        physical_model_calls=None,
        quality_score=None,
    )


def model_key(activity_row):
    return digest(
        "\0".join(
            str(activity_row[k] or "")
            for k in ("unit", "provider", "model", "deployment", "evidence_class")
        ).encode()
    )
