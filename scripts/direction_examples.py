#!/usr/bin/env python3
"""Send the hand-written examples to a running Khipu and compare what the local planner made.

usage: direction_examples.py [--khipu http://127.0.0.1:5288] [--out result.json]

Each example's sentence goes to `POST /api/owner/direction`, which asks the local planner through
Oída and validates its order. An example passes when the order is valid and holds what a person
would write by hand (`direction_examples.json`); catalogue names are checked loosely, since a
live workspace has its own. Starts nothing. Needs Khipu, Oída and the planner running.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khipu.direction import examples, matches  # noqa: E402


def request(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=150) as response:
        return json.loads(response.read())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--khipu", default="http://127.0.0.1:5288")
    parser.add_argument("--out")
    args = parser.parse_args()
    runtime = request(args.khipu + "/runtime.json")
    workspace = runtime.get("workspace") or {}
    headers = {
        "X-Khipu-Workspace": str(workspace.get("id")),
        "X-Khipu-Generation": str(workspace.get("generation")),
    }
    rows = []
    for example in examples()["examples"]:
        try:
            answer = request(
                args.khipu + "/api/owner/direction",
                "POST",
                {"sentence": example["sentence"]},
                headers,
            )
            ok = bool(answer.get("valid")) and matches(
                example["expect"], answer.get("order"), loose=True
            )
            rows.append(dict(sentence=example["sentence"], passed=ok, valid=answer.get("valid"),
                             problems=answer.get("problems"), unplaced=answer.get("unplaced"),
                             assumed=answer.get("assumed"), order=answer.get("order"),
                             planner=answer.get("planner")))  # fmt: skip
        except Exception as exc:  # said, and the run goes on
            rows.append(
                dict(
                    sentence=example["sentence"],
                    passed=False,
                    error=f"{type(exc).__name__}: {exc}"[:300],
                )
            )
    result = dict(contract="khipu/direction-examples-result/v1", passed=sum(r["passed"] for r in rows),
                  total=len(rows), examples=rows)  # fmt: skip
    text = json.dumps(result, indent=1, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["passed"] == result["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
