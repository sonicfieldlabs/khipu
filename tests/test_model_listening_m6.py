import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from khipu.listening import Selection
from khipu.programs import Plan
from khipu.situated import SituatedRunner


def test_m6_store_preservation_and_restart_lifecycle():
    with tempfile.TemporaryDirectory() as tmp:
        origins = {
            "oida": "http://127.0.0.1:8000",
            "germ": "http://127.0.0.1:8001",
            "akousmata": "http://127.0.0.1:8002",
        }
        root_path = Path(tmp)

        # 1. Start original runner instance
        runner1 = SituatedRunner(origins=origins, listen=MagicMock(), root=root_path)

        cid = "chain-preservation-m6"
        manifest = {
            "contract": "centaur/comparison-manifest/v1",
            "initial_record_id": "rec-init-m6",
            "source_sha256": "abcdef" * 10 + "1234",
            "source_interval": {"start_seconds": 0.0, "seconds": 30.0},
            "passes": [
                {
                    "contract": "centaur/comparison-pass/v1",
                    "step_id": "pass-env",
                    "perception_category": "full_system",
                    "route": "field",
                    "modality": "default",
                    "context_policy": "independent",
                    "context_record_refs": [],
                    "status": "complete",
                    "record_ref": "rec-env-01",
                },
                {
                    "contract": "centaur/comparison-pass/v1",
                    "step_id": "pass-music",
                    "perception_category": "full_system",
                    "route": "music",
                    "modality": "default",
                    "context_policy": "informed",
                    "context_record_refs": ["rec-init-m6"],
                    "status": "complete",
                    "record_ref": "rec-mus-01",
                },
            ],
        }

        chain_data = {
            "id": cid,
            "status": "running",
            "origin": "stack",
            "created_at": "2026-09-13T01:00:00Z",
            "record_id": "rec-mus-01",
            "record_ids": ["rec-init-m6", "rec-env-01", "rec-mus-01"],
            "moves": [
                {
                    "action": "relisten",
                    "step_id": "pass-env",
                    "status": "complete",
                    "record_id": "rec-env-01",
                },
                {
                    "action": "relisten",
                    "step_id": "pass-music",
                    "status": "complete",
                    "record_id": "rec-mus-01",
                },
            ],
            "decisions": [],
            "comparison_manifest": manifest,
        }

        runner1.save(chain_data)

        runner1.call = MagicMock(return_value={"summary": "Synthetic retained account"})

        # Compare retained accounts on runner1
        synthesis = runner1.synthesize(cid)
        assert synthesis["contract"] == "centaur/synthesis-report/v1"
        assert synthesis["label"] == "report_comparison"

        # Trigger stop on runner1
        stop_res = runner1.stop(cid)
        assert "stop_requested" in stop_res

        # 2. Simulate complete daemon crash / restart: instantiate runner2 with clean memory
        del runner1

        runner2 = SituatedRunner(origins=origins, listen=MagicMock(), root=root_path)

        # Verify exact rehydration of state
        rehydrated = runner2.get(cid)
        assert rehydrated is not None
        assert rehydrated["id"] == cid
        assert rehydrated["record_ids"] == ["rec-init-m6", "rec-env-01", "rec-mus-01"]
        assert rehydrated["comparison_manifest"]["contract"] == "centaur/comparison-manifest/v1"
        assert len(rehydrated["comparison_manifest"]["passes"]) == 2
        assert rehydrated["synthesis_report"] == synthesis
        assert rehydrated["comparison_manifest"]["synthesis"] == synthesis

        # Verify stop latch works on restarted instance
        stop_res2 = runner2.stop(cid)
        assert stop_res2["stop_requested"] is False


def test_m6_qualification_levels_and_boundaries():
    hashes_path = (
        Path(__file__).resolve().parent.parent
        / "docs"
        / "contracts"
        / "model-listening"
        / "legacy-schema-hashes.json"
    )
    assert hashes_path.exists()
    hashes = json.loads(hashes_path.read_text())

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
        assert (
            hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
            == hashes[cls.__name__]
        )
