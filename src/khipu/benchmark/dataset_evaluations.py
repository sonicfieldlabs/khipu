"""Versioned review preparation for workspace datasets and retrospective evidence.

Builtin evaluators remain byte-identical. Dataset review uses their installed
v2 grading/validation rules while recording an explicit new preparation identity.
"""

import base64
import copy
from pathlib import Path

from .evaluations import Evaluations, Selection, diagnostics, identity, require
from .imports import canonical, parse
from .rubrics import rubric
from .sources import digest

VERSION = "human-local-dataset-v1"


def implementation_sha():
    return digest(
        b"".join(
            Path(__file__).with_name(n).read_bytes()
            for n in (
                "dataset_evaluations.py",
                "evaluations.py",
                "rubrics.py",
                "estimators.py",
                "retrospective.py",
            )
        )
    )


class ReviewStore:
    """Adapt only the v2 writer's evidence-class constant; keep its grading rules."""

    def __init__(self, store, evidence_class):
        self.store, self.evidence_class = store, evidence_class

    def read(self, *args):
        return self.store.read(*args)

    def list(self, kind):
        rows, missing = self.store.list(kind)
        rows = copy.deepcopy(rows)
        for row in rows:
            if kind == "reviews":
                row["body"]["evidence_class"] = "fixture"
        return rows, missing

    def save(self, kind, body, key):
        if kind == "reviews":
            body = {**body, "evidence_class": self.evidence_class}
        return self.store.save(kind, body, key)


class DatasetEvaluations(Evaluations):
    def __init__(self, campaigns, retrospective=None):
        super().__init__(campaigns)
        self.datasets = campaigns.datasets
        self.retrospective = retrospective

    def reference_for_dataset(self, dataset_id, request):
        data = request.model_dump(exclude={"idempotency_key"})
        dataset = self.datasets.read(dataset_id)
        item = next((i for i in dataset["body"]["items"] if i["id"] == request.item_id), None)
        require(item is not None, "Reference item absent from dataset")
        rules = rubric(item["exercise"])
        require(bool(identity(request.author)), "Reference author required")
        require(
            len({a.id for a in request.assertions}) == len(request.assertions),
            "Duplicate assertion IDs",
        )
        for a in request.assertions:
            require(
                a.clip_id in item["asset_ids"]
                and a.criterion in rules["criteria"]
                and a.text.strip()
                and a.source.strip(),
                "Reference assertion must bind an input, criterion and source",
            )
        parents = [self.store.read("references", p) for p in request.parents]
        if parents:
            require(
                len(parents) >= (3 if item["exercise"] == "acousmatic_contract" else 2)
                and len(set(request.parents)) == len(parents)
                and request.adjudication.strip(),
                "Reference adjudication needs independent parents and a rationale",
            )
            require(
                all(
                    p["body"].get("dataset_id") == dataset_id
                    and p["body"]["item_id"] == request.item_id
                    and not p["body"]["parents"]
                    for p in parents
                ),
                "Reference parents must belong to this dataset item",
            )
            authors = {identity(p["body"]["author"]) for p in parents}
            require(
                len(authors) == len(parents) and identity(request.author) not in authors,
                "Independent reference authors required",
            )
        else:
            require(not request.adjudication, "Adjudication requires parents")
        data.update(
            contract="khipu/benchmark-dataset-reference/v1",
            dataset_id=dataset_id,
            corpus_sha256=digest(canonical(dataset["body"])),
            rubric_sha256=rules["sha256"],
            evidence_class="observational",
            quality_eligible=False,
            semantic_gold_available=False,
            author_identity="self_declared_local",
            parent_hashes={p["id"]: p["sha256"] for p in parents},
        )
        return self.store.save("references", data, request.idempotency_key)

    def prepare(self, dataset_id, spec, text, selection, source_binding, evidence_class):
        dataset = self.datasets.read(dataset_id)
        require(
            spec["input_sha256"]
            == self.datasets.input(dataset_id, spec["item_id"], spec["clip_id"])["sha256"],
            "Evaluation input changed",
        )
        rules = rubric(spec["exercise"])
        reference = {
            "description": "Workspace dataset; no semantic gold established",
            "assertions": [],
        }
        authors = []
        if selection.get("reference_id"):
            row = self.store.read("references", selection["reference_id"])
            reference = row["body"]
            require(
                reference.get("dataset_id") == dataset_id
                and reference["item_id"] == spec["item_id"]
                and reference["corpus_sha256"] == digest(canonical(dataset["body"]))
                and reference["rubric_sha256"] == rules["sha256"],
                "Reference dataset, item or rubric mismatch",
            )
            authors = [identity(reference["author"])]
            for parent, sha in reference["parent_hashes"].items():
                p = self.store.read("references", parent)
                require(p["sha256"] == sha, "Reference lineage changed")
                authors.append(identity(p["body"]["author"]))
        visible = {
            "description": reference.get(
                "description", "Curator assertions; semantic gold unavailable"
            ),
            "assertions": [
                {k: a[k] for k in ("id", "criterion", "text", "basis", "source")}
                for a in reference["assertions"]
                if a["clip_id"] == spec["clip_id"]
            ],
            "semantic_gold_available": False,
        }
        task = {
            "contract": "khipu/benchmark-review-task/v1",
            "text": text,
            "reference": visible,
            "rubric": rules,
            "blinding": "Model, deployment, campaign metadata and prior scores omitted. Response self-identification is not redacted. Retrospective context is not a controlled experiment.",
        }
        plan = {
            "contract": "khipu/benchmark-dataset-evaluation/v1",
            "workspace": self.campaigns.workspace,
            "dataset_id": dataset_id,
            "dataset_sha256": dataset["sha256"],
            "selection": selection,
            "source_binding": source_binding,
            "spec": spec,
            "task": task,
            "task_sha256": digest(canonical(task)),
            "reference": reference,
            "reference_authors": authors,
            "reference_sha256": digest(canonical(reference)),
            "rubric_sha256": rules["sha256"],
            "text_sha256": digest(text.encode()),
            "diagnostics": diagnostics(text, spec["exercise"], visible),
            "evaluator": VERSION,
            "evaluator_sha256": implementation_sha(),
            "evidence_class": evidence_class,
            "quality_eligible": False,
            "evaluation_level": "exploratory_human_review",
            "eligibility_reasons": [
                "semantic_gold_unavailable",
                "evaluator_calibration_not_established",
                "retrospective_uncontrolled"
                if evidence_class == "observational"
                else "synthetic_fixture",
            ],
        }
        return {"plan": plan, "sha256": digest(canonical(plan))}

    def preview(self, selection):
        state, _ = self.campaigns.store.read(selection.campaign_id)
        if state["plan"]["configuration"]["suite"] == "builtin":
            return super().preview(selection)
        self.campaigns.check_workspace(state)
        trial = state["trials"].get(selection.trial_id)
        require(
            trial and trial["status"] == "completed",
            "Evaluation requires a completed sealed response",
        )
        spec = trial["spec"]
        seal = copy.deepcopy(trial["passes"][-1])
        sha = seal.pop("sha256")
        raw = base64.b64decode(seal["raw_base64"], validate=True)
        require(
            digest(canonical(seal)) == sha == trial["selected_response_sha256"]
            and digest(raw) == seal["raw_sha256"]
            and parse(raw) == seal["receipt"]
            and digest(seal["receipt"]["text"].encode()) == seal["text_sha256"]
            and seal["receipt"]["input_sha256"] == spec["input_sha256"],
            "Response seal or input attestation mismatch",
        )
        dataset_id = state["plan"]["configuration"]["suite"].removeprefix("dataset-")
        require(
            state["plan"]["corpus_sha256"] == self.datasets.corpus(dataset_id)["sha256"],
            "Frozen dataset changed",
        )
        return self.prepare(
            dataset_id,
            spec,
            seal["receipt"]["text"],
            selection.model_dump(),
            {
                "kind": "campaign",
                "plan_sha256": digest(canonical(state["plan"])),
                "response_sha256": sha,
            },
            "fixture",
        )

    def observation_preview(self, observation):
        body = observation["body"]
        mapping = body["mapping"]
        dataset = self.datasets.read(mapping["dataset_id"])
        item = next(i for i in dataset["body"]["items"] if i["id"] == mapping["item_id"])
        spec = {
            "exercise": item["exercise"],
            "item_id": item["id"],
            "clip_id": mapping["clip_id"],
            "input_sha256": body["input_sha256"],
            "condition": "retrospective",
            "variant": "retained_response",
            "repetition": 0,
        }
        return self.prepare(
            mapping["dataset_id"],
            spec,
            body["response"]["text"],
            {"observation_id": observation["id"], "reference_id": mapping["reference_id"]},
            {"kind": "retrospective", "sha256": observation["sha256"]},
            "observational",
        )

    def read(self, identifier):
        row = self.store.read("evaluations", identifier)
        body = row["body"]
        if body.get("evaluator") != VERSION:
            return super().read(identifier)
        require(
            body["evaluator_sha256"] == implementation_sha(),
            "Dataset evaluator changed; historical compatibility required",
        )
        selection = body["selection"]
        if "observation_id" in selection:
            require(self.retrospective is not None, "Retrospective evidence service unavailable")
            fresh = self.observation_preview(self.retrospective.read(selection["observation_id"]))
        else:
            fresh = self.preview(Selection.model_validate(selection))
        fresh["plan"]["workspace"] = body["workspace"]
        require(fresh["plan"] == body, "Dataset evaluation sources changed")
        return row

    def review(self, request):
        row = self.read(request.evaluation_id)
        if row["body"].get("evaluator") != VERSION:
            return super().review(request)
        writer = copy.copy(self)
        writer.store = ReviewStore(self.store, row["body"]["evidence_class"])
        result = Evaluations.review(writer, request)
        return self.store.read("reviews", result["id"])

    def compare(self, request):
        for cid in (request.campaign_a, request.campaign_b):
            state, _ = self.campaigns.store.read(cid)
            require(
                state["plan"]["configuration"]["suite"] == "builtin",
                "Dataset study comparisons require the Phase 11 comparison adapter; individual reviewed results remain available",
            )
        return super().compare(request)
