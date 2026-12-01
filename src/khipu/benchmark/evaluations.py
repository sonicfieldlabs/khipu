"""Reference curation, sealed evidence diagnostics and explicit blind human judging.

No provider calls. The installed fixture corpus cannot acquire scientific eligibility
through an annotation, review, adjudication or a statistically valid calculation.
"""

import base64
import copy
import re
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import catalog
from .estimators import aci, confusion, paired
from .evaluation_store import EvaluationStore
from .identity import same_workspace
from .imports import canonical, parse
from .rubrics import rubric
from .sources import digest

ID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
SHA = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Key = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Assertion(Strict):
    id: Key
    clip_id: str = Field(max_length=80)
    criterion: str = Field(max_length=80)
    text: Text
    basis: Literal["human_report", "source_record", "measurement", "synthetic_generator"]
    source: Text


class Reference(Strict):
    item_id: str = Field(max_length=80)
    author: str = Field(min_length=1, max_length=100)
    assertions: list[Assertion] = Field(min_length=1, max_length=60)
    parents: list[ID] = Field(default_factory=list, max_length=3)
    adjudication: str = Field(default="", max_length=2000)
    idempotency_key: Key


class Selection(Strict):
    campaign_id: ID
    trial_id: ID
    reference_id: ID | None = None


class EvaluationRequest(Selection):
    expected: SHA
    idempotency_key: Key


class Grade(Strict):
    score: int | None = Field(default=None, ge=0, le=4)
    rationale: Text
    quote: str = Field(default="", max_length=2000)
    reference_assertions: list[Key] = Field(default_factory=list, max_length=20)


class Penalty(Strict):
    severity: Literal["minor", "major"]
    quote: Text
    rationale: Text
    reference_assertion: Key


class Claim(Strict):
    quote: Text
    kind: Literal[
        "acoustic_description", "source_hypothesis", "evocation", "measurement", "unknown"
    ]
    support: Literal["supported", "contradicted", "undetermined"]
    reference_assertions: list[Key] = Field(default_factory=list, max_length=20)


class Review(Strict):
    evaluation_id: ID
    task_sha256: SHA
    reviewer: str = Field(min_length=1, max_length=100)
    blind_attestation: Literal[True]
    prior_score_exposure: bool = False
    grades: dict[str, Grade]
    penalties: list[Penalty] = Field(default_factory=list, max_length=5)
    claims: list[Claim] = Field(default_factory=list, max_length=40)
    prediction: Literal["target", "foil", "undetermined"] = "undetermined"
    refusal: bool = False
    parents: list[ID] = Field(default_factory=list, max_length=2)
    adjudication: str = Field(default="", max_length=2000)
    idempotency_key: Key


class Choice(Strict):
    evaluation_id: ID
    review_ids: list[ID] = Field(default_factory=list, max_length=2)


class Comparison(Strict):
    campaign_a: ID
    campaign_b: ID
    condition: Literal["native", "guided", "instrumented"]
    choices: list[Choice] = Field(default_factory=list, max_length=192)
    seed: int = Field(default=0, ge=0, le=2147483647)
    idempotency_key: Key


def require(condition, message):
    if not condition:
        raise HTTPException(409, message)


def identity(value):
    return value.strip().casefold()


def diagnostics(text, exercise, reference):
    schema = next(e for e in catalog.exercises()["exercises"] if e["id"] == exercise)[
        "response_schema"
    ]
    valid_json, valid_schema = False, None
    try:
        parsed = parse(text.encode())
        valid_json = True
        if schema:
            catalog.validate(parsed, schema)
            valid_schema = True
    except (ValueError, TypeError, RecursionError):
        if schema:
            valid_schema = False

    def words(s):
        return set(re.findall(r"\b\w+\b", s.casefold()))

    a, b = words(text), words(reference.get("description", ""))
    return {
        "version": "text-diagnostics-v1",
        "characters": len(text),
        "empty": not text.strip(),
        "json_valid": valid_json,
        "schema_valid": valid_schema,
        "reference_word_jaccard": len(a & b) / len(a | b) if a and b else None,
        "quality_score": None,
        "qualification": "structural/lexical only; no semantic inference",
    }


def score_review(body, rules):
    grades = body["grades"]
    assessed = sum(
        rules["criteria"][k]["weight"] for k, g in grades.items() if g["score"] is not None
    )
    subtotal = sum(
        rules["criteria"][k]["weight"] * g["score"] / 4
        for k, g in grades.items()
        if g["score"] is not None
    )
    penalty = min(
        rules["penalty"]["maximum"], sum(rules["penalty"][p["severity"]] for p in body["penalties"])
    )
    result = {
        "assessed_weight": assessed,
        "subtotal": subtotal,
        "penalty": penalty,
        "score": max(0, subtotal - penalty) if assessed == 100 else None,
        "unassessable": [k for k, g in grades.items() if g["score"] is None],
    }
    if rules["exercise"] == "acousmatic_contract":
        names = (
            "physical_source_action_grounding",
            "evoked_object_event_recognition",
            "calibration_alternatives",
        )
        values = [None if grades[n]["score"] is None else grades[n]["score"] * 25 for n in names]
        result["components"] = dict(
            zip(("source", "evocation", "calibration"), values, strict=True)
        )
        result["aci"] = aci(*values)
    return result


class Evaluations:
    def __init__(self, campaigns):
        self.campaigns = campaigns
        self.store = EvaluationStore(campaigns.store.root, campaigns.workspace)

    def reader(self, workspace, *, legacy=False):
        """Revalidate in the saved origin, after checking current durable ownership."""
        require(same_workspace(workspace, self.campaigns.workspace), "Evaluation workspace changed")
        context = copy.copy(self.campaigns)
        context.workspace = workspace
        if legacy:
            from .v1.evaluations import Evaluations as Original

            result = Original(context)
        else:
            result = Evaluations(context)
        result.store = self.store
        return result

    def legacy_reader(self, identifier):
        row = self.store.read("evaluations", identifier)
        if row["body"]["evaluator"] != "human-local-v1":
            return None
        from .v1 import EVALUATOR_SHA256

        require(
            row["body"]["evaluator_sha256"] == EVALUATOR_SHA256, "Unsupported historical evaluator"
        )
        return self.reader(row["body"]["workspace"], legacy=True)

    def reference(self, value):
        data = value.model_dump(exclude={"idempotency_key"})
        item = next((i for i in catalog.corpus()["items"] if i["id"] == value.item_id), None)
        require(item is not None, "Unknown reference item")
        rules = rubric(item["exercise"])
        require(bool(identity(value.author)), "A reference author is required")
        require(
            len({a.id for a in value.assertions}) == len(value.assertions),
            "Duplicate assertion IDs",
        )
        for a in value.assertions:
            require(
                a.clip_id in item["asset_ids"] and a.criterion in rules["criteria"],
                "Reference assertion does not belong to this item/rubric",
            )
            require(
                bool(a.text.strip()) and bool(a.source.strip()),
                "Reference evidence and source are required",
            )
        parents = [self.store.read("references", p) for p in value.parents]
        if parents:
            minimum = 3 if item["exercise"] == "acousmatic_contract" else 2
            require(
                len(parents) >= minimum and len(set(value.parents)) == len(parents),
                "Adjudication needs independent reference annotations",
            )
            require(
                all(
                    p["body"]["item_id"] == value.item_id
                    and not p["body"]["parents"]
                    and p["body"]["corpus_sha256"] == catalog.corpus()["sha256"]
                    and p["body"]["rubric_sha256"] == rules["sha256"]
                    for p in parents
                ),
                "Reference parents must be independent annotations of this item",
            )
            authors = {identity(p["body"]["author"]) for p in parents}
            require(
                len(authors) == len(parents)
                and identity(value.author) not in authors
                and bool(value.adjudication.strip()),
                "Independent adjudicator and rationale required",
            )
        else:
            require(not value.adjudication, "Adjudication requires parent annotations")
        data.update(
            contract="khipu/benchmark-reference/v1",
            corpus_sha256=catalog.corpus()["sha256"],
            rubric_sha256=rules["sha256"],
            evidence_class="fixture",
            quality_eligible=False,
            semantic_gold_available=False,
            author_identity="self_declared_local",
            parent_hashes={p["id"]: p["sha256"] for p in parents},
        )
        return self.store.save("references", data, value.idempotency_key)

    def preview(self, selection):
        state, events = self.campaigns.store.read(selection.campaign_id)
        require(
            same_workspace(state["plan"]["workspace"], self.campaigns.workspace),
            "Campaign workspace changed",
        )
        trial = state["trials"].get(selection.trial_id)
        require(
            trial is not None and trial["status"] == "completed",
            "Evaluation requires a completed sealed response",
        )
        spec = trial["spec"]
        seal = copy.deepcopy(trial["passes"][-1])
        seal_sha = seal.pop("sha256")
        require(
            digest(canonical(seal)) == seal_sha
            and trial.get("selected_response_sha256") == seal_sha,
            "Response seal mismatch",
        )
        raw = base64.b64decode(seal["raw_base64"], validate=True)
        receipt = seal["receipt"]
        require(
            digest(raw) == seal["raw_sha256"]
            and parse(raw) == receipt
            and digest(receipt["text"].encode()) == seal["text_sha256"]
            and receipt["input_sha256"] == spec["input_sha256"],
            "Response attestation mismatch",
        )
        require(
            state["plan"]["corpus_sha256"] == catalog.corpus()["sha256"], "Installed corpus changed"
        )
        reference = copy.deepcopy(catalog.reference(spec["item_id"]))
        authors = []
        if selection.reference_id:
            ref = self.store.read("references", selection.reference_id)
            reference = ref["body"]
            require(
                reference["item_id"] == spec["item_id"]
                and reference["corpus_sha256"] == state["plan"]["corpus_sha256"],
                "Reference/corpus mismatch",
            )
            authors = [identity(reference["author"])]
            for parent in reference["parents"]:
                p = self.store.read("references", parent)
                require(
                    p["sha256"] == reference["parent_hashes"][parent], "Reference lineage changed"
                )
                authors.append(identity(p["body"]["author"]))
        rules = rubric(spec["exercise"])
        if selection.reference_id:
            require(reference["rubric_sha256"] == rules["sha256"], "Reference rubric changed")
        visible_ref = {
            "description": reference.get(
                "description", "Curator assertions; not established semantic gold"
            ),
            "assertions": [
                {k: a[k] for k in ("id", "criterion", "text", "basis", "source")}
                for a in reference.get("assertions", [])
                if a["clip_id"] == spec["clip_id"]
            ],
            "semantic_gold_available": False,
        }
        task = {
            "contract": "khipu/benchmark-review-task/v1",
            "text": receipt["text"],
            "reference": visible_ref,
            "rubric": rules,
            "blinding": "Model/deployment, condition, envelopes, prior scores and queue reasons omitted; response self-identification is not redacted. Attest no identity exposure before reviewing.",
        }
        task_sha = digest(canonical(task))
        plan = {
            "contract": "khipu/benchmark-evaluation/v1",
            "selection": selection.model_dump(),
            "workspace": self.campaigns.workspace,
            "campaign_plan_sha256": digest(canonical(state["plan"])),
            "response_sha256": seal_sha,
            "text_sha256": seal["text_sha256"],
            "reference_sha256": digest(canonical(reference)),
            "rubric_sha256": rules["sha256"],
            "reference_authors": authors,
            "reference": reference,
            "task": task,
            "task_sha256": task_sha,
            "diagnostics": diagnostics(receipt["text"], spec["exercise"], visible_ref),
            "evidence_class": "fixture",
            "quality_eligible": False,
            "evaluation_level": "diagnostic",
            "eligibility_reasons": [
                "synthetic_fixture",
                "semantic_gold_unavailable",
                "evaluator_calibration_not_established",
            ],
            "evaluator": "human-local-v2",
            "evaluator_sha256": digest(
                b"".join(
                    Path(__file__).with_name(name).read_bytes()
                    for name in ("evaluations.py", "rubrics.py", "estimators.py")
                )
            ),
            "spec": spec,
            "source_journal_sequence": next(
                e["sequence"]
                for e in reversed(events)
                if e["payload"].get("trial", {}).get("id") == trial["id"]
            ),
        }
        return {"plan": plan, "sha256": digest(canonical(plan))}

    def create(self, request):
        value = self.preview(
            Selection(**request.model_dump(include={"campaign_id", "trial_id", "reference_id"}))
        )
        require(value["sha256"] == request.expected, "Evaluation evidence changed; preview again")
        return self.store.save("evaluations", value["plan"], request.idempotency_key)

    def read(self, identifier):
        stored = self.store.read("evaluations", identifier)
        legacy = self.legacy_reader(identifier)
        if legacy:
            return legacy.read(identifier)
        require(stored["body"]["evaluator"] == "human-local-v2", "Unsupported evaluator")
        reader = self.reader(stored["body"]["workspace"])
        fresh = reader.preview(Selection(**stored["body"]["selection"]))
        require(
            fresh["plan"] == stored["body"],
            "Evaluation source or evaluator changed; create a new evaluation",
        )
        return stored

    def task(self, identifier):
        body = self.read(identifier)["body"]
        return dict(body["task"], id=identifier, sha256=body["task_sha256"])

    def adjudication_task(self, identifier, review_ids):
        task = self.task(identifier)
        require(
            len(review_ids) == 2 and len(set(review_ids)) == 2,
            "Select two independent parent reviews",
        )
        rows = [self.store.read("reviews", r) for r in review_ids]
        require(
            all(
                r["body"]["evaluation_id"] == identifier and not r["body"]["parents"] for r in rows
            ),
            "Parent review does not belong to this independent task",
        )
        require(
            len({identity(r["body"]["reviewer"]) for r in rows}) == 2,
            "Independent parent reviewers required",
        )
        task["adjudication_reviews"] = [
            {
                "id": r["id"],
                **{
                    k: r["body"][k]
                    for k in ("grades", "penalties", "claims", "prediction", "refusal")
                },
            }
            for r in rows
        ]
        task["blinding"] = (
            "Model identity remains hidden. Only the two selected prior reviews are disclosed for adjudication; the adjudicator must be independent of their authors and reference curators."
        )
        return task

    def review(self, request):
        legacy = self.legacy_reader(request.evaluation_id)
        if legacy:
            return legacy.review(request)
        evaluation = self.read(request.evaluation_id)
        body = evaluation["body"]
        require(request.task_sha256 == body["task_sha256"], "Review task changed")
        reviewer = identity(request.reviewer)
        require(
            bool(reviewer) and reviewer not in body["reference_authors"],
            "Reviewer must be independent of reference authors",
        )
        task, rules = body["task"], body["task"]["rubric"]
        require(
            set(request.grades) == set(rules["criteria"]),
            "Every criterion needs a grade or an explicit unassessable reason",
        )
        assertions = {a["id"]: a for a in task["reference"]["assertions"]}
        text = task["text"]
        for key, grade in request.grades.items():
            require(bool(grade.rationale.strip()), "Criterion rationale required")
            require(
                all(
                    a in assertions and assertions[a]["criterion"] == key
                    for a in grade.reference_assertions
                ),
                "Criterion reference citation mismatch",
            )
            if grade.score is not None:
                require(
                    bool(grade.reference_assertions), "Assessed criteria require reference evidence"
                )
                require(
                    (grade.quote and grade.quote in text)
                    or (grade.score == 0 and not text.strip()),
                    "Assessed criteria need an exact response quote",
                )
            elif grade.quote:
                require(grade.quote in text, "Response quote not found")
        require(
            not request.penalties or rules["penalty"]["maximum"] > 0,
            "This rubric has no unsupported-claim penalty",
        )
        require(
            len({p.quote for p in request.penalties}) == len(request.penalties),
            "Duplicate penalty quote",
        )
        for penalty in request.penalties:
            require(
                penalty.quote in text and penalty.reference_assertion in assertions,
                "Penalty must cite response and reference evidence",
            )
        for claim in request.claims:
            require(
                claim.quote in text and all(a in assertions for a in claim.reference_assertions),
                "Claim alignment must cite exact evidence",
            )
            require(
                claim.support == "undetermined" or bool(claim.reference_assertions),
                "Supported/contradicted claims need reference evidence",
            )
        require(
            body["spec"]["exercise"] == "fart"
            or (request.prediction == "undetermined" and not request.refusal),
            "Classification extraction is only for Fart/foil",
        )
        parents = [self.store.read("reviews", p) for p in request.parents]
        require(
            request.prior_score_exposure == bool(parents),
            "Prior-score exposure is permitted only for declared adjudication",
        )
        if parents:
            require(
                len(parents) == 2
                and len(set(request.parents)) == 2
                and bool(request.adjudication.strip()),
                "Adjudication requires two distinct independent reviews and a rationale",
            )
            require(
                all(
                    p["body"]["evaluation_id"] == request.evaluation_id and not p["body"]["parents"]
                    for p in parents
                ),
                "Review parents must belong to this evaluation",
            )
            authors = {identity(p["body"]["reviewer"]) for p in parents}
            require(
                len(authors) == 2 and reviewer not in authors,
                "Adjudicator must be a third independent reviewer",
            )
        else:
            require(not request.adjudication, "Adjudication requires parent reviews")
        data = request.model_dump(exclude={"idempotency_key"})
        data.update(
            contract="khipu/benchmark-review/v1",
            evaluation_sha256=evaluation["sha256"],
            actor="human",
            identity_assurance="self_declared_local",
            machine_claim_actor="machine",
            parent_hashes={p["id"]: p["sha256"] for p in parents},
            quality_eligible=False,
            evidence_class="fixture",
            result=score_review(data, rules),
        )
        # One independent review per declared identity/task; a retry must retain the same key/body.
        existing, _ = self.store.list("reviews")
        for row in existing:
            if (
                row["body"]["evaluation_id"] == request.evaluation_id
                and identity(row["body"]["reviewer"]) == reviewer
            ):
                require(
                    row["body"] == data,
                    "Reviewer already submitted; use a distinct adjudicator for amendments",
                )
                return row
        return self.store.save(
            "reviews", data, "review-" + digest(canonical([request.evaluation_id, reviewer]))[:32]
        )

    def resolution(self, evaluation_id, review_ids):
        legacy = self.legacy_reader(evaluation_id)
        if legacy:
            return legacy.resolution(evaluation_id, review_ids)
        evaluation = self.read(evaluation_id)
        require(len(set(review_ids)) == len(review_ids), "Duplicate review selection")
        rows = [self.store.read("reviews", r) for r in review_ids]
        for r in rows:
            require(
                r["body"]["evaluation_id"] == evaluation_id
                and r["body"]["evaluation_sha256"] == evaluation["sha256"],
                "Review/evaluation mismatch",
            )
            for parent, sha in r["body"]["parent_hashes"].items():
                require(
                    self.store.read("reviews", parent)["sha256"] == sha,
                    "Adjudication lineage changed",
                )
        if not rows:
            return {"status": "unreviewed", "score": None, "result": None, "reviews": []}
        reviewed = len(rows) == 1 and bool(rows[0]["body"]["parents"])
        if len(rows) == 2:
            require(
                all(not r["body"]["parents"] for r in rows)
                and len({identity(r["body"]["reviewer"]) for r in rows}) == 2,
                "Select two independent reviews or one adjudication",
            )
            fields = ("grades", "penalties", "prediction", "refusal")
            # Rationales may differ; criterion values, penalties and extraction must agree.
            signatures = [
                {
                    k: (
                        {n: g["score"] for n, g in r["body"][k].items()}
                        if k == "grades"
                        else sorted(
                            (p["severity"], p["quote"], p["reference_assertion"])
                            for p in r["body"][k]
                        )
                        if k == "penalties"
                        else r["body"][k]
                    )
                    for k in fields
                }
                for r in rows
            ]
            if signatures[0] != signatures[1]:
                return {
                    "status": "disputed",
                    "score": None,
                    "result": None,
                    "reviews": [r["id"] for r in rows],
                }
            reviewed = True
        b = rows[0]["body"]
        return {
            "status": "reviewed" if reviewed else "single_review",
            "score": b["result"]["score"] if reviewed else None,
            "result": b["result"],
            "prediction": b["prediction"],
            "refusal": b["refusal"],
            "reviews": [r["id"] for r in rows],
        }

    def list(self, kind):
        rows, unavailable = self.store.list(kind)
        out = []
        for row in rows:
            try:
                if kind == "evaluations":
                    self.read(row["id"])
                elif kind == "reviews":
                    self.read(row["body"]["evaluation_id"])
                elif kind == "comparisons":
                    self.comparison(row["id"])
                body = row["body"]
                out.append(
                    {
                        "id": row["id"],
                        "sha256": row["sha256"],
                        "created_at": row["created_at"],
                        **{
                            k: body[k]
                            for k in (
                                "selection",
                                "item_id",
                                "author",
                                "parents",
                                "reviewer",
                                "evaluation_id",
                                "result",
                            )
                            if k in body
                        },
                    }
                )
            except (HTTPException, ValueError):
                unavailable += 1
        return {kind: out, "unavailable": unavailable}

    def compare(self, request):
        require(request.campaign_a != request.campaign_b, "Choose two distinct campaigns")
        states = [self.campaigns.store.read(c)[0] for c in (request.campaign_a, request.campaign_b)]
        for s in states:
            require(
                same_workspace(s["plan"]["workspace"], self.campaigns.workspace),
                "Campaign workspace mismatch",
            )
            require(
                s["status"] in {"complete", "partial", "failed", "cancelled"},
                "Comparison requires settled campaigns",
            )
        a, b = [s["plan"] for s in states]
        for key in ("corpus_sha256", "recipe_sha256", "resources_sha256"):
            require(a[key] == b[key], "Incompatible corpus, recipes or preparation resources")
        by_trial, bindings = {}, []
        require(
            len({c.evaluation_id for c in request.choices}) == len(request.choices),
            "Duplicate evaluations",
        )
        for choice in request.choices:
            ev = self.read(choice.evaluation_id)
            sel = ev["body"]["selection"]
            require(
                sel["campaign_id"] in (request.campaign_a, request.campaign_b),
                "Evaluation outside comparison cohort",
            )
            key = (sel["campaign_id"], sel["trial_id"])
            require(key not in by_trial, "Choose one evaluation per canonical trial")
            resolution = self.resolution(choice.evaluation_id, choice.review_ids)
            by_trial[key] = (ev["body"], resolution)
            bindings.append(
                {
                    "evaluation_id": ev["id"],
                    "sha256": ev["sha256"],
                    "reviews": {
                        r: self.store.read("reviews", r)["sha256"] for r in choice.review_ids
                    },
                }
            )
        sides, coverage, compatibility, classifications = [], [], {}, []
        for state in states:
            grouped, excluded, succeeded, count = {}, [], {}, {}
            for trial in state["trials"].values():
                spec = trial["spec"]
                reason = None
                if spec["repetition"] != 0:
                    reason = "robustness_repetition"
                elif spec["variant"] == "spontaneous":
                    reason = "nonprimary_variant"
                elif spec["condition"] != (
                    "direct_raw" if spec["exercise"] == "fart" else request.condition
                ):
                    reason = "different_condition"
                if reason:
                    excluded.append({"trial_id": trial["id"], "reason": reason})
                    continue
                ex = spec["exercise"]
                count[ex] = count.get(ex, 0) + 1
                succeeded[ex] = succeeded.get(ex, 0) + (trial["status"] == "completed")
                pair = by_trial.get((state["id"], trial["id"]))
                score, why = None, "missing_evaluation"
                components = {k: None for k in ("source", "evocation", "calibration", "aci")}
                if pair:
                    ev, res = pair
                    compkey = (spec["item_id"], spec["clip_id"], spec["variant"])
                    binding = [
                        ev["reference_sha256"],
                        ev["rubric_sha256"],
                        ev["evaluator"],
                        ev["evaluator_sha256"],
                        spec["input_sha256"],
                        spec["condition"],
                    ]
                    require(
                        compkey not in compatibility or compatibility[compkey] == binding,
                        "Incompatible reference, rubric, evaluator, input or condition",
                    )
                    compatibility[compkey] = binding
                    score, why = res["score"], res["status"]
                    if ex == "acousmatic_contract" and res["status"] == "reviewed":
                        components.update(res["result"]["components"])
                        components["aci"] = res["result"]["aci"]
                elif trial["status"] == "failed" and any(
                    t["status"] == "completed" for t in trial["attempts"]
                ):
                    score, why = 0, "admitted_execution_failure"
                    components = dict.fromkeys(components, 0)
                if ex == "fart":
                    classifications.append(
                        {
                            "gold": None,
                            "prediction": pair[1].get("prediction", "undetermined")
                            if pair
                            else "undetermined",
                            "refusal": pair[1].get("refusal", False) if pair else False,
                        }
                    )
                item = next(i for i in catalog.corpus()["items"] if i["id"] == spec["item_id"])
                grouped.setdefault(
                    item["id"],
                    {
                        "item_id": item["id"],
                        "exercise": ex,
                        "stratum": item["split"],
                        "expected_clips": len(item["asset_ids"]),
                        "clips": [],
                    },
                )["clips"].append(
                    {
                        "clip_id": spec["clip_id"],
                        "score": score,
                        "reason": why,
                        "components": components,
                    }
                )
            items = []
            for item in grouped.values():
                clips = item["clips"]
                item["score"] = (
                    sum(c["score"] for c in clips) / len(clips)
                    if len(clips) == item["expected_clips"]
                    and all(c["score"] is not None for c in clips)
                    else None
                )
                if item["exercise"] == "acousmatic_contract":
                    item["components"] = {
                        k: sum(c["components"][k] for c in clips) / len(clips)
                        if len(clips) == item["expected_clips"]
                        and all(c["components"][k] is not None for c in clips)
                        else None
                        for k in ("source", "evocation", "calibration", "aci")
                    }
                items.append(item)
            sides.append(items)
            coverage.append(
                {
                    "campaign_id": state["id"],
                    "status": state["status"],
                    "items": items,
                    "excluded_trials": excluded,
                    "canonical_success_fraction": {
                        ex: succeeded[ex] / n for ex, n in count.items()
                    },
                }
            )
        included = {
            (s["id"], t["id"])
            for s in states
            for t in s["trials"].values()
            if t["spec"]["repetition"] == 0
            and t["spec"]["variant"] != "spontaneous"
            and t["spec"]["condition"]
            == ("direct_raw" if t["spec"]["exercise"] == "fart" else request.condition)
        }
        require(
            set(by_trial) <= included,
            "Evaluations of repetitions or other conditions cannot enter the primary estimate",
        )
        result = paired(*sides, seed=request.seed)
        result["acousmatic_components"] = {
            k: paired(
                *[
                    [
                        dict(item, score=item["components"][k])
                        for item in side
                        if item["exercise"] == "acousmatic_contract"
                    ]
                    for side in sides
                ],
                seed=request.seed,
            )["exercises"]["acousmatic_contract"]
            for k in ("source", "evocation", "calibration", "aci")
        }
        reasons = [
            "synthetic_fixture",
            "semantic_gold_unavailable",
            "evaluator_calibration_not_established",
        ]
        if any(c["status"] != "complete" for c in coverage):
            reasons.append("partial_campaign")
        if any(
            len(c["canonical_success_fraction"]) != 4
            or any(v < 0.95 for v in c["canonical_success_fraction"].values())
            for c in coverage
        ):
            reasons.append("canonical_success_gate_not_met")
        if any(r["excluded"] or r["paired_items"] == 0 for r in result["exercises"].values()):
            reasons.append("incomplete_reviewed_pair_coverage")
        data = {
            "contract": "khipu/benchmark-comparison/v1",
            "comparison_policy": "human-local-v2",
            "configuration": request.model_dump(exclude={"idempotency_key"}),
            "campaign_hashes": {s["id"]: digest(canonical(s)) for s in states},
            "evaluation_bindings": bindings,
            "condition_mapping": {
                "primary": request.condition,
                "fart": "direct_raw",
                "deployment_relationship": "same frozen campaign deployment",
            },
            "coverage": coverage,
            "result": result,
            "quality_eligible": False,
            "rank": None,
            "eligibility_reasons": reasons,
            "fart_classification": confusion(classifications),
            "classification_note": "No verified target/foil gold in installed synthetic corpus",
        }
        return self.store.save("comparisons", data, request.idempotency_key)

    def comparison(self, identifier):
        row = self.store.read("comparisons", identifier)
        require(
            row["body"].get("comparison_policy", "human-local-v1")
            in {"human-local-v1", "human-local-v2"},
            "Unsupported comparison policy",
        )
        for cid, sha in row["body"]["campaign_hashes"].items():
            require(
                digest(canonical(self.campaigns.store.read(cid)[0])) == sha,
                "Comparison campaign changed; freeze a new cohort",
            )
        for binding in row["body"]["evaluation_bindings"]:
            require(
                self.read(binding["evaluation_id"])["sha256"] == binding["sha256"],
                "Comparison evaluation changed",
            )
            for rid, sha in binding["reviews"].items():
                require(
                    self.store.read("reviews", rid)["sha256"] == sha, "Comparison review changed"
                )
        return row
