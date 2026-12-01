#!/usr/bin/env python3
"""Generate Train schemas and labelled canonical fixture examples; no owner I/O."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from khipu.benchmark.imports import canonical  # noqa: E402
from khipu.train.contracts import RECORD_MODELS  # noqa: E402
from khipu.train.storage import sha  # noqa: E402

ID = "a" * 64
examples = {
    "source": dict(
        key=ID, family="fixture-family", rights_basis="Canonical generated software fixture only"
    ),
    "family-registry": dict(
        family="fixture-family", reserved=True, rationale="Canonical reserved fixture"
    ),
    "agent-config": dict(
        name="hmm-0",
        provider="local_ecology",
        model_revision="qwen3.5-4b-4bit@0e7ffd5c629e",
        prompt="Reason through permitted records; do not claim to hear audio",
        tools=["read"],
        decoding="owner_configured",
        qualification="unqualified",
    ),
    "session": dict(
        brief="Canonical fixture",
        sources=[],
        logical_id=ID,
        state="stopped",
        turns=[],
        used_turns=0,
        used_calls=0,
        dialog_bytes=0,
        started_at="2026-10-07T00:00:00+00:00",
        configuration=ID,
        instance="fixture",
        stop_reason="not_executed",
    ),
    "idea": dict(type="question", text="Canonical fixture question", sources=[]),
    "cycle-recipe": dict(recipe="l1", source=ID),
    "cycle-receipt": dict(
        recipe_id=ID,
        source=ID,
        state="not_executed",
        physical_model_calls=0,
        elapsed_seconds=0.0,
        written_bytes=0,
        reason="Canonical fixture only",
        measurements=None,
        full_listening_cycle_complete=False,
    ),
    "cycle-attempt": dict(
        recipe_id=ID,
        source=ID,
        logical_id=ID,
        instance="fixture",
        deadline_at="2026-10-21T00:02:00+00:00",
        seconds=120,
    ),
    "cycle-cancel": dict(attempt_id=ID, origin="user"),
    "cycle-dispatch": dict(
        attempt_id=ID,
        owner="oida",
        route="/listen-event",
        model_id="MOSS-Audio-4B-Instruct",
        owner_profile="mac-mps",
        request_sha256=ID,
    ),
    "research-exposure": dict(
        target=ID,
        references=[
            dict(
                kind="sonicfield",
                reference="sfref:" + ID,
                title="Canonical fixture reference",
                content_sha256=ID,
            )
        ],
    ),
    "tie": dict(
        sources=[ID], recipe_id=ID, input_sha256=ID, origin="unknown", support="undetermined"
    ),
    "review": dict(
        target=ID,
        dimension="evidential_grounding",
        operation="insufficient",
        rationale="Canonical synthetic review example; no human calibration",
        outcome_visibility="unknown_exposure",
        prior_outcome_exposure="unknown",
    ),
    "export-preview": dict(
        track="h_decision",
        selected=[],
        rows=[],
        excluded=0,
        trainable=False,
        gaps=["Canonical fixture only"],
    ),
}


def outputs():
    result = {}
    for kind, model in RECORD_MODELS.items():
        body = model.model_validate(examples[kind]).model_dump()
        shape = model.model_json_schema()
        defs = shape.pop("$defs", {})
        contract = f"khipu/train-{kind}/v1"
        common = dict(
            source_bindings={},
            contract=contract,
            kind=kind,
            workspace=dict(id="fixture-testing", generation="fixture"),
            created_at="2026-10-07T00:00:00+00:00",
            body=body,
            sources=[],
            parents=[],
            key_hash=ID,
            request_hash=ID,
        )
        example = dict(common, id=sha(canonical(common)))
        fields = {k: {"type": "string"} for k in ("id", "created_at", "key_hash", "request_hash")}
        for k in ("id", "key_hash", "request_hash"):
            fields[k]["pattern"] = "^[a-f0-9]{64}$"
        fields.update(
            source_bindings={
                "type": "object",
                "maxProperties": 16,
                "additionalProperties": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            },
            contract={"const": contract},
            kind={"const": kind},
            workspace={
                "type": "object",
                "properties": {"id": {"type": "string"}, "generation": {"type": "string"}},
                "required": ["id", "generation"],
                "additionalProperties": False,
            },
            body=shape,
            sources={
                "type": "array",
                "items": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                "maxItems": 16,
            },
            parents={
                "type": "array",
                "items": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                "maxItems": 200,
            },
        )
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"urn:khipu:train-{kind}:v1",
            "$defs": defs,
            "type": "object",
            "required": list(fields),
            "properties": fields,
            "additionalProperties": False,
        }
        result[ROOT / f"docs/train/schemas/{kind}.json"] = schema
        result[ROOT / f"docs/train/examples/{kind}.json"] = example
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for path, value in outputs().items():
        raw = json.dumps(value, indent=2) + "\n"
        if args.check:
            if not path.is_file() or path.read_text() != raw:
                raise SystemExit(f"Stale Train contract: {path.name}")
        else:
            path.write_text(raw)
    print(
        "Train schemas/examples current"
        if args.check
        else f"Generated {len(RECORD_MODELS)} Train schemas and {len(RECORD_MODELS)} synthetic examples"
    )


if __name__ == "__main__":
    main()
