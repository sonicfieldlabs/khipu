"""Reviewed dataset matrices and versioned exploratory model/process/system estimates."""

import threading
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from .campaigns import Configuration
from .estimators import confusion, paired
from .evaluations import Choice, Strict, require
from .identity import same_workspace
from .imports import canonical
from .sources import digest

VERSION = "khipu/dataset-study/v1"


class Arm(Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    name: str = Field(min_length=1, max_length=100)
    deployment: str = Field(default="khipu-conformance-v1", min_length=1, max_length=200)
    condition: Literal["native", "guided", "instrumented"] = "native"


class Matrix(Strict):
    name: str = Field(min_length=1, max_length=160)
    dataset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    comparison_type: Literal["model", "process", "system"]
    exercises: list[
        Literal["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]
    ] = Field(min_length=1, max_length=4)
    arms: list[Arm] = Field(min_length=2, max_length=4)
    seed: int = Field(default=0, ge=0, le=2147483647)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.exercises)) != len(self.exercises) or len({a.id for a in self.arms}) != len(
            self.arms
        ):
            raise ValueError("Duplicate matrix membership")
        if len({(a.deployment, a.condition) for a in self.arms}) != len(self.arms):
            raise ValueError("Study arms must differ in a declared experimental factor")
        if self.comparison_type == "model" and len({a.condition for a in self.arms}) != 1:
            raise ValueError("Model comparison holds the process condition fixed")
        if self.comparison_type == "process" and len({a.deployment for a in self.arms}) != 1:
            raise ValueError("Process comparison holds deployment fixed")
        return self


class FreezeStudy(Matrix):
    expected: str = Field(pattern=r"^[a-f0-9]{64}$")


class StudyChoice(Strict):
    study_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    arm_a: str = Field(max_length=32)
    arm_b: str = Field(max_length=32)
    choices: list[Choice] = Field(default_factory=list, max_length=192)


class SaveComparison(StudyChoice):
    expected: str = Field(pattern=r"^[a-f0-9]{64}$")


def implementation_sha():
    return digest(
        Path(__file__).read_bytes() + Path(__file__).with_name("estimators.py").read_bytes()
    )


class Studies:
    def __init__(self, evaluations, deployment_catalogue=None):
        self.deployment_catalogue = deployment_catalogue
        self.evaluations = evaluations
        self.campaigns = evaluations.campaigns
        self.datasets = evaluations.datasets
        self.store = evaluations.store
        self.lock = threading.RLock()
        self.worker = None
        self.active_id = None
        self.stop_reasons = {}

    def preview(self, request):
        matrix = Matrix.model_validate(
            request.model_dump() if isinstance(request, Matrix) else request
        )
        dataset = self.datasets.read(matrix.dataset_id)
        require(
            set(matrix.exercises) <= {i["exercise"] for i in dataset["body"]["items"]},
            "Every selected exercise must have dataset inputs",
        )
        arms, reasons = [], []
        available = (
            self.deployment_catalogue()["deployments"]
            if self.deployment_catalogue
            and any(a.deployment != "khipu-conformance-v1" for a in matrix.arms)
            else []
        )
        for arm in matrix.arms:
            identity = {"id": "khipu-conformance-v1", "qualification": "synthetic_conformance"}
            if arm.deployment != "khipu-conformance-v1":
                match = [d for d in available if d["id"] == arm.deployment]
                require(len(match) == 1, "Choose a deployment from the current owner inspection")
                identity = match[0]
            config = Configuration(
                suite="dataset-" + dataset["id"],
                deployment=arm.deployment,
                exercises=matrix.exercises,
                conditions=[arm.condition],
                include_spontaneous=False,
                seed=matrix.seed,
            )
            plan = self.campaigns.preview(config)
            reasons.extend(plan["reasons"])
            if arm.deployment != "khipu-conformance-v1":
                reasons.append(
                    "Live owner qualification and spending admission required for " + arm.deployment
                )
            arms.append(
                dict(
                    **arm.model_dump(),
                    deployment_identity=identity,
                    configuration=config.model_dump(),
                    plan=plan["plan"],
                    plan_sha256=plan["sha256"],
                )
            )
        body = dict(
            contract=VERSION,
            configuration=matrix.model_dump(),
            dataset_sha256=dataset["sha256"],
            arms=arms,
            execution_policy="serial_explicit_start_stop_on_noncomplete_arm",
            system_boundary="Khipu frozen recipe, runtime and owner deployment; no arbitrary tools or replacement prompts",
            maximum_cost_usd=0 if not reasons else None,
            quality_eligible=False,
            runnable=not reasons,
            reasons=sorted(set(reasons)),
            warnings=[
                "Synthetic conformance tests mechanics, not model quality",
                "Fart requires a fully reviewed same-arm non-Fart baseline for a primary score",
            ],
        )
        return dict(plan=body, sha256=digest(canonical(body)), runnable=not reasons)

    def freeze(self, request):
        p = self.preview(request.model_dump(exclude={"expected"}))
        require(p["sha256"] == request.expected, "Matrix changed; preview again")
        return self.store.save("studies", p["plan"], p["sha256"])

    def read(self, identifier):
        row = self.store.read("studies", identifier)
        require(row["body"]["contract"] == VERSION, "Unsupported study version")
        matrix = Matrix.model_validate(row["body"]["configuration"])
        require(
            self.datasets.read(matrix.dataset_id)["sha256"] == row["body"]["dataset_sha256"],
            "Study dataset changed or withdrawn",
        )
        return row

    def runs(self, identifier):
        study = self.read(identifier)
        rows, missing = self.store.list("study_runs")
        require(not missing, "Study run bindings unavailable")
        matches = [r for r in rows if r["body"]["study_id"] == identifier]
        require(len(matches) <= 1, "Ambiguous study run binding")
        if not matches:
            return None
        row = matches[0]
        require(
            row["body"]["study_sha256"] == study["sha256"]
            and set(row["body"]["campaigns"]) == {a["id"] for a in study["body"]["arms"]},
            "Study run membership changed",
        )
        for arm in study["body"]["arms"]:
            state, _ = self.campaigns.store.read(row["body"]["campaigns"][arm["id"]])
            self.campaigns.check_workspace(state)
            require(
                state["plan"] == arm["plan"], "Campaign no longer matches the reviewed study arm"
            )
        return row

    def start(self, identifier):
        with self.lock:
            require(
                not self.worker or not self.worker.is_alive(), "Another study matrix is running"
            )
            study = self.read(identifier)
            body = study["body"]
            require(
                body["runnable"]
                and all(a["deployment"] == "khipu-conformance-v1" for a in body["arms"]),
                "Live matrix execution remains unavailable; no fallback or spending",
            )
            current = self.preview(body["configuration"])["plan"]
            # Activation provenance is retained, while admission uses the current context.
            for arm, frozen in zip(current["arms"], body["arms"], strict=True):
                require(
                    same_workspace(arm["plan"]["workspace"], frozen["plan"]["workspace"]),
                    "Study workspace changed",
                )
                arm["plan"]["workspace"] = frozen["plan"]["workspace"]
                arm["plan_sha256"] = digest(canonical(arm["plan"]))
            require(
                current == body, "Runtime, inputs or qualification changed; freeze a new matrix"
            )
            binding = self.runs(identifier)
            if binding is None:
                ids = {}
                for arm in body["arms"]:
                    # Freeze retains its own preview check and stable idempotency key.
                    state = self.campaigns.store.freeze(
                        arm["plan"], "study-" + identifier + "-" + arm["id"]
                    )
                    ids[arm["id"]] = state["id"]
                binding = self.store.save(
                    "study_runs",
                    dict(study_id=identifier, study_sha256=study["sha256"], campaigns=ids),
                    identifier,
                )
            self.active_id = identifier
            self.stop_reasons.pop(identifier, None)
            self.worker = threading.Thread(
                target=self._work,
                args=(identifier, [binding["body"]["campaigns"][a["id"]] for a in body["arms"]]),
                daemon=True,
                name="khipu-study-" + identifier[:8],
            )
            self.worker.start()
        return self.detail(identifier)

    def _work(self, study_id, identifiers):
        # The existing global campaign lease, transport admission, pause/stop,
        # durable attempts and no-retry-on-unknown semantics remain authoritative.
        for cid in identifiers:
            try:
                status = self.campaigns.detail(cid)["status"]
                if status == "complete":
                    continue
                if status != "frozen":
                    self.stop_reasons[study_id] = "Matrix stopped at arm state: " + status
                    break
                self.campaigns.start(cid)
                thread = self.campaigns.live.get(cid)
                if thread:
                    thread.join()
                if self.campaigns.detail(cid)["status"] != "complete":
                    self.stop_reasons[study_id] = (
                        "Matrix stopped after a noncomplete arm; inspect Runs"
                    )
                    break
            except Exception as error:
                self.stop_reasons[study_id] = (
                    str(error.detail)
                    if isinstance(error, HTTPException)
                    else "Matrix admission failed (" + type(error).__name__ + "); inspect Runs"
                )
                break  # Frozen or unsettled state stays visible; never retry silently.

    def detail(self, identifier):
        row = self.read(identifier)
        binding = self.runs(identifier)
        states = (
            {a: self.campaigns.detail(cid) for a, cid in binding["body"]["campaigns"].items()}
            if binding
            else {}
        )
        return dict(
            row,
            campaigns=states,
            stop_reason=self.stop_reasons.get(identifier),
            worker_active=bool(
                self.active_id == identifier and self.worker and self.worker.is_alive()
            ),
            note="Use Runs for per-arm pause, stop, resume and reconciliation. A noncomplete arm stops automatic matrix progression.",
        )

    def listing(self):
        out, missing = [], 0
        for kind in ("studies", "study_comparisons"):
            values, failed = self.store.list(kind)
            available = []
            for row in values:
                try:
                    (self.read if kind == "studies" else self.comparison)(row["id"])
                    available.append(row)
                except (HTTPException, KeyError, ValueError, OSError):
                    failed += 1
            out.append((kind, available))
            missing += failed
        return dict(out, unavailable=missing)

    def evidence(self, identifier):
        binding = self.runs(identifier)
        cids = set(binding["body"]["campaigns"].values()) if binding else set()
        out = []
        rows, _ = self.store.list("evaluations")
        reviews, _ = self.store.list("reviews")
        for row in rows:
            if row["body"].get("selection", {}).get("campaign_id") in cids:
                try:
                    self.evaluations.read(row["id"])
                    out.append(
                        dict(
                            id=row["id"],
                            selection=row["body"]["selection"],
                            spec=row["body"]["spec"],
                            reviews=[r for r in reviews if r["body"]["evaluation_id"] == row["id"]],
                        )
                    )
                except (HTTPException, ValueError, OSError):
                    pass
        return dict(
            evaluations=out,
            note="This results view reveals reviewer identities and scores; keep it outside independent judging",
        )

    def compare_preview(self, request):
        study = self.read(request.study_id)
        run = self.runs(request.study_id)
        require(
            run
            and request.arm_a != request.arm_b
            and {request.arm_a, request.arm_b} <= set(run["body"]["campaigns"]),
            "Select two executed study arms",
        )
        body = study["body"]
        arms = [
            next(a for a in body["arms"] if a["id"] == aid)
            for aid in (request.arm_a, request.arm_b)
        ]
        states = [self.campaigns.store.read(run["body"]["campaigns"][a["id"]])[0] for a in arms]
        require(
            all(s["status"] in {"complete", "partial", "cancelled", "failed"} for s in states),
            "Settle both study arms before comparison",
        )
        dataset = self.datasets.read(body["configuration"]["dataset_id"])
        items = [
            i
            for i in dataset["body"]["items"]
            if i["exercise"] in body["configuration"]["exercises"]
        ]
        cids = {s["id"] for s in states}
        chosen, bindings, compatibility = {}, [], {}
        require(
            len({c.evaluation_id for c in request.choices}) == len(request.choices),
            "Duplicate evaluation choices",
        )
        for choice in request.choices:
            ev = self.evaluations.read(choice.evaluation_id)
            b, sel = ev["body"], ev["body"]["selection"]
            require(
                sel.get("campaign_id") in cids
                and b.get("dataset_id") == dataset["id"]
                and b["evidence_class"] == "fixture",
                "Only native evidence from selected arms can enter a study estimate",
            )
            key = (sel["campaign_id"], sel["trial_id"])
            require(key not in chosen, "Select one evaluation per canonical trial")
            spec = b["spec"]
            arm = arms[next(i for i, s in enumerate(states) if s["id"] == sel["campaign_id"])]
            require(
                spec["repetition"] == 0
                and spec["variant"] != "spontaneous"
                and spec["condition"]
                == ("direct_raw" if spec["exercise"] == "fart" else arm["condition"]),
                "Only canonical primary responses enter study estimates",
            )
            matching = tuple(
                b[k] for k in ("reference_sha256", "rubric_sha256", "evaluator", "evaluator_sha256")
            ) + (spec["input_sha256"],)
            unit = (spec["item_id"], spec["clip_id"])
            require(
                unit not in compatibility or compatibility[unit] == matching,
                "Paired references, rubric, evaluator or input differ",
            )
            compatibility[unit] = matching
            chosen[key] = self.evaluations.resolution(choice.evaluation_id, choice.review_ids)
            bindings.append(
                dict(
                    evaluation_id=ev["id"],
                    sha256=ev["sha256"],
                    reviews={r: self.store.read("reviews", r)["sha256"] for r in choice.review_ids},
                )
            )
        sides, coverage, classifications, costs = [], [], [], []
        for arm, state in zip(arms, states, strict=True):
            entries, excluded, counts, success, classes = [], [], {}, {}, []
            trials = list(state["trials"].values())
            for item in items:
                clips = []
                for clip in item["asset_ids"]:
                    eligible = [
                        t
                        for t in trials
                        if t["spec"]["item_id"] == item["id"]
                        and t["spec"]["clip_id"] == clip
                        and t["spec"]["repetition"] == 0
                        and t["spec"]["variant"] != "spontaneous"
                        and t["spec"]["condition"]
                        == ("direct_raw" if item["exercise"] == "fart" else arm["condition"])
                    ]
                    require(len(eligible) == 1, "Canonical study membership does not reproduce")
                    t = eligible[0]
                    counts[item["exercise"]] = counts.get(item["exercise"], 0) + 1
                    success[item["exercise"]] = success.get(item["exercise"], 0) + (
                        t["status"] == "completed"
                    )
                    res = chosen.get((state["id"], t["id"]), {})
                    complete = res.get("status") == "reviewed"
                    value = res.get("score") if complete else None
                    reason = (
                        res.get("status", "missing_evaluation")
                        if t["status"] == "completed"
                        else "execution_" + t["status"]
                    )
                    if t["status"] != "completed":
                        value = None
                    clips.append(
                        dict(
                            clip_id=clip,
                            score=value,
                            reason=reason,
                            components=(res.get("result") or {}).get("components", {})
                            if complete
                            else {},
                            aci=(res.get("result") or {}).get("aci") if complete else None,
                        )
                    )
                    if item["exercise"] == "fart":
                        classes.append(
                            dict(
                                item_id=item["id"],
                                clip_id=clip,
                                gold=item["label"] if item["label"] != "undetermined" else None,
                                prediction=res.get("prediction", "undetermined")
                                if complete
                                else "undetermined",
                                refusal=res.get("refusal", False) if complete else False,
                            )
                        )
                entries.append(
                    dict(
                        item_id=item["id"],
                        exercise=item["exercise"],
                        stratum=item["split"],
                        expected_clips=len(item["asset_ids"]),
                        clips=clips,
                        score=sum(c["score"] for c in clips) / len(clips)
                        if all(c["score"] is not None for c in clips)
                        else None,
                    )
                )
            baseline = any(
                i["exercise"] in {"soundscape_to_text", "sound_matter"} and i["score"] is not None
                for i in entries
            )
            for item in entries:
                if item["exercise"] == "fart" and not baseline:
                    item["score"] = None
                    for clip in item["clips"]:
                        clip.update(score=None, reason="same_arm_baseline_missing")
            sides.append(entries)
            coverage.append(
                dict(
                    campaign_id=state["id"],
                    status=state["status"],
                    items=entries,
                    excluded_trials=excluded,
                    canonical_success_fraction={ex: success[ex] / n for ex, n in counts.items()},
                    same_arm_baseline_available=baseline,
                )
            )
            classifications.append(dict(arm=arm["id"], outcomes=classes, **confusion(classes)))
            seals = [p for t in trials for p in t["passes"]]
            costs.append(
                dict(
                    arm=arm["id"],
                    sealed_passes=len(seals),
                    physical_model_calls=sum(p["receipt"]["physical_model_calls"] for p in seals),
                    reported_cost_usd=sum(p["receipt"]["cost_usd"] for p in seals),
                    process_wall_ms=sum(p["process_wall_ms"] for p in seals),
                    timing_basis="sum_of_recorded_pass_wall_times; not model latency",
                    execution_success={
                        ex: dict(completed=success[ex], total=n) for ex, n in counts.items()
                    },
                )
            )
        result = paired(*sides, seed=body["configuration"]["seed"])
        result["acousmatic_components"] = {
            component: paired(
                *[
                    [
                        dict(
                            item,
                            score=(
                                sum(
                                    c.get("aci")
                                    if component == "aci"
                                    else c["components"].get(component)
                                    for c in item["clips"]
                                )
                                / len(item["clips"])
                            )
                            if all(
                                (
                                    c.get("aci")
                                    if component == "aci"
                                    else c["components"].get(component)
                                )
                                is not None
                                for c in item["clips"]
                            )
                            else None,
                        )
                        for item in side
                        if item["exercise"] == "acousmatic_contract"
                    ]
                    for side in sides
                ],
                seed=body["configuration"]["seed"],
            )["exercises"]["acousmatic_contract"]
            for component in ("source", "evocation", "calibration", "aci")
        }

        reasons = [
            "synthetic_fixture",
            "semantic_gold_unavailable",
            "evaluator_calibration_not_established",
        ]
        if any(
            result["exercises"][ex]["excluded"] or result["exercises"][ex]["paired_items"] == 0
            for ex in body["configuration"]["exercises"]
        ):
            reasons.append("incomplete_reviewed_pair_coverage")
        if "fart" in body["configuration"]["exercises"] and any(
            not c["same_arm_baseline_available"] for c in coverage
        ):
            reasons.append("same_arm_fart_baseline_missing")
        plan = dict(
            contract="khipu/study-comparison/v1",
            policy_sha256=implementation_sha(),
            configuration=request.model_dump(),
            study_sha256=study["sha256"],
            run_sha256=run["sha256"],
            dataset_sha256=dataset["sha256"],
            comparison_type=body["configuration"]["comparison_type"],
            arms=[{k: a[k] for k in ("id", "name", "deployment", "condition")} for a in arms],
            campaign_hashes={s["id"]: digest(canonical(s)) for s in states},
            evaluation_bindings=bindings,
            coverage=coverage,
            result=result,
            execution=costs,
            fart_classification=classifications,
            classification_note="User-declared labels; no verified semantic gold. Undetermined and refusal outcomes remain visible.",
            quality_eligible=False,
            rank=None,
            eligibility_reasons=reasons,
        )
        return dict(plan=plan, sha256=digest(canonical(plan)))

    def compare(self, request):
        preview = self.compare_preview(
            StudyChoice.model_validate(request.model_dump(exclude={"expected"}))
        )
        require(preview["sha256"] == request.expected, "Comparison evidence changed; preview again")
        return self.store.save("study_comparisons", preview["plan"], preview["sha256"])

    def comparison(self, identifier):
        row = self.store.read("study_comparisons", identifier)
        require(
            row["body"]["policy_sha256"] == implementation_sha(),
            "Study comparison policy version changed",
        )
        fresh = self.compare_preview(StudyChoice.model_validate(row["body"]["configuration"]))
        require(fresh["plan"] == row["body"], "Study comparison evidence changed")
        return row
