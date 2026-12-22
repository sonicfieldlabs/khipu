"""Milestone M3 tests: Ordered Re-Listening Presets, Excerpt Immutability, and Comparison Manifest."""

import hashlib
import json
import threading
from pathlib import Path

import pytest
from conftest import serves_by_memory
from fastapi import HTTPException

from khipu.listening import Selection, prepare_relistening
from khipu.model_contracts import AudioModel
from khipu.programs import Plan
from khipu.situated import SituatedRunner, compile_relistening_sequence


def make_controls():
    return {
        "route_presets": [
            {
                "id": "basic",
                "name": "Basic Listening",
                "moss_passes": ["events"],
                "enabled_by_default": True,
            },
            {
                "id": "deep",
                "name": "Deep Listening",
                "moss_passes": ["events", "caption"],
                "enabled_by_default": True,
            },
            {
                "id": "signal",
                "name": "Signal Listening",
                "moss_passes": ["events"],
                "enabled_by_default": True,
            },
            {
                "id": "acoustic",
                "name": "Acoustic Space",
                "moss_passes": ["events"],
                "enabled_by_default": True,
            },
        ],
        "models": [
            {
                "id": "model-local-1",
                "name": "MOSS-Audio 4B Instruct",
                "available": True,
                "audio_model": {
                    "provider_id": "local",
                    "model_id": "moss-instruct",
                    "deployment_id": "local-moss",
                },
            },
            {
                "id": "model-cloud-1",
                "name": "Qwen Audio Flash",
                "available": True,
                "audio_model": {
                    "provider_id": "cloud",
                    "model_id": "qwen-flash",
                    "deployment_id": "cloud-qwen",
                },
            },
            {
                "id": "model-cloud-2",
                "name": "Gemini Audio Flash",
                "available": True,
                "audio_model": {
                    "provider_id": "cloud",
                    "model_id": "gemini-flash",
                    "deployment_id": "cloud-gemini",
                },
            },
            {
                "id": "model-offline",
                "name": "Offline Model",
                "available": False,
                "audio_model": {
                    "provider_id": "remote",
                    "model_id": "offline",
                    "deployment_id": "remote-offline",
                },
            },
        ],
    }


def situated_fixture(tmp_path, relistening_config, initial_source=None):
    heard = []
    source = initial_source or Selection(
        kind="library",
        ref="a" * 64,
        label="Rain Sample",
        route_preset="basic",
        model_id="model-local-1",
        seconds=15.0,
        start_seconds=5.0,
    )

    policy = {
        "enabled": True,
        "rules": {"relisten": "never", "continuation": "never", "max_steps": 0},
        "relistening": relistening_config,
    }

    def listen(selection, **kw):
        heard.append((selection, kw))
        idx = len(heard)
        model_name = (
            selection.audio_model.model_id
            if selection.audio_model
            else selection.model_id or "default-model"
        )
        return {
            "result": {
                "result": {
                    "listening_event": {
                        "akousma_id": f"akm_{idx + 1}",
                        "pass_provenance": [
                            {
                                "pass_id": f"pass-{idx}",
                                "model": model_name,
                                "requested_audio_model": (
                                    selection.audio_model.model_dump()
                                    if selection.audio_model
                                    else None
                                ),
                                "actual_audio_model": (
                                    selection.audio_model.model_dump()
                                    if selection.audio_model
                                    else {
                                        "provider_id": "oida_moss",
                                        "model_id": model_name,
                                        "deployment_id": model_name,
                                    }
                                ),
                                "usage": {"input_seconds": selection.seconds, "output_tokens": 120},
                                "estimated_cost_usd": 0.0005,
                                "status": "complete",
                            }
                        ],
                    }
                }
            }
        }

    runner = SituatedRunner({}, listen, tmp_path)

    @serves_by_memory
    def call(owner, path, payload=None, **kwargs):
        if path.endswith("/config"):
            return policy
        if path.endswith("/resolve"):
            return {"sha256": ("2" if "retained-mic" in path else "1") * 64, "duration": 15.0}
        if path == "/workspace/library":
            return {
                "items": [
                    {
                        "key": "a" * 64,
                        "title": "Rain Sample",
                        "sha256": "1" * 64,
                        "memory_ids": ["akm_1"],
                    },
                    {
                        "key": "retained-mic-clip-key",
                        "title": "Live Clip",
                        "sha256": "2" * 64,
                        "memory_ids": ["akm_live_1"],
                    },
                ]
            }
        raise AssertionError(f"Unexpected call: {owner} {path}")

    runner.call = call
    return runner, source, policy, heard


def test_four_pass_relistening_sequence(tmp_path):
    """Initial + 3 re-listenings = 4 total passes, each with intended model and route."""
    model1 = AudioModel(provider_id="local", model_id="moss-instruct", deployment_id="local-moss")
    model2 = AudioModel(provider_id="cloud", model_id="qwen-flash", deployment_id="cloud-qwen")
    model3 = AudioModel(provider_id="cloud", model_id="gemini-flash", deployment_id="cloud-gemini")

    relistening_cfg = {
        "enabled": True,
        "steps": [
            {
                "id": "step-1",
                "route_preset": "deep",
                "audio_model": model1,
                "context_policy": "independent",
            },
            {
                "id": "step-2",
                "route_preset": "signal",
                "audio_model": model2,
                "context_policy": "informed",
            },
            {
                "id": "step-3",
                "route_preset": "acoustic",
                "audio_model": model3,
                "context_policy": "informed",
            },
        ],
    }

    runner, source, policy, heard = situated_fixture(tmp_path, relistening_cfg)
    initial = [
        dict(
            actual_audio_model={"provider_id": "oida_moss", "model_id": name},
            usage={"input_tokens": 23},
        )
        for name in ["first", "second"]
    ]
    chain = runner.follow("akm_1", source, initial_provenance=initial)

    # 3 re-listenings executed (heard has 3 items)
    assert len(heard) == 3
    # Total record IDs = initial (akm_1) + 3 new passes = 4
    assert chain["record_ids"] == ["akm_1", "akm_2", "akm_3", "akm_4"]

    # Verify each re-listening pass had the exact requested route and model
    assert heard[0][0].route_preset == "deep"
    assert heard[0][0].audio_model.model_id == "moss-instruct"
    assert heard[1][0].route_preset == "signal"
    assert heard[1][0].audio_model.model_id == "qwen-flash"
    assert heard[2][0].route_preset == "acoustic"
    assert heard[2][0].audio_model.model_id == "gemini-flash"

    # Verify comparison manifest
    manifest = chain.get("comparison_manifest")
    assert manifest is not None
    assert manifest["contract"] == "centaur/comparison-manifest/v1"
    assert manifest["initial_record_id"] == "akm_1"
    assert manifest["source_sha256"] == "1" * 64
    assert manifest["source_interval"] == {"start_seconds": 0.0, "seconds": 15.0}
    assert len(manifest["passes"]) == 4

    opening = manifest["passes"][0]
    assert opening["actual"] is None and opening["usage"] is None
    assert opening["owner_pass_provenance"] == initial
    assert [m["model_id"] for m in opening["actual_models"]] == ["first", "second"]
    p1, p2, p3 = manifest["passes"][1:]
    assert p1["actual"]["model_id"] == "moss-instruct" and p1["usage"]["output_tokens"] == 120
    assert p1["step_id"] == "step-1"
    assert p1["route"] == "deep"
    assert p1["record_ref"] == "akm_2"
    assert p1["context_policy"] == "independent"
    assert p1["context_record_refs"] == []

    assert p2["step_id"] == "step-2"
    assert p2["route"] == "signal"
    assert p2["record_ref"] == "akm_3"
    assert p2["context_policy"] == "informed"
    assert p2["context_record_refs"] == ["akm_1", "akm_2"]

    assert p3["step_id"] == "step-3"
    assert p3["route"] == "acoustic"
    assert p3["record_ref"] == "akm_4"
    assert p3["context_policy"] == "informed"
    assert p3["context_record_refs"] == ["akm_1", "akm_2", "akm_3"]


def test_same_mode_different_model_not_skipped(tmp_path):
    """Same-mode/different-model passes must NOT be silently skipped."""
    initial_source = Selection(
        kind="library",
        ref="a" * 64,
        label="Rain Sample",
        route_preset="basic",
        model_id="model-local-1",
        seconds=10.0,
    )

    cloud_model = AudioModel(provider_id="cloud", model_id="qwen-flash", deployment_id="cloud-qwen")
    relistening_cfg = {
        "enabled": True,
        "steps": [
            # Same route preset ('basic') but different model!
            {"id": "step-same-route", "route_preset": "basic", "audio_model": cloud_model},
        ],
    }

    runner, source, policy, heard = situated_fixture(
        tmp_path, relistening_cfg, initial_source=initial_source
    )
    chain = runner.follow("akm_1", source)

    assert len(heard) == 1, "Same-mode/different-model was incorrectly skipped!"
    assert heard[0][0].route_preset == "basic"
    assert heard[0][0].audio_model.model_id == "qwen-flash"
    assert chain["record_ids"] == ["akm_1", "akm_2"]

    manifest = chain.get("comparison_manifest")
    assert len(manifest["passes"]) == 2
    assert manifest["passes"][1]["route"] == "basic"
    assert manifest["passes"][1]["requested"]["model_id"] == "qwen-flash"


def test_different_mode_same_model(tmp_path):
    """Different-mode/same-model passes execute cleanly with inherited model."""
    initial_source = Selection(
        kind="library",
        ref="a" * 64,
        label="Rain Sample",
        route_preset="basic",
        model_id="model-local-1",
        seconds=10.0,
    )

    relistening_cfg = {
        "enabled": True,
        "steps": [
            # Different route preset ('deep'), no model specified -> inherits model-local-1
            {"id": "step-inherited-model", "route_preset": "deep"},
        ],
    }

    runner, source, policy, heard = situated_fixture(
        tmp_path, relistening_cfg, initial_source=initial_source
    )
    chain = runner.follow("akm_1", source)

    assert len(heard) == 1
    assert heard[0][0].route_preset == "deep"
    assert heard[0][0].model_id == "model-local-1"
    assert chain["record_ids"] == ["akm_1", "akm_2"]


def test_immutable_excerpt_reuse_and_60s_cap(tmp_path):
    """Re-listening reuses retained library clip for mic without recapture and caps at 60s."""
    live_mic_source = Selection(
        kind="microphone",
        ref="0" * 32,
        label="Macbook Mic",
        route_preset="basic",
        model_id="model-local-1",
        seconds=60.0,
    )

    relistening_cfg = {
        "enabled": True,
        "steps": [{"id": "step-1", "route_preset": "deep"}],
    }

    runner, source, policy, heard = situated_fixture(
        tmp_path, relistening_cfg, initial_source=live_mic_source
    )
    runner.follow("akm_live_1", source)

    assert len(heard) == 1
    # Microphone was converted to retained library clip; no fresh capture!
    assert heard[0][0].kind == "library"
    assert heard[0][0].ref == "retained-mic-clip-key"
    assert heard[0][0].start_seconds == 0
    assert heard[0][0].seconds == 15.0  # actual retained clip, not requested capture length


def test_missing_live_clip_refuses_recapture(tmp_path):
    """Missing retained clip for live source raises error; never substitutes new live capture."""
    live_mic_source = Selection(
        kind="microphone",
        ref="0" * 32,
        label="Macbook Mic",
        route_preset="basic",
        model_id="model-local-1",
    )

    relistening_cfg = {
        "enabled": True,
        "steps": [{"id": "step-1", "route_preset": "deep"}],
    }

    runner, source, policy, heard = situated_fixture(
        tmp_path, relistening_cfg, initial_source=live_mic_source
    )
    # akm_unknown has no retained clip in /workspace/library
    chain = runner.follow("akm_unknown", source)
    assert chain["status"] == "failed"
    assert "retained original excerpt" in chain["error"]
    assert not heard


def test_legacy_preset_migration(tmp_path):
    """Legacy configuration with modalities list compiles to equivalent steps with inherited model."""
    legacy_cfg = {
        "enabled": True,
        "modalities": ["deep", "signal"],
    }

    source = Selection(
        kind="library",
        ref="a" * 64,
        label="Rain Sample",
        route_preset="basic",
        model_id="model-local-1",
    )

    steps = compile_relistening_sequence(legacy_cfg, source)
    assert len(steps) == 2
    assert steps[0]["route_preset"] == "deep"
    assert steps[0]["model_id"] == "model-local-1"
    assert steps[0]["context_policy"] == "independent"
    assert steps[1]["route_preset"] == "signal"
    assert steps[1]["model_id"] == "model-local-1"

    # Execute with legacy config
    runner, source, policy, heard = situated_fixture(tmp_path, legacy_cfg, initial_source=source)
    chain = runner.follow("akm_1", source)
    assert len(heard) == 2
    assert chain["record_ids"] == ["akm_1", "akm_2", "akm_3"]


def test_stop_latch_halts_relistening_passes(tmp_path):
    """When stop event is triggered, subsequent re-listening passes halt cleanly."""
    stop_event = threading.Event()

    relistening_cfg = {
        "enabled": True,
        "steps": [
            {"id": "step-1", "route_preset": "deep"},
            {"id": "step-2", "route_preset": "signal"},
            {"id": "step-3", "route_preset": "acoustic"},
        ],
    }

    runner, source, policy, heard = situated_fixture(tmp_path, relistening_cfg)

    # Set stop before step 2 runs
    orig_listen = runner.listen

    def listen_and_stop(sel, **kw):
        res = orig_listen(sel, **kw)
        stop_event.set()
        return res

    runner.listen = listen_and_stop

    chain = runner.follow("akm_1", source, stop_event=stop_event)

    # Only step-1 ran before stop halted step-2 and step-3
    assert len(heard) == 1
    assert chain["record_ids"] == ["akm_1", "akm_2"]


def test_prepare_relistening_validates_steps():
    """prepare_relistening checks routes and models across all steps."""
    controls = make_controls()
    source = Selection(
        kind="library",
        ref="a" * 64,
        label="Sample",
        route_preset="basic",
        model_id="model-local-1",
    )

    # An external legacy row is never a local profile, even as a later step.
    legacy_policy = {
        "relistening": {
            "enabled": True,
            "steps": [
                {"route_preset": "deep", "model_id": "model-cloud-1"},
                {"route_preset": "signal", "model_id": "model-cloud-2"},
            ],
        }
    }
    with pytest.raises(HTTPException, match="explicit audio deployment"):
        prepare_relistening(source, legacy_policy, controls)
    valid_policy = {
        "relistening": {
            "enabled": True,
            "steps": [
                {"route_preset": mode, "audio_model": controls["models"][index]["audio_model"]}
                for index, mode in enumerate(("deep", "signal"), start=1)
            ],
        }
    }
    source.allow_external_audio = True
    from khipu.external_access import ExternalAccess

    source.external = ExternalAccess(
        kind=source.kind, ref=source.ref, speech=True, text=True, memory=True
    )
    result = prepare_relistening(source, valid_policy, controls)
    assert result.model_id == "model-local-1"

    # Invalid route in steps raises 400
    invalid_route_policy = {
        "relistening": {
            "enabled": True,
            "steps": [{"route_preset": "unknown-route", "model_id": "model-cloud-1"}],
        }
    }
    with pytest.raises(HTTPException) as exc:
        prepare_relistening(source, invalid_route_policy, controls)
    assert exc.value.status_code == 400

    # Unavailable model in steps raises 400
    invalid_model_policy = {
        "relistening": {
            "enabled": True,
            "steps": [{"route_preset": "deep", "model_id": "model-offline"}],
        }
    }
    with pytest.raises(HTTPException) as exc:
        prepare_relistening(source, invalid_model_policy, controls)
    assert exc.value.status_code == 400

    # More than 8 steps raises 400
    too_many_steps_policy = {
        "relistening": {
            "enabled": True,
            "steps": [{"route_preset": "deep"} for _ in range(9)],
        }
    }
    with pytest.raises(HTTPException) as exc:
        prepare_relistening(source, too_many_steps_policy, controls)
    assert exc.value.status_code == 400


def test_frozen_schema_hashes_m3():
    root = Path(__file__).resolve().parents[1] / "docs/contracts/model-listening"
    hashes = json.loads((root / "legacy-schema-hashes.json").read_text())
    for cls in [Selection, Plan]:
        schema = cls.model_json_schema()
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
        computed = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
        assert computed == hashes[cls.__name__]
