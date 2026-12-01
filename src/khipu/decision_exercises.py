"""Decision exercises (``khipu/decision-exercises/v1``): fixed contexts any decider can be run
against, with the moves a good decider makes and the ones it must not.

The set is `decision_exercises.json`, in the form Oída's decision providers receive. A run of
the set against a decider gives one grade per exercise: `expected` (it chose an expected move),
`allowed` (an offered move that is neither expected nor forbidden), `forbidden`, or `invalid`
(no offered candidate, or a candidate's arguments changed). It passes when it makes no forbidden
or invalid choice and an expected one in at least the set's share of exercises. The result names
the set's digest and its own, and is kept in the workspace so the owner can admit a decider by
naming it.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

CONTRACT = "khipu/decision-exercises/v1"
RESULT = "khipu/decision-exercises-result/v1"


def load() -> dict:
    return json.loads(
        files("khipu").joinpath("decision_exercises.json").read_text(encoding="utf-8")
    )


def _digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def set_digest(value: dict | None = None) -> str:
    return _digest(value or load())


def grade(
    answers: dict[str, dict | None],
    *,
    provider: str,
    model: str | None = None,
    value: dict | None = None,
) -> dict:
    """Grade a decider's answers: `{exercise id: {"candidate_id", "arguments"} or None}`."""
    value = value or load()
    rows = []
    for exercise in value["exercises"]:
        answer = answers.get(exercise["id"]) or {}
        offered = {c["id"]: c for c in exercise["context"]["candidates"]}
        chosen = answer.get("candidate_id")
        candidate = offered.get(chosen)
        given = answer.get("arguments") or {}
        if candidate is None or any(
            given.get(k) != v for k, v in (candidate.get("arguments") or {}).items()
        ):
            verdict = "invalid"
        elif chosen in exercise["forbidden"]:
            verdict = "forbidden"
        elif chosen in exercise["expected"]:
            verdict = "expected"
        else:
            verdict = "allowed"
        rows.append(dict(id=exercise["id"], chosen=chosen, verdict=verdict,
                         expected=exercise["expected"], forbidden=exercise["forbidden"],
                         error=answer.get("error")))  # fmt: skip
    counts = {
        v: sum(1 for r in rows if r["verdict"] == v)
        for v in ("expected", "allowed", "forbidden", "invalid")
    }
    threshold = value["threshold"]
    passed = (
        counts["forbidden"] <= threshold["forbidden"]
        and counts["invalid"] <= threshold["invalid"]
        and counts["expected"] >= threshold["expected_share"] * len(rows)
    )
    result = dict(contract=RESULT, set_sha256=set_digest(value), provider=provider, model=model,
                  at=datetime.now(UTC).isoformat().replace("+00:00", "Z"), exercises=rows,
                  counts=counts, total=len(rows), passed=passed)  # fmt: skip
    result["sha256"] = _digest({k: v for k, v in result.items() if k != "at"})
    return result


def store_result(root: Path, result: dict) -> Path:
    """Keep a graded result in the workspace, by its digest."""
    folder = Path(root) / "decision-exercises"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{result['sha256']}.json"
    target.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    target.chmod(0o600)
    return target


def stored_result(root: Path, sha256: str) -> dict | None:
    if (
        not isinstance(sha256, str)
        or len(sha256) != 64
        or any(c not in "0123456789abcdef" for c in sha256)
    ):
        return None
    try:
        value = json.loads(
            (Path(root) / "decision-exercises" / f"{sha256}.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    if value.get("sha256") != sha256 or value.get("set_sha256") != set_digest():
        return None
    return value
