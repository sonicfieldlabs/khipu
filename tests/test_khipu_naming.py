"""The Khipu rename (and the Telar rename before it) has an explicit, non-growing compatibility boundary."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / "docs" / "khipu-naming-policy.json"

spec = importlib.util.spec_from_file_location(
    "check_khipu_naming", ROOT / "scripts" / "check_khipu_naming.py"
)
CHECK = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(CHECK)


def test_khipu_naming_policy_is_current():
    result = subprocess.run(
        [sys.executable, "scripts/check_khipu_naming.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_khipu_naming_policy_is_structurally_complete():
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    assert CHECK.validate_policy(policy) == []


def test_naming_categories_preserve_the_product_evidence_boundary():
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    markers = {item["id"]: item for item in policy["markers"]}
    assert (
        CHECK.classify("README.md", markers["former_central_product_name"], policy)
        == "compatibility_interface"
    )
    assert (
        CHECK.classify("src/khipu/server.py", markers["legacy_contract_namespace"], policy)
        == "stable_protocol"
    )
    assert (
        CHECK.classify("src/khipu/server.py", markers["legacy_environment_variable"], policy)
        == "compatibility_interface"
    )
    assert (
        CHECK.classify(
            "docs/acceptance-2026-09-15-v30-phase3.md",
            markers["former_central_product_name"],
            policy,
        )
        is None
    )
    assert (
        CHECK.classify(
            "docs/new-unregistered-note.md", markers["former_central_product_name"], policy
        )
        is None
    )


def test_naming_gate_refuses_growth_above_the_phase_two_baseline():
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    allowed = policy["maximums"]["former_central_product_name"]["compatibility_interface"]
    problems = CHECK.check(
        policy,
        Counter({("former_central_product_name", "compatibility_interface"): allowed + 1}),
    )
    assert problems == [
        "former_central_product_name/compatibility_interface: "
        f"{allowed + 1} match(es) exceed Phase 2 maximum {allowed}"
    ]


def test_telar_is_a_former_name_with_stable_contracts():
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    markers = {item["id"]: item for item in policy["markers"]}
    assert policy["canonical_product"] == "Khipu"
    assert (
        CHECK.classify("src/khipu/station_feed.py", markers["telar_contract_namespace"], policy)
        == "stable_protocol"
    )
    assert (
        CHECK.classify("web/src/App.tsx", markers["former_telar_product_name"], policy)
        == "current_product_identity"
    )
    assert "current_product_identity" not in policy["maximums"]["former_telar_product_name"]
    assert "current_product_identity" not in policy["maximums"]["telar_internal_symbol"]
    assert (
        CHECK.classify(
            "docs/acceptance-2026-09-24-phase3-runtime-and-showcase.md",
            markers["former_telar_product_name"],
            policy,
        )
        is None
    )
