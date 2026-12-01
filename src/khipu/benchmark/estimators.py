"""Versioned item/set estimators. Repetitions and attempts are never sampling units."""

import math

import numpy as np

WEIGHTS = {
    "soundscape_to_text": 0.4,
    "sound_matter": 0.35,
    "acousmatic_contract": 0.2,
    "fart": 0.05,
}
METHOD = "stratified-paired-items-v1"


def composite(values):
    if any(values.get(k) is None for k in WEIGHTS):
        return {"geometric": None, "arithmetic": None}
    return {
        "geometric": 0.0
        if any(values[k] == 0 for k in WEIGHTS)
        else math.exp(sum(w * math.log(values[k]) for k, w in WEIGHTS.items())),
        "arithmetic": sum(w * values[k] for k, w in WEIGHTS.items()),
    }


def aci(source, evocation, calibration):
    if any(v is None for v in (source, evocation, calibration)):
        return None
    if source == 0 or evocation == 0:
        return 0.0
    return 2 * source * evocation / (source + evocation) * calibration / 100


def confusion(rows):
    """Unknown gold excluded explicitly; abstention/refusal still count against recall."""
    valid = [r for r in rows if r["gold"] in {"target", "foil"}]
    counts = {
        g: {p: 0 for p in ("target", "foil", "undetermined", "refused")} for g in ("target", "foil")
    }
    for r in valid:
        counts[r["gold"]]["refused" if r["refusal"] else r["prediction"]] += 1
    f1 = []
    for g, other in (("target", "foil"), ("foil", "target")):
        tp, fp = counts[g][g], counts[other][g]
        fn = sum(counts[g].values()) - tp
        f1.append(2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None)
    n = len(valid)
    foils = sum(counts["foil"].values())
    return {
        "counts": counts,
        "total": len(rows),
        "assessable": n,
        "missing_gold": len(rows) - n,
        "macro_f1": sum(f1) / 2 if all(v is not None for v in f1) else None,
        "false_positive_rate": counts["foil"]["target"] / foils if foils else None,
        "coverage": sum(counts[g][p] for g in counts for p in ("target", "foil")) / n
        if n
        else None,
        "refusal_rate": sum(counts[g]["refused"] for g in counts) / n if n else None,
    }


def paired(a, b, seed=0, draws=10000):
    """Input: one canonical item/set score per side, explicit stratum, null for gaps.

    Resample paired whole items independently within each exercise/stratum; take
    equal stratum means. Composite draws reuse the same component draws jointly.
    Small strata are disclosed; percentile intervals do not establish equivalence.
    """
    rng = np.random.default_rng(seed)
    result, samples = {}, {"a": {}, "b": {}}
    for exercise in WEIGHTS:
        left = {r["item_id"]: r for r in a if r["exercise"] == exercise}
        right = {r["item_id"]: r for r in b if r["exercise"] == exercise}
        union = sorted(set(left) | set(right))
        common, excluded = [], []
        for key in union:
            x, y = left.get(key), right.get(key)
            if not x or not y or x["score"] is None or y["score"] is None:
                excluded.append({"item_id": key, "reason": "missing_or_unassessable_pair"})
            elif x["stratum"] != y["stratum"]:
                raise ValueError("Incompatible item strata")
            else:
                common.append((key, x["stratum"], x["score"], y["score"]))
        groups = {s: [r for r in common if r[1] == s] for s in sorted({r[1] for r in common})}
        expected_strata = {r["stratum"] for r in [*left.values(), *right.values()]}
        missing_strata = sorted(expected_strata - set(groups))
        means, boots = [], []
        for group in groups.values():
            values = np.array([[r[2], r[3]] for r in group], dtype=float)
            means.append(values.mean(axis=0))
            boots.append(values[rng.integers(0, len(group), size=(draws, len(group)))].mean(axis=1))
        report = {
            "paired_items": len(common),
            "total_items": len(union),
            "excluded": excluded,
            "missing_strata": missing_strata,
            "strata": {s: len(g) for s, g in groups.items()},
            "small_strata": [s for s, g in groups.items() if len(g) < 2],
            "a": None,
            "b": None,
            "difference": None,
            "interval_95": None,
        }
        if means and not missing_strata:
            mean, boot = np.mean(means, axis=0), np.mean(boots, axis=0)
            diff = boot[:, 0] - boot[:, 1]
            report.update(
                a=float(mean[0]),
                b=float(mean[1]),
                difference=float(mean[0] - mean[1]),
                interval_95=np.quantile(diff, [0.025, 0.975]).tolist(),
            )
            samples["a"][exercise], samples["b"][exercise] = boot[:, 0], boot[:, 1]
        result[exercise] = report
    composites = {side: composite({k: r[side] for k, r in result.items()}) for side in ("a", "b")}
    interval = None
    if all(len(samples[side]) == 4 for side in samples):
        joint = {}
        for side in samples:
            joint[side] = np.prod([samples[side][k] ** w for k, w in WEIGHTS.items()], axis=0)
        interval = np.quantile(joint["a"] - joint["b"], [0.025, 0.975]).tolist()
    return {
        "method": METHOD,
        "seed": seed,
        "resamples": draws,
        "unit": "whole_item_or_matched_set",
        "exercises": result,
        "composite": composites,
        "composite_difference_interval_95": interval,
        "scope": "paired_common_items; exploratory; no equivalence claim",
    }
