import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_eval_campaigns import engine, freeze, settle

from khipu.benchmark.api import build_router
from khipu.benchmark.estimators import aci, composite, confusion, paired
from khipu.benchmark.evaluation_store import EvaluationStore
from khipu.benchmark.evaluations import (
    Choice,
    Comparison,
    EvaluationRequest,
    Evaluations,
    Reference,
    Review,
    Selection,
    score_review,
)
from khipu.benchmark.rubrics import rubric
from khipu.benchmark.service import BenchmarkService


def campaign(tmp_path, config=None, key="one"):
    c = engine(tmp_path)
    cid = freeze(c, config, key)
    c.start(cid)
    settle(c)
    return c, cid


def selected(c, cid, ex="soundscape_to_text"):
    t = next(t for t in c.detail(cid)["trials"] if t["exercise"] == ex)
    return Selection(campaign_id=cid, trial_id=t["id"])


def annotate(e, selection, author="curator", key="reference"):
    p = e.preview(selection)["plan"]
    return e.reference(
        Reference(
            item_id=p["spec"]["item_id"],
            author=author,
            assertions=[
                dict(
                    id=k,
                    clip_id=p["spec"]["clip_id"],
                    criterion=k,
                    text="Synthetic assertion for software conformance only",
                    basis="synthetic_generator",
                    source="test fixture",
                )
                for k in p["task"]["rubric"]["criteria"]
            ],
            idempotency_key=key,
        )
    )


def evaluation(e, selection, key="evaluation"):
    p = e.preview(selection)
    return e.create(
        EvaluationRequest(**selection.model_dump(), expected=p["sha256"], idempotency_key=key)
    )


def review(e, identifier, reviewer="listener-a", value=None, **kwargs):
    task = e.task(identifier)
    payload = dict(
        prior_score_exposure=bool(kwargs.get("parents")),
        evaluation_id=identifier,
        task_sha256=task["sha256"],
        reviewer=reviewer,
        blind_attestation=True,
        idempotency_key="review",
        grades={
            k: dict(
                score=value,
                rationale="Evidence unavailable" if value is None else "Test fixture alignment",
                quote="" if value is None else task["text"],
                reference_assertions=[] if value is None else [k],
            )
            for k in task["rubric"]["criteria"]
        },
        **kwargs,
    )
    return e.review(Review(**payload))


def test_preview_is_pure_binds_seal_and_blind_task(tmp_path):
    c, cid = campaign(tmp_path)
    e = Evaluations(c)
    s = selected(c, cid)
    assert e.list("evaluations") == {"evaluations": [], "unavailable": 0}
    p = e.preview(s)
    assert not (tmp_path / "benchmark/evaluation").exists()
    assert p["plan"]["diagnostics"]["schema_valid"] is False
    assert p["plan"]["diagnostics"]["quality_score"] is None
    ev = evaluation(e, s)
    assert evaluation(e, s)["id"] == ev["id"]
    task = e.task(ev["id"])
    assert set(task) == {"contract", "text", "reference", "rubric", "blinding", "id", "sha256"}
    for secret in (cid, s.trial_id, "deployment", "envelope", "condition", "prior_scores"):
        assert secret not in {k for k in task if k != "blinding"}
    assert cid not in json.dumps(task) and s.trial_id not in json.dumps(task)
    assert ev["body"]["evidence_class"] == "fixture" and not ev["body"]["quality_eligible"]
    with pytest.raises(HTTPException):
        e.create(EvaluationRequest(**s.model_dump(), expected="0" * 64, idempotency_key="bad"))


def test_missing_reference_never_becomes_zero_or_renormalized(tmp_path):
    c, cid = campaign(tmp_path)
    e = Evaluations(c)
    ev = evaluation(e, selected(c, cid))
    r = review(e, ev["id"])
    assert r["body"]["result"]["score"] is None and r["body"]["result"]["assessed_weight"] == 0
    with pytest.raises(HTTPException):
        review(e, ev["id"], "other", 4)
    rules = rubric("sound_matter")
    grades = {k: {"score": 4} for k in rules["criteria"]}
    grades["timbre_sonic_matter"]["score"] = None
    scored = score_review({"grades": grades, "penalties": []}, rules)
    assert scored["subtotal"] == 80 and scored["score"] is None


def test_references_independence_adjudication_and_no_gold_promotion(tmp_path):
    c, cid = campaign(tmp_path)
    e = Evaluations(c)
    s = selected(c, cid)
    a, b = annotate(e, s), annotate(e, s, "second", "second")
    data = {k: a["body"][k] for k in ("item_id", "assertions")}
    r = e.reference(
        Reference(
            **data,
            author="third",
            parents=[a["id"], b["id"]],
            adjudication="Resolved source disagreement",
            idempotency_key="third",
        )
    )
    assert not r["body"]["semantic_gold_available"] and not r["body"]["quality_eligible"]
    with pytest.raises(HTTPException):
        e.reference(
            Reference(
                **data,
                author="curator",
                parents=[a["id"], b["id"]],
                adjudication="not independent",
                idempotency_key="bad",
            )
        )
    ev = evaluation(e, s.model_copy(update={"reference_id": r["id"]}))
    for author in ("curator", "second", "third", " CURATOR "):
        with pytest.raises(HTTPException):
            review(e, ev["id"], author, 4)


def test_two_reviews_disagreement_and_additive_adjudication(tmp_path):
    c, cid = campaign(tmp_path)
    e = Evaluations(c)
    s = selected(c, cid)
    ref = annotate(e, s)
    ev = evaluation(e, s.model_copy(update={"reference_id": ref["id"]}))
    a = review(e, ev["id"], value=4)
    assert review(e, ev["id"], value=4) == a
    assert e.resolution(ev["id"], [a["id"]])["score"] is None
    with pytest.raises(HTTPException):
        review(e, ev["id"], value=3)
    b = review(e, ev["id"], "listener-b", 2)
    projection = e.adjudication_task(ev["id"], [a["id"], b["id"]])
    assert len(projection["adjudication_reviews"]) == 2
    assert "listener-a" not in json.dumps(projection) and "deployment" not in projection
    assert e.resolution(ev["id"], [a["id"], b["id"]])["status"] == "disputed"
    with pytest.raises(HTTPException):
        review(e, ev["id"], "listener-a", 3, parents=[a["id"], b["id"]], adjudication="invalid")
    d = review(
        e,
        ev["id"],
        "listener-c",
        3,
        parents=[a["id"], b["id"]],
        adjudication="Criterion evidence reconsidered",
    )
    result = e.resolution(ev["id"], [d["id"]])
    assert result["status"] == "reviewed" and result["score"] == 75
    assert len(e.list("reviews")["reviews"]) == 3


def test_quotes_claims_and_penalty_evidence_are_enforced(tmp_path):
    c, cid = campaign(tmp_path)
    e = Evaluations(c)
    s = selected(c, cid)
    ev = evaluation(e, s.model_copy(update={"reference_id": annotate(e, s)["id"]}))
    task = e.task(ev["id"])
    quote = task["text"]
    key = next(iter(task["rubric"]["criteria"]))
    with pytest.raises(HTTPException):
        review(
            e,
            ev["id"],
            value=4,
            penalties=[
                dict(
                    severity="major",
                    quote="not in response",
                    rationale="missing",
                    reference_assertion=key,
                )
            ],
        )
    r = review(
        e,
        ev["id"],
        value=4,
        penalties=[
            dict(
                severity="major",
                quote=quote,
                rationale="Fixture unsupported claim",
                reference_assertion=key,
            )
        ],
        claims=[dict(quote=quote, kind="source_hypothesis", support="undetermined")],
    )
    assert r["body"]["result"]["score"] == 90 and r["body"]["machine_claim_actor"] == "machine"
    with pytest.raises(ValidationError):
        Review(
            evaluation_id=ev["id"],
            task_sha256=task["sha256"],
            reviewer="x",
            blind_attestation=False,
            grades={},
            idempotency_key="no",
        )


def test_frozen_evaluation_refuses_source_and_reference_tampering(tmp_path):
    c, cid = campaign(tmp_path)
    e = Evaluations(c)
    s = selected(c, cid)
    ref = annotate(e, s)
    ev = evaluation(e, s.model_copy(update={"reference_id": ref["id"]}))
    p = e.store.path("references", ref["id"])
    data = json.loads(p.read_bytes())
    data["body"]["author"] = "changed"
    p.write_text(json.dumps(data))
    with pytest.raises(HTTPException):
        e.task(ev["id"])
    assert e.list("evaluations")["unavailable"] == 1


def test_store_atomic_idempotent_bounded_workspace_and_symlink(tmp_path):
    s = EvaluationStore(tmp_path, {"id": "one", "generation": "a"})
    assert s.list("evaluations") == ([], 0) and not (tmp_path / "benchmark").exists()
    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(lambda _: s.save("evaluations", {"immutable": True}, "key"), range(2)))
    assert rows[0] == rows[1]
    with pytest.raises(HTTPException):
        s.save("evaluations", {"immutable": False}, "key")
    assert (
        EvaluationStore(tmp_path, {"id": "one", "generation": "b"}).read(
            "evaluations", rows[0]["id"]
        )
        == rows[0]
    )
    with pytest.raises(HTTPException):
        EvaluationStore(tmp_path, {"id": "other", "generation": "b"}).read(
            "evaluations", rows[0]["id"]
        )
    (tmp_path / "benchmark/evaluation/reviews").symlink_to(
        tmp_path / "benchmark/evaluation/evaluations"
    )
    with pytest.raises(HTTPException):
        s.list("reviews")


def test_paired_estimator_resamples_items_macro_strata_and_joint_composite():
    rows = [
        dict(item_id=f"{ex}-{i}", exercise=ex, stratum=s, score=v)
        for ex in ("soundscape_to_text", "sound_matter", "acousmatic_contract", "fart")
        for i, (s, v) in enumerate([("a", 20), ("a", 40), ("b", 80)])
    ]
    b = [{**r, "score": r["score"] - 10} for r in rows]
    result = paired(rows, b, seed=7)
    assert result == paired(rows, b, seed=7)
    assert result["exercises"]["sound_matter"]["a"] == 55
    assert result["exercises"]["sound_matter"]["difference"] == 10
    assert result["exercises"]["sound_matter"]["interval_95"] == [10, 10]
    # Joint geometric uncertainty differs from the marginal component intervals.
    assert result["composite_difference_interval_95"] == pytest.approx([10, 10.047654184809552])
    assert result["resamples"] == 10000
    absent = [{**r, "score": None if r["stratum"] == "b" else r["score"]} for r in b]
    gap = paired(rows, absent, draws=100)
    assert gap["exercises"]["fart"]["a"] is None
    assert gap["exercises"]["fart"]["missing_strata"] == ["b"]
    assert (
        composite(
            {k: 0 for k in ("soundscape_to_text", "sound_matter", "acousmatic_contract", "fart")}
        )["geometric"]
        == 0
    )
    assert composite({})["geometric"] is None
    assert aci(50, 100, 75) == 50 and aci(0, 100, 100) == 0 and aci(None, 50, 50) is None


def test_fart_abstention_refusal_missing_gold_denominators():
    r = confusion(
        [
            dict(gold="target", prediction="target", refusal=False),
            dict(gold="target", prediction="undetermined", refusal=False),
            dict(gold="foil", prediction="target", refusal=True),
            dict(gold=None, prediction="foil", refusal=False),
        ]
    )
    assert r["assessable"] == 3 and r["missing_gold"] == 1
    assert r["coverage"] == 1 / 3 and r["refusal_rate"] == 1 / 3
    assert r["macro_f1"] == pytest.approx(1 / 3) and r["false_positive_rate"] == 0


def test_comparison_freezes_coverage_excludes_repetitions_and_no_fixture_rank(tmp_path):
    config = {"additional_repetitions": 1, "robustness_item_ids": ["item-1"]}
    c, cid = campaign(tmp_path, config)
    other = freeze(c, config, "two")
    c.start(other)
    settle(c)
    e = Evaluations(c)
    request = Comparison(
        campaign_a=cid, campaign_b=other, condition="native", idempotency_key="comparison"
    )
    result = e.compare(request)
    assert result == e.compare(request)
    assert e.comparison(result["id"]) == result
    body = result["body"]
    assert body["rank"] is None and not body["quality_eligible"]
    assert body["result"]["composite"]["a"]["geometric"] is None
    assert body["fart_classification"]["missing_gold"] == 2
    assert any(
        t["reason"] == "robustness_repetition" for t in body["coverage"][0]["excluded_trials"]
    )
    state, _ = c.store.read(cid)
    t = next(t for t in state["trials"].values() if t["spec"]["repetition"] == 1)
    ev = evaluation(e, Selection(campaign_id=cid, trial_id=t["id"]))
    with pytest.raises(HTTPException):
        e.compare(request.model_copy(update={"choices": [Choice(evaluation_id=ev["id"])]}))


def test_comparison_rejects_incompatible_references(tmp_path):
    c, cid = campaign(tmp_path)
    other = freeze(c, {}, "two")
    c.start(other)
    settle(c)
    e = Evaluations(c)
    choices = []
    for campaign_id in (cid, other):
        s = selected(c, campaign_id)
        ref = annotate(e, s, key=campaign_id)
        # The author differs, so the frozen reference hashes differ.
        if campaign_id == other:
            ref = annotate(e, s, "different", "different")
        ev = evaluation(e, s.model_copy(update={"reference_id": ref["id"]}), campaign_id)
        choices.append(dict(evaluation_id=ev["id"], review_ids=[]))
    with pytest.raises(HTTPException):
        e.compare(
            Comparison(
                campaign_a=cid,
                campaign_b=other,
                condition="native",
                choices=choices,
                idempotency_key="bad",
            )
        )


def test_all_four_reviewed_exercises_and_acousmatic_set_estimates(tmp_path):
    c, cid = campaign(tmp_path)
    other = freeze(c, {}, "two")
    c.start(other)
    settle(c)
    e = Evaluations(c)
    refs, choices = {}, []
    for campaign_id in (cid, other):
        state, _ = c.store.read(campaign_id)
        for t in state["trials"].values():
            if not t["spec"]["primary"]:
                continue
            s = Selection(campaign_id=campaign_id, trial_id=t["id"])
            clip = t["spec"]["clip_id"]
            if clip not in refs:
                refs[clip] = annotate(e, s, key=clip)["id"]
            ev = evaluation(e, s.model_copy(update={"reference_id": refs[clip]}), t["id"])
            a = review(e, ev["id"], "first", 4)
            b = review(e, ev["id"], "second", 4)
            choices.append(Choice(evaluation_id=ev["id"], review_ids=[a["id"], b["id"]]))
    result = e.compare(
        Comparison(
            campaign_a=cid,
            campaign_b=other,
            condition="native",
            choices=choices,
            idempotency_key="full",
        )
    )["body"]
    assert result["result"]["composite"]["a"]["geometric"] == pytest.approx(100)
    assert result["result"]["exercises"]["acousmatic_contract"]["paired_items"] == 1
    for component in result["result"]["acousmatic_components"].values():
        assert component["a"] == component["b"] == 100
        assert component["paired_items"] == 1 and component["interval_95"] == [0, 0]
    assert result["rank"] is None and not result["quality_eligible"]
    assert result["eligibility_reasons"] == [
        "synthetic_fixture",
        "semantic_gold_unavailable",
        "evaluator_calibration_not_established",
    ]


def test_api_reads_pure_mutations_guarded_and_strict(tmp_path):
    c = engine(tmp_path)
    app = FastAPI()
    app.include_router(build_router({}, service=BenchmarkService(tmp_path, None), campaigns=c))
    client = TestClient(app, client=("127.0.0.1", 5))
    base = "/api/owner/benchmark"
    for path in ("/rubrics", "/reference-annotations", "/evaluations", "/reviews", "/comparisons"):
        assert client.get(base + path).status_code == 200
    assert not (tmp_path / "benchmark").exists()
    assert client.post(base + "/reviews", json={}).status_code == 403
    headers = {"Origin": "http://testserver"}
    assert (
        client.post(
            base + "/reviews", json={"judge_url": "https://invalid"}, headers=headers
        ).status_code
        == 422
    )
    assert client.post(base + "/reviews", content=b" " * 262145, headers=headers).status_code == 413
