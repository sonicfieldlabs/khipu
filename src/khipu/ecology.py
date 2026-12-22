"""Bounded ecology operations over existing owners; no independent model workers."""

import hashlib
import json
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path

from .operations import BudgetEnded, safe_error


class SharedAnalysis:
    """Process-local reuse inside one execution; caller holds the listening slot."""

    def __init__(self):
        self.entries = OrderedDict()

    def get(self, key):
        value = self.entries.get(key)
        if value is not None:
            self.entries.move_to_end(key)
        return deepcopy(value)

    def put(self, key, result, run_id, operation_id):
        self.entries[key] = dict(result=deepcopy(result), run_id=run_id, operation_id=operation_id)
        while len(self.entries) > 128:
            self.entries.popitem(last=False)


def listen_shared(service, source, run, operation_id):
    options = run["options"]
    receipt = dict(
        reused=False,
        producer_run_id=run["id"],
        operation_id=operation_id,
        independent_corroboration=False,
    )
    key = None
    # Never reuse live acquisitions, mutable upload paths, or a result from another execution.
    if (
        options.get("share_analysis")
        and not source.external
        and not source.allow_external_audio
        and run.get("execution_owner")
        and source.kind in {"library", "simulated"}
    ):
        resolved = service.call(
            "germ",
            f"/workspace/simulated/sources/{source.ref}/resolve"
            if source.kind == "simulated"
            else f"/library/audio/{source.ref}/resolve",
        )
        path = Path(resolved["path"])
        if path.stat().st_size > 512 * 1024 * 1024:
            raise ValueError("Shared analysis source exceeds 512 MiB")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        # T1: the reuse key now also binds the effective model/specialist/
        # configuration/context identity (plan §5.1). Source bytes keep their
        # own hash; the selection digest makes "same analysis" mean the same
        # deployment, route and controls too.
        from .model_contracts import selection_identity

        selected = selection_identity(
            route_preset=source.route_preset,
            listening_mode=source.listening_mode,
            model_id=source.model_id,
            audio_model=source.audio_model,
            harness=source.harness,
            specialist_tasks=source.specialist_tasks,
            specialist_deployments=source.specialist_deployments,
            speech_vad=source.speech_vad,
            speech_alignment=source.speech_alignment,
            speech_language=source.speech_language,
            speech_task=source.speech_task,
            explicit_passes=source.explicit_passes,
            context_refs=source.context_refs,
            focus_question=source.focus_question,
            aperture=source.aperture,
            start_seconds=source.start_seconds,
            seconds=source.seconds,
            max_new_tokens=source.max_new_tokens,
            thinking_budget=source.thinking_budget,
        )
        identity = dict(
            source=source.model_dump(),
            sha256=digest,
            owner=run["execution_owner"],
            controls=service.call("oida", "/listening/options"),
            covenant=service.call("oida", "/listening"),
            selection=selected,
        )
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        receipt.update(
            key=key,
            source_sha256=digest,
            selection_sha256=selected["sha256"],
        )
        cached = service.shared_analysis.get(key)
        if cached:
            receipt.update(
                reused=True, producer_run_id=cached["run_id"], operation_id=cached["operation_id"]
            )
            return cached["result"], receipt
    result = service.listen(source, operation_id=operation_id)
    if key:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Library source changed during analysis; result was not shared")
        # The owner must have confirmed a retained record before a result can be reused.
        from .situated import record_id

        if record_id(result):
            service.shared_analysis.put(key, result, run["id"], operation_id)
    return result, receipt


def retrieve(service, source, rid, mode):
    try:
        result = service.call(
            "akousmata",
            "/api/acoustic/query",
            dict(
                asset_id=("library:" + source.ref)
                if source.kind in {"library", "simulated"}
                else "record:" + rid,
                scope="library",
                limit=12,
                include_generated=False,
            ),
            timeout=330,
        )
        rows = [r for r in result["results"] if not r.get("generated")]
        if mode == "contrast":
            rows.reverse()
        return dict(
            result,
            status="complete",
            results=rows[:6],
            direction=mode,
            interpretation="Less similar within the retrieved shortlist; not global dissimilarity"
            if mode == "contrast"
            else "Acoustic resemblance hypotheses",
        )
    except (InterruptedError, BudgetEnded):
        raise
    except Exception as exc:
        return dict(
            status="unavailable",
            direction=mode,
            results=[],
            reason=safe_error(exc),
            interpretation="No acoustic candidates supplied; existing listening evidence retained",
        )


def generated_review_source(call, source, output, parent_record_id, duration):
    """Resolve generated bytes and discard source-specific window/context state."""
    import math
    import re

    from .listening import DeclaredLineage

    resolved = call("germ", f"/library/audio/{output['key']}/resolve")
    digest = resolved.get("sha256")
    seconds = resolved.get("duration")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Generated review requires a verified output content hash")
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or not math.isfinite(seconds)
        or seconds <= 0
    ):
        raise ValueError("Generated review requires a valid output duration")
    lineage = DeclaredLineage.model_validate(
        {
            "parent_akousma_ids": [parent_record_id] if parent_record_id else [],
            "operation": "generation_review",
            "relations": [
                {
                    "type": "response_to",
                    "target_akousma_id": parent_record_id,
                    "note": "Generated descendant; not independent corroboration",
                }
            ]
            if parent_record_id
            else [],
        }
    )
    value = source.model_dump()
    value.update(
        kind="library",
        ref=output["key"],
        label="Generated response review",
        external=None,
        allow_external_audio=False,
        start_seconds=0.0,
        seconds=min(float(seconds), float(duration), 60.0),
        live_end_seconds=None,
        expected_source_sha256=digest,
        declared_lineage=lineage.model_dump(),
        folder_sweep=None,
        window_bounds=None,
        context_refs=None,
        focus_question=None,
    )
    return type(source).model_validate(value)


def review_output(service, run, source, options):
    """One bounded output review; cannot recursively generate or corroborate its parent."""
    from .resources import listening_slot
    from .situated import record_id

    output = run["results"]["sounds"][0]
    # Finding P1-02. Khipu knows what this review descends from and the
    # owner does not: Oída sees an ordinary library capture. Declaring it here is
    # what stops the join living only in this run receipt, where no exporter can
    # reach it. Records written before this carry an empty parent_akousma_ids and
    # are joined by attestation instead — never by rewriting them (rule 7).
    parent_record_id = run["results"].get("record_id")
    selected = generated_review_source(
        service.call, source, output, parent_record_id, options.duration
    )
    service.stage(run, "generation_review")
    with listening_slot():
        if run["id"] in service.guards:
            service.guards[run["id"]]("generated sound review")
        result = service.listen(
            selected,
            operation_id="control-review-" + hashlib.sha256(run["id"].encode()).hexdigest()[:32],
        )
    rid = record_id(result)
    if not rid:
        raise ValueError("Generated review did not confirm its own Auditum")
    review = dict(
        status="complete",
        subject="generated_output",
        source_sound_key=output["key"],
        parent_record_id=run["results"]["record_id"],
        record_id=rid,
        independent_corroboration=False,
        limitation="Review describes a generated descendant; it is not evidence about the original source.",
    )
    run["results"]["generation_review"] = review
    service.save(run)
    service.done(run, "generation_review", "Generated descendant reviewed separately")


def relation_keys(path, *, generated=False):
    """Count referenced relations, never bare repeated prose or descendant convergence."""
    if generated or path.get("subject_generated"):
        return set()
    return {
        f["text"].strip().casefold()
        for e in path.get("decisions", [])
        for f in e.get("decision", {}).get("findings", [])
        if f.get("kind") in {"relation", "convergence"} and f.get("evidence_refs")
    }


def generated_sound_ids(items):
    generated = {i.get("sound_id") for i in items if i.get("kind") == "generated"} - {None}
    for _ in range(len(items)):
        descendants = {
            i.get("sound_id")
            for i in items
            if any(p in generated for p in i.get("parents", []) if isinstance(p, str))
        } - {None}
        if descendants <= generated:
            break
        generated.update(descendants)
    return generated
