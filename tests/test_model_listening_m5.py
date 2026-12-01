"""Comparison reports never manufacture acoustic agreement from model names."""

import json
from copy import deepcopy
from pathlib import Path

from khipu.situated import SituatedRunner


def test_pilot_is_non_runnable_curation_plan():
    data = json.loads(
        (
            Path(__file__).parents[1] / "tests/fixtures/eval/pilot-manifests.synthetic.json"
        ).read_text()
    )
    assert not data["runnable"] and len(data["excerpts"]) == 24
    assert all(
        e["source_sha256"] is None
        and e["rights_status"] == "unverified"
        and "ground_truth_targets" not in e
        for e in data["excerpts"]
    )


def test_comparison_retrieves_accounts_without_inventing_agreement(tmp_path):
    runner = SituatedRunner({}, lambda *a: None, tmp_path)
    original = dict(
        id="chain",
        created_at="fixture",
        status="complete",
        moves=[],
        decisions=[],
        record_ids=["r1", "r2"],
        comparison_manifest=dict(
            passes=[dict(step_id="initial", record_ref="r1"), dict(step_id="p2", record_ref="r2")]
        ),
    )
    runner.save(original)
    calls = []

    def call(owner, path, **kw):
        calls.append(path)
        return {
            "aggregate": {"short_summary": "Rain" if path.endswith("r1") else "No rain; engine"}
        }

    runner.call = call
    before = deepcopy(runner.get("chain")["comparison_manifest"]["passes"])
    result = runner.synthesize("chain")
    assert len(calls) == 2
    assert [x["summary"] for x in result["accounts"]] == ["Rain", "No rain; engine"]
    assert result["semantic_assessment"] == "undetermined"
    assert result["agreements"] == result["disagreements"] == result["omissions"] == []
    assert runner.get("chain")["comparison_manifest"]["passes"] == before


def test_withheld_accounts_are_not_exposed(tmp_path):
    runner = SituatedRunner({}, lambda *a: None, tmp_path)
    runner.save(
        dict(
            id="chain",
            created_at="fixture",
            status="complete",
            moves=[],
            decisions=[],
            record_ids=["private"],
            comparison_manifest=dict(passes=[dict(step_id="p", record_ref="private")]),
        )
    )

    def refuse(*args, **kwargs):
        raise ValueError("withheld")

    runner.call = refuse
    report = runner.synthesize("chain")
    assert report["accounts"][0]["summary"] is None
    assert report["accounts"][0]["status"] == "withheld_or_unavailable"
