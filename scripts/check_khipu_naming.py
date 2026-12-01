#!/usr/bin/env python3
"""Enforce the bounded inventory of Khipu's legacy naming markers (Centaur, Telar)."""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / "docs" / "khipu-naming-policy.json"
CATEGORIES = {
    "compatibility_interface",
    "conceptual_method",
    "current_product_identity",
    "historical_evidence",
    "persistent_storage",
    "policy_record",
    "stable_protocol",
    "station_artifact",
}


def load_policy(path: Path = POLICY) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_policy(policy: dict) -> list[str]:
    problems: list[str] = []
    if policy.get("contract") != "telar/naming-policy/v1":
        problems.append("policy contract must be telar/naming-policy/v1")
    if policy.get("canonical_product") != "Khipu":
        problems.append("canonical product must be Khipu")
    marker_ids = [marker.get("id") for marker in policy.get("markers", [])]
    if len(marker_ids) != len(set(marker_ids)):
        problems.append("marker ids must be unique")
    maximums = policy.get("maximums", {})
    if set(maximums) != set(marker_ids):
        problems.append("maximums must define exactly one baseline for every marker")
    for marker in policy.get("markers", []):
        if marker.get("living_category") not in CATEGORIES:
            problems.append(f"{marker.get('id')}: unknown living category")
        if any(value not in CATEGORIES for value in marker.get("path_categories", {}).values()):
            problems.append(f"{marker.get('id')}: unknown path category")
        try:
            re.compile(marker.get("pattern", ""))
        except re.error as error:
            problems.append(f"{marker.get('id')}: invalid pattern: {error}")
    for marker, categories in maximums.items():
        for category, count in categories.items():
            if category not in CATEGORIES:
                problems.append(f"{marker}: unknown baseline category {category}")
            if not isinstance(count, int) or count < 0:
                problems.append(f"{marker}/{category}: maximum must be a non-negative integer")
    return problems


def candidate_files(root: Path = ROOT) -> list[str]:
    if not (root / ".git").exists():
        excluded = {
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".venv",
            "node_modules",
            "dist",
            "dist-artifact",
            ".git",
        }
        return sorted(
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.is_file() and not excluded.intersection(p.relative_to(root).parts)
        )
    output = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
    ).decode()
    return sorted(name for name in set(output.split("\0")) if name)


def path_scope(path: str, policy: dict) -> str | None:
    if path in policy["policy_paths"]:
        return "policy_record"
    if any(fnmatch.fnmatchcase(path, pattern) for pattern in policy["historical_path_globs"]):
        return "historical_evidence"
    if any(fnmatch.fnmatchcase(path, pattern) for pattern in policy["living_path_globs"]):
        return "living"
    return None


def classify(path: str, marker: dict, policy: dict) -> str | None:
    scope = path_scope(path, policy)
    if scope in {"policy_record", "historical_evidence"}:
        return scope
    if scope == "living":
        return marker.get("path_categories", {}).get(path, marker["living_category"])
    return None


def scan(policy: dict, root: Path = ROOT) -> tuple[Counter, list[str]]:
    compiled = [(marker, re.compile(marker["pattern"])) for marker in policy["markers"]]
    counts: Counter = Counter()
    problems: list[str] = []
    for relative in candidate_files(root):
        path = root / relative
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for marker, pattern in compiled:
            matches = list(pattern.finditer(text))
            if not matches:
                continue
            category = classify(relative, marker, policy)
            if category is None:
                problems.append(
                    f"{relative}: {marker['id']} has {len(matches)} match(es) outside declared scopes"
                )
                continue
            counts[(marker["id"], category)] += len(matches)
    return counts, problems


def nested_counts(counts: Counter) -> dict[str, dict[str, int]]:
    value: dict[str, dict[str, int]] = {}
    for (marker, category), count in sorted(counts.items()):
        value.setdefault(marker, {})[category] = count
    return value


def check(policy: dict, counts: Counter) -> list[str]:
    problems: list[str] = []
    maximums = policy.get("maximums", {})
    for (marker, category), count in sorted(counts.items()):
        allowed = maximums.get(marker, {}).get(category)
        if allowed is None:
            problems.append(f"{marker}/{category}: {count} match(es) have no allowed baseline")
        elif count > allowed:
            problems.append(
                f"{marker}/{category}: {count} match(es) exceed Phase 2 maximum {allowed}"
            )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--print-baseline",
        action="store_true",
        help="print observed marker/class totals without accepting or writing them",
    )
    args = parser.parse_args()
    policy = load_policy()
    problems = validate_policy(policy)
    counts, scan_problems = scan(policy)
    problems.extend(scan_problems)
    if args.print_baseline:
        print(json.dumps(nested_counts(counts), indent=2, sort_keys=True))
    else:
        problems.extend(check(policy, counts))
        for marker, categories in nested_counts(counts).items():
            detail = ", ".join(f"{name}={count}" for name, count in categories.items())
            print(f"{marker}: {detail}")
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}", file=sys.stderr)
        return 1
    if not args.print_baseline:
        print("Khipu naming policy is within the accepted baseline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
