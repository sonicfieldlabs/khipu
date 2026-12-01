"""Operational classification coverage v2 alongside byte-identical frozen estimates.

This derived view never enters a v1 comparison body, preview hash or portable
package. Missing judging and unsuccessful execution are not observed abstentions.
"""

from pathlib import Path

from .evaluations import require
from .imports import canonical
from .sources import digest

CONTRACT = "khipu/classification-coverage/v2"
OUTCOMES = (
    "target",
    "foil",
    "undetermined",
    "refused",
    "missing_review",
    "execution_failed",
    "execution_cancelled",
    "execution_unknown",
    "execution_incomplete",
)


def outcome(execution_status, resolution):
    if execution_status != "completed":
        state = {
            "failed": "execution_failed",
            "cancelled": "execution_cancelled",
            "unknown": "execution_unknown",
            "needs_review": "execution_unknown",
        }.get(execution_status, "execution_incomplete")
        return dict(outcome=state, prediction=None, refusal=None)
    if resolution.get("status") != "reviewed":
        return dict(outcome="missing_review", prediction=None, refusal=None)
    prediction = resolution.get("prediction")
    require(prediction in {"target", "foil", "undetermined"}, "Invalid reviewed classification")
    refusal = resolution.get("refusal")
    require(type(refusal) is bool, "Invalid reviewed refusal")
    return dict(
        outcome="refused" if refusal else prediction, prediction=prediction, refusal=refusal
    )


def summarize(rows):
    states = dict.fromkeys(OUTCOMES, 0)
    counts = {
        g: dict.fromkeys(("target", "foil", "undetermined", "refused"), 0)
        for g in ("target", "foil")
    }
    included = []
    for row in rows:
        states[row["outcome"]] += 1
        if row["gold"] in counts and row["outcome"] in counts[row["gold"]]:
            included.append(row)
            counts[row["gold"]][row["outcome"]] += 1
    n = len(included)
    f1, recall = {}, {}
    for gold, other in (("target", "foil"), ("foil", "target")):
        tp, fp = counts[gold][gold], counts[other][gold]
        denominator = sum(counts[gold].values())
        fn = denominator - tp
        recall[gold] = tp / denominator if denominator else None
        f1[gold] = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    observed = sum(states[k] for k in ("target", "foil", "undetermined", "refused"))
    return dict(
        total=len(rows),
        states=states,
        counts=counts,
        reviewed=observed,
        missing_gold=sum(r["gold"] not in counts for r in rows),
        assessable=n,
        excluded=len(rows) - n,
        review_coverage=observed / len(rows) if rows else None,
        class_coverage=sum(counts[g][p] for g in counts for p in ("target", "foil")) / n
        if n
        else None,
        recall=recall,
        macro_f1=sum(f1.values()) / 2 if all(v is not None for v in f1.values()) else None,
        false_positive_rate=counts["foil"]["target"] / sum(counts["foil"].values())
        if sum(counts["foil"].values())
        else None,
        refusal_rate=sum(counts[g]["refused"] for g in counts) / n if n else None,
        outcomes=rows,
    )


def coverage(plan, evaluations, studies=None):
    """Called only after the native comparison's existing evidence validation."""
    selected = {}
    for binding in plan["evaluation_bindings"]:
        evaluation = evaluations.read(binding["evaluation_id"])
        require(evaluation["sha256"] == binding["sha256"], "Classification evaluation changed")
        for rid, sha in binding["reviews"].items():
            require(
                evaluations.store.read("reviews", rid)["sha256"] == sha,
                "Classification review changed",
            )
        selection = evaluation["body"]["selection"]
        selected[(selection["campaign_id"], selection["trial_id"])] = evaluations.resolution(
            evaluation["id"], list(binding["reviews"])
        )
    arms, gold = {}, {}
    if studies is not None:
        study = studies.read(plan["configuration"]["study_id"])
        binding = studies.runs(study["id"])
        arms = {cid: arm for arm, cid in binding["body"]["campaigns"].items()}
        dataset = studies.datasets.read(study["body"]["configuration"]["dataset_id"])
        gold = {
            item["id"]: item["label"]
            for item in dataset["body"]["items"]
            if item["exercise"] == "fart"
        }
    reports = []
    for cid, expected in plan["campaign_hashes"].items():
        state = evaluations.campaigns.store.read(cid)[0]
        require(digest(canonical(state)) == expected, "Classification campaign changed")
        rows = []
        for trial in sorted(state["trials"].values(), key=lambda trial: trial["id"]):
            spec = trial["spec"]
            if (
                spec["exercise"] != "fart"
                or spec["repetition"] != 0
                or spec["variant"] == "spontaneous"
                or spec["condition"] != "direct_raw"
            ):
                continue
            resolution = selected.get((cid, trial["id"]), {})
            rows.append(
                dict(
                    trial_id=trial["id"],
                    item_id=spec["item_id"],
                    clip_id=spec["clip_id"],
                    gold=gold.get(spec["item_id"])
                    if gold.get(spec["item_id"]) in {"target", "foil"}
                    else None,
                    execution_status=trial["status"],
                    review_status=resolution.get("status", "not_selected"),
                    **outcome(trial["status"], resolution),
                )
            )
        reports.append(dict(arm=arms.get(cid, cid), **summarize(rows)))
    result = dict(
        contract=CONTRACT,
        policy_sha256=digest(Path(__file__).read_bytes()),
        source_plan_sha256=digest(canonical(plan)),
        arms=sorted(reports, key=lambda report: report["arm"]),
        denominators={
            "recall_and_macro_f1": "completed execution and resolved selected review with known label; observed undetermined/refusal count against recall",
            "class_coverage_and_refusal_rate": "same completed, reviewed, known-label rows",
            "false_positive_rate": "foil rows in the same assessable cohort, including observed abstentions/refusals",
            "review_coverage": "completed, resolved selected reviews divided by all canonical Fart trials",
            "excluded": "missing/single/disputed review, unsuccessful execution or unknown label; never an observed prediction",
        },
        gold_assurance="User-declared labels only"
        if studies
        else "No verified semantic gold in the built-in fixture corpus",
        quality_eligible=False,
        rank=None,
        scope="Operational diagnostic coverage; frozen comparison statistics and portable bytes remain v1; no scientific qualification",
    )
    return dict(result, sha256=digest(canonical(result)))


def with_coverage(value, evaluations, studies=None):
    plan = value.get("plan", value.get("body"))
    return dict(value, operational_classification=coverage(plan, evaluations, studies))
