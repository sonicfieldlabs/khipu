#!/usr/bin/env python3
"""Run the decision exercises against one of Oída's deciders and grade the answers.

usage: decision_exercises.py --oida-python <Oída's python> --provider akouo|rules [--out result.json]

The deciders that need no model (`akouo`, `rules`) are run in Oída's own environment, each
exercise's context given to the provider as Oída's routing would give it. The local planner
(`local_ecology`) needs its gateway and Oída's reasoning registry; it is run through a running
Oída (not by this script). Nothing is written to any workspace: the result goes to stdout or to
`--out`, and the owner stores it in Khipu to admit a decider.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khipu.decision_exercises import grade, load  # noqa: E402

RUNNER = r"""
import json, sys
from oida.routing.akouo_decider import AkouoDecisionProvider
from oida.routing.providers import RulesDecisionProvider
provider = {"akouo": AkouoDecisionProvider, "rules": RulesDecisionProvider}[sys.argv[1]]()
out = {}
for exercise in json.load(sys.stdin)["exercises"]:
    try:
        proposal = provider.decide(exercise["context"])
        out[exercise["id"]] = {"candidate_id": proposal.candidate_id, "arguments": proposal.arguments}
    except Exception as exc:  # an exercise the provider cannot answer is graded invalid
        out[exercise["id"]] = {"candidate_id": None, "error": type(exc).__name__ + ": " + str(exc)[:200]}
print(json.dumps(out, default=str))
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--oida-python", required=True)
    parser.add_argument("--provider", choices=("akouo", "rules"), required=True)
    parser.add_argument("--out")
    args = parser.parse_args()
    value = load()
    done = subprocess.run(
        [args.oida_python, "-I", "-c", RUNNER, args.provider],
        input=json.dumps(value), capture_output=True, text=True, timeout=120, check=True,
    )  # fmt: skip
    answers = json.loads(done.stdout.strip().splitlines()[-1])
    result = grade(answers, provider=args.provider, value=value)
    # The raw answers go with the result, so Khipu grades them again when the owner stores it.
    result["answers"] = answers
    text = json.dumps(result, indent=1, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
