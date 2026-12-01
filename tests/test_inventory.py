"""The generated inventory, and the counting mistakes it exists to prevent.

Finding P1-05 / note N-05. The audit's route inventory carried a total that
disagreed with its own method subtotals, and the running service's
``/openapi.json`` returned no ``paths`` to check it against.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

INVENTORY = ROOT / "docs" / "inventory.json"


def _inventory() -> dict:
    return json.loads(INVENTORY.read_text())


def test_the_inventory_is_current():
    """Regenerating must not change it. Counts drift when nobody regenerates."""
    result = subprocess.run(
        [sys.executable, "scripts/generate_inventory.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_source_inventory_freshness_does_not_depend_on_a_sibling_owner_checkout():
    spec = importlib.util.spec_from_file_location(
        "generate_inventory", ROOT / "scripts/generate_inventory.py"
    )
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    observed = _inventory()
    isolated = json.loads(json.dumps(observed))
    isolated["listening"]["akouo"] = {"available": False}
    assert generator._stable(observed) == generator._stable(isolated)
    isolated["http"]["public_only"]["total_path_method_pairs"] += 1
    assert generator._stable(observed) != generator._stable(isolated)


def test_method_subtotals_add_up_to_the_total():
    """The exact defect in the original inventory."""
    for name, section in _inventory()["http"].items():
        assert sum(section["by_method"].values()) == section["total_path_method_pairs"], (
            f"{name}: method subtotals disagree with the total, as the audit's did"
        )


def test_owner_controls_expose_more_than_the_public_surface():
    http = _inventory()["http"]
    assert (
        http["owner_controls"]["total_path_method_pairs"]
        > http["public_only"]["total_path_method_pairs"]
    ), "owner controls should add routes; if not, the walk is missing them"


def test_the_walk_descends_into_included_routers():
    """The reason the surface was uncountable from outside.

    ``app.include_router`` does not flatten routes into ``app.routes`` in this
    FastAPI version; it appends an ``_IncludedRouter`` wrapper. A walk that does
    not descend reports roughly a sixth of the real surface.
    """
    from khipu.server import create_app

    app = create_app(owner_urls={"oida": "http://127.0.0.1:8865"})
    shallow = sum(1 for route in app.routes if getattr(route, "methods", None))
    counted = _inventory()["http"]["owner_controls"]["total_path_method_pairs"]

    assert counted > shallow * 2, (
        f"the inventory counted {counted} pairs but a shallow walk sees {shallow}; "
        "if these converge, check that included routers are still being traversed"
    )


def test_owner_routes_are_actually_present():
    """Spot-check paths the paper and the plan refer to by name."""
    paths = {route["path"] for route in _inventory()["http"]["owner_controls"]["routes"]}
    for expected in (
        "/api/owner/covenant",
        "/api/owner/listening/options",
        "/api/owner/transport/{action}",
        "/api/owner/observatory",
    ):
        assert expected in paths, f"{expected} is missing from the generated inventory"


def test_listening_counts_are_kept_apart_from_http_counts():
    """An HTTP route is not a listening route (plan §5.2)."""
    inventory = _inventory()
    assert "http" in inventory and "listening" in inventory
    assert "routes" not in inventory["listening"], (
        "listening vocabulary must not be filed under HTTP routes"
    )


def test_seventeen_listening_modes_counted_from_the_skills_directory():
    akouo = _inventory()["listening"]["akouo"]
    if not akouo.get("modes"):
        import pytest

        pytest.skip("no AKOUO checkout beside this one")
    assert akouo["listening_modes"] == 17
    assert akouo["skill_directories"] == akouo["listening_modes"] + len(
        akouo["not_listening_modes"]
    ), "the directory count and the mode count must differ by exactly the non-modes"
    assert "agent-native-listening" in akouo["modes"], (
        "the mode the app-level enum omits must be present; that omission is why "
        "the enum is not the authority"
    )


def test_route_presets_are_not_claimed_as_a_static_count():
    """They are negotiated from Oída, so a number here would name no subject."""
    presets = _inventory()["listening"]["route_presets"]
    assert presets["static_count_available"] is False
    observation = presets.get("observation")
    if observation is None:
        return  # nothing was running when the inventory was generated
    assert observation["observed_at"], "an observation without a date is a claim"
    assert observation["workspace"], "an observation that names no workspace names no subject"
