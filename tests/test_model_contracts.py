import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from khipu.listening import Selection
from khipu.model_contracts import ListeningSequence, ModelSelection, PassReceipt, admit
from khipu.programs import Plan

ROOT = Path(__file__).resolve().parents[1] / "docs/contracts/model-listening"


def fixture():
    model = dict(provider_id="google", model_id="fixture-model", deployment_id="fixture")
    return dict(
        contract="centaur/listening-sequence/v1",
        excerpt=dict(
            source_ref="fixture",
            source_sha256="b" * 64,
            sha256="a" * 64,
            start_sample=0,
            end_sample=960000,
            sample_rate=16000,
        ),
        steps=[
            dict(id=f"pass-{i}", audio_model=model, route="basic", modality="field")
            for i in range(4)
        ],
        max_calls=8,
        max_cost_usd=5.0,
    )


def test_initial_plus_three_and_role_admission():
    seq = ListeningSequence.model_validate(fixture())
    deployment = dict(provider_id="google", model_id="fixture-model", roles=["perception"])
    assert len(admit(seq, {"fixture": deployment}, {"basic": ["perception"]}, {"field"}).steps) == 4
    for deployments, routes, modes in [
        ({}, {"basic": []}, {"field"}),
        ({"fixture": deployment}, {"basic": ["asr"]}, {"field"}),
        ({"fixture": deployment}, {"basic": []}, {"unknown"}),
    ]:
        with pytest.raises(ValueError):
            admit(seq, deployments, routes, modes)


@pytest.mark.parametrize(
    "mutation", ["duplicate", "forward", "independent", "long", "budget", "url", "extra"]
)
def test_refusals(mutation):
    v = fixture()
    if mutation == "duplicate":
        v["steps"][1]["id"] = "pass-0"
    if mutation == "forward":
        v["steps"][0].update(context="informed", context_steps=["pass-1"])
    if mutation == "independent":
        v["steps"][1]["context_steps"] = ["pass-0"]
    if mutation == "long":
        v["excerpt"]["end_sample"] += 1
    if mutation == "budget":
        v["max_cost_usd"] = float("nan")
    if mutation == "url":
        v["steps"][0]["audio_model"]["deployment_id"] = "https://remote"
    if mutation == "extra":
        v["api_key"] = "not-a-secret-fixture"
    with pytest.raises(ValidationError):
        ListeningSequence.model_validate(v)


def test_legacy_and_conflicting_selection():
    assert ModelSelection(model_id="thinking").model_id == "thinking"
    with pytest.raises(ValidationError):
        ModelSelection(model_id="thinking", audio_model=fixture()["steps"][0]["audio_model"])
    for cls in [Selection, Plan]:
        hashes = json.loads((ROOT / "legacy-schema-hashes.json").read_text())
        schema = cls.model_json_schema()
        # M1 adds only the optional selector. Keep the frozen M0 legacy shape.
        definitions = schema.get("$defs", {})
        definitions.pop("AudioModel", None)
        definitions.pop("DeclaredLineage", None)
        definitions.pop("DeclaredRelation", None)
        # T1 (20 Sept 2026): the run now carries an optional decision-routing
        # selection; naming the added shape keeps the legacy hash honest.
        definitions.pop("DecisionSettings", None)
        definitions.pop("DecisionLimits", None)
        # Optional exact harness pins are outside the frozen legacy shape.
        definitions.pop("HarnessTarget", None)
        definitions.pop("ExternalAccess", None)
        # Listening circuits (30 Oct 2026): a run may carry its station rules.
        definitions.pop("StationRules", None)
        # A circuit may name the score that set it (13 Nov 2026).
        definitions.pop("ScoreRef", None)
        for node in [schema, *definitions.values()]:
            # Speech quality is the fourth opt-in lane added after M0.
            tasks = node.get("properties", {}).get("specialist_tasks")
            if tasks:
                tasks["items"]["enum"] = ["tag_events", "track_beats", "transcribe"]
                tasks["maxItems"] = 3
                node["properties"].pop("speech_task", None)
            node.get("properties", {}).pop("audio_model", None)
            for added in [
                "external",
                "harness",
                "reasoning_harness",
                "decision_harness",
                "reasoning_effort",
                "decision_effort",
                "allow_external_audio",
                "explicit_passes",
                "context_refs",
                "focus_question",
                "expected_source_sha256",
                # Added after these hashes were frozen. Naming them keeps the
                # historical shape checkable while the contract grows, which is
                # why the fields are published in the schema rather than hidden.
                "retention_mode",
                "buffer_ttl_seconds",
                "initiator_class",
                "uncertainty_output",
                # Added 15 Sept 2026 for finding P1-02: the caller may declare
                # what a listening descends from, so a generated-sound review
                # stops being joined only inside a run receipt.
                "declared_lineage",
                # T1: the decision-routing selection travels with the run.
                "decision",
                # T5: specialist deployments name a task + AudioModel.
                "specialist_deployments",
                # V04 (24 Sept 2026): limits may make the time window a deadline.
                "deadline",
                # Listening circuits (30 Oct 2026): the run's station rules.
                "circuit",
                # Pass limits (11 Nov 2026): a ceiling on new tokens and a Thinking budget.
                "max_new_tokens",
                "thinking_budget",
            ]:
                node.get("properties", {}).pop(added, None)
        assert (
            hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
            == hashes[cls.__name__]
        )


def test_schemas_are_generated_from_validators():
    for cls in [ModelSelection, ListeningSequence, PassReceipt]:
        assert (
            json.loads((ROOT / (cls.__name__ + ".schema.json")).read_text())
            == cls.model_json_schema()
        )


def test_informed_context_must_be_explicit():
    v = deepcopy(fixture())
    v["steps"][1].update(context="informed", context_steps=["pass-0"])
    assert ListeningSequence.model_validate(v).steps[1].context == "informed"


def test_receipt_unknown_usage_and_no_substitution():
    model = fixture()["steps"][0]["audio_model"]
    value = dict(
        contract="centaur/listening-pass/v1",
        step_id="pass-0",
        requested=model,
        actual=model,
        revision=None,
        excerpt=fixture()["excerpt"],
        submitted_sha256="c" * 64,
        transformations=["mono rendition"],
        input_binding="unknown",
        route="basic",
        modality="field",
        prompt_sha256="d" * 64,
        context_record_refs=[],
        status="complete",
        request_id=None,
        started_at="2026-09-12T00:00:00Z",
        ended_at="2026-09-12T00:00:01Z",
        latency_ms=1000,
        input_tokens=None,
        output_tokens=None,
        estimated_cost_usd=0.01,
        reported_cost_usd=None,
        record_ref="fixture-record",
        limitations=["Provider preprocessing unobservable"],
    )
    assert PassReceipt.model_validate(value).input_tokens is None
    for change in [
        dict(actual={**model, "model_id": "substitute"}),
        dict(submitted_sha256=None),
        dict(reported_cost_usd=-1.0),
        dict(api_key="fixture"),
    ]:
        with pytest.raises(ValidationError):
            PassReceipt.model_validate({**value, **change})
    (ROOT / "pass.example.json").read_text()  # Retained portable fixture exists.


def test_portable_examples_and_receipt_binding():
    from jsonschema import Draft202012Validator

    from khipu.model_contracts import bind_receipt

    values = {}
    for cls, name in [(ListeningSequence, "sequence"), (PassReceipt, "pass")]:
        value = json.loads((ROOT / (name + ".example.json")).read_text())
        Draft202012Validator(cls.model_json_schema()).validate(value)
        values[name] = cls.model_validate(value)
    assert bind_receipt(values["sequence"], values["pass"]).step_id == "pass-0"
    changed = values["pass"].model_copy(update={"modality": "other"})
    with pytest.raises(ValueError, match="does not match"):
        bind_receipt(values["sequence"], changed)
