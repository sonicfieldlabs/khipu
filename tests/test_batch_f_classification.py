import copy
import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_eval_phase11 import choice, matrix, reviewed_choices, save_comparison

from khipu.benchmark.api import build_router
from khipu.benchmark.classification import coverage, outcome, summarize, with_coverage
from khipu.benchmark.study_packages import assemble_study, replay_study


def test_missing_and_disputed_reviews_never_become_observed_abstentions():
    for status in ("unreviewed", "single_review", "disputed", None):
        value = outcome(
            "completed", {"status": status, "prediction": "undetermined", "refusal": False}
        )
        assert value == dict(outcome="missing_review", prediction=None, refusal=None)
    assert (
        outcome("completed", dict(status="reviewed", prediction="undetermined", refusal=False))[
            "outcome"
        ]
        == "undetermined"
    )
    assert (
        outcome("completed", dict(status="reviewed", prediction="target", refusal=True))["outcome"]
        == "refused"
    )


@pytest.mark.parametrize(
    "state,expected",
    [
        ("failed", "execution_failed"),
        ("cancelled", "execution_cancelled"),
        ("unknown", "execution_unknown"),
        ("planned", "execution_incomplete"),
    ],
)
def test_execution_state_takes_precedence_even_if_a_review_exists(state, expected):
    value = outcome(state, dict(status="reviewed", prediction="target", refusal=False))
    assert value == dict(outcome=expected, prediction=None, refusal=None)


def test_denominators_exclude_missing_review_failure_and_unknown_gold():
    rows = [
        dict(gold=g, **outcome(status, resolution))
        for g, status, resolution in [
            ("target", "completed", dict(status="reviewed", prediction="target", refusal=False)),
            (
                "target",
                "completed",
                dict(status="reviewed", prediction="undetermined", refusal=False),
            ),
            ("foil", "completed", dict(status="reviewed", prediction="foil", refusal=False)),
            ("foil", "completed", dict(status="reviewed", prediction="undetermined", refusal=True)),
            ("target", "completed", {}),
            ("foil", "failed", {}),
            (None, "completed", dict(status="reviewed", prediction="target", refusal=False)),
        ]
    ]
    report = summarize(rows)
    assert report["assessable"] == 4 and report["excluded"] == 3
    assert report["states"]["missing_review"] == 1
    assert report["states"]["execution_failed"] == 1
    assert report["recall"] == {"target": 0.5, "foil": 0.5}
    assert report["macro_f1"] == pytest.approx(2 / 3)
    assert report["class_coverage"] == 0.5 and report["refusal_rate"] == 0.25
    empty = summarize([dict(gold="target", **outcome("completed", {}))])
    assert empty["assessable"] == 0 and empty["macro_f1"] is None
    assert empty["class_coverage"] is None and empty["recall"]["target"] is None


def test_unreviewed_study_has_null_predictions_and_preserves_exact_v1_package(tmp_path):
    studies, row, campaigns, datasets, dataset, evaluations, reads = matrix(tmp_path, "fart")
    comparison = save_comparison(studies, choice(studies, row))
    original = copy.deepcopy(comparison)
    raw, _ = assemble_study(studies, comparison["id"])
    value = with_coverage(comparison, evaluations, studies)
    assert comparison == original and value["body"] == original["body"]
    assert value["sha256"] == original["sha256"]
    for arm in value["operational_classification"]["arms"]:
        assert arm["states"]["missing_review"] == 1
        assert arm["states"]["undetermined"] == 0 and arm["macro_f1"] is None
        assert arm["outcomes"][0]["prediction"] is None
    assert assemble_study(studies, comparison["id"])[0] == raw
    assert replay_study(raw)["report"]["study_comparison"] == original
    assert value["operational_classification"]["quality_eligible"] is False
    assert original["body"]["rank"] is None


def test_reviewed_abstention_stays_observed_without_a_non_fart_score_baseline(tmp_path):
    studies, row, *_ = matrix(tmp_path, "fart")
    comparison = save_comparison(studies, reviewed_choices(studies, row))
    report = coverage(comparison["body"], studies.evaluations, studies)
    assert "same_arm_fart_baseline_missing" in comparison["body"]["eligibility_reasons"]
    for arm in report["arms"]:
        assert arm["states"]["undetermined"] == 1
        assert arm["states"]["missing_review"] == 0
        assert arm["outcomes"][0]["review_status"] == "reviewed"


def test_api_enriches_preview_and_saved_row_without_changing_hash_or_export(tmp_path):
    studies, row, campaigns, datasets, dataset, evaluations, reads = matrix(tmp_path, "fart")
    request = choice(studies, row)
    native = studies.compare_preview(request)
    app = FastAPI()
    app.include_router(
        build_router({}, service=evaluations.retrospective.service, campaigns=campaigns)
    )
    with TestClient(app, client=("127.0.0.1", 1)) as client:
        base = "/api/owner/benchmark/study-comparisons"
        headers = {"Origin": "http://testserver"}
        preview = client.post(base + "/preview", json=request.model_dump(), headers=headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["sha256"] == native["sha256"]
        assert preview.json()["plan"] == native["plan"]
        saved = client.post(
            base, json=dict(request.model_dump(), expected=native["sha256"]), headers=headers
        )
        assert saved.status_code == 200, saved.text
        identifier = saved.json()["id"]
        fresh = client.get(base + "/" + identifier)
        assert (
            fresh.json()["operational_classification"] == saved.json()["operational_classification"]
        )
        assert "operational_classification" not in studies.store.read(
            "study_comparisons", identifier
        )
        blob = datasets.blob_path(
            datasets.asset(dataset["body"]["items"][0]["asset_ids"][0])[0]["body"]["sha256"]
        )
        blob.unlink()
        refused = client.get(base + "/" + identifier)
        assert refused.status_code == 409
        assert "operational_classification" not in refused.json()


def test_projection_refuses_changed_campaign_binding(tmp_path):
    studies, row, *_ = matrix(tmp_path, "fart")
    plan = studies.compare_preview(choice(studies, row))["plan"]
    forged = copy.deepcopy(plan)
    forged["campaign_hashes"] = dict.fromkeys(plan["campaign_hashes"], "0" * 64)
    with pytest.raises(HTTPException):
        coverage(forged, studies.evaluations, studies)
    assert "prediction" not in json.dumps(plan["configuration"])
