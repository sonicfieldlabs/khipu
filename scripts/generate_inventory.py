#!/usr/bin/env python3
"""Regenerate Khipu's route, mode and preset inventory.

Finding P1-05 and note N-05. The original audit's route inventory had a total
that disagreed with its own method subtotals, and a read-only probe of the
running service's ``/openapi.json`` returned no ``paths`` — because the app is
constructed with ``openapi_url=None``, so there is no schema document to read.
Counts were therefore being carried forward by hand.

This regenerates them from the app's actual registration mechanism: the FastAPI
router is built and its routes enumerated. Nothing is copied from a previous
count.

Three things this is careful about:

* **The counts are of different kinds.** An HTTP route is not a listening route
  and neither is an argumentative stage in the paper. They are kept in separate
  sections and never summed together.
* **Owner controls change the surface.** The app registers different routes
  depending on whether owner controls and a workspace context are enabled, so
  the inventory records which configuration it counted.
* **A route object is not a route.** One registration may serve several methods.
  The total counts (path, method) pairs, and the subtotals add up to it by
  construction rather than by hope.

Usage:
    python3 scripts/generate_inventory.py            # write docs/inventory.json
    python3 scripts/generate_inventory.py --check    # fail if it would change
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

CONTRACT = "centaur/inventory/v1"
OUT = REPO / "docs" / "inventory.json"

#: Methods a router registers automatically and that nobody calls.
IMPLICIT_METHODS = frozenset({"HEAD", "OPTIONS"})


def _walk(routes, pairs: list[tuple[str, str]]) -> None:
    """Collect (path, method) pairs, descending into included routers.

    This is the detail that made the surface uncountable from outside. In this
    FastAPI version ``app.include_router`` does not flatten the router's routes
    into ``app.routes``; it appends one ``_IncludedRouter`` wrapper that holds
    the original router. A walk over ``app.routes`` alone therefore sees the
    eighteen owner routers as eighteen opaque objects and reports a fraction of
    the real surface — which is the same reason the app's ``/openapi.json``
    (disabled here anyway, ``openapi_url=None``) could not be used as the
    inventory, and why hand-maintained counts drifted.
    """
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            _walk(getattr(included, "routes", []), pairs)
            continue
        methods = getattr(route, "methods", None)
        path = getattr(route, "path", None)
        if not methods or not path:
            continue
        for method in sorted(methods):
            if method in IMPLICIT_METHODS:
                continue
            pairs.append((path, method))


def _routes(**kwargs) -> list[tuple[str, str]]:
    """Every (path, method) pair this configuration serves."""
    from khipu.server import create_app

    # Count the declared frontend routes consistently before and after a build.
    # This app is only enumerated, never served; the checked-in web directory
    # supplies the presence gate without depending on ignored dist artifacts.
    app = create_app(static_dir=REPO / "web", **kwargs)
    pairs: list[tuple[str, str]] = []
    _walk(app.routes, pairs)
    return sorted(set(pairs))


def _http_section() -> dict:
    """Count the surface under each configuration the supervisor actually uses."""
    configurations = {
        # What a reader of the published site reaches.
        "public_only": {"public_only": True},
        # What the owner reaches locally, which is the surface the paper describes.
        "owner_controls": {"owner_urls": {"oida": "http://127.0.0.1:8865"}},
    }

    sections: dict[str, dict] = {}
    for name, kwargs in configurations.items():
        pairs = _routes(**kwargs)
        by_method = Counter(method for _, method in pairs)
        sections[name] = {
            "configuration": kwargs,
            "total_path_method_pairs": len(pairs),
            "by_method": dict(sorted(by_method.items())),
            "distinct_paths": len({path for path, _ in pairs}),
            "routes": [{"path": path, "method": method} for path, method in pairs],
        }
        # The defect the original inventory had, made impossible here.
        assert sum(by_method.values()) == len(pairs), (
            f"{name}: method subtotals do not add to the total"
        )
    return sections


def _listening_section() -> dict:
    """AKOÚŌ modes and Khipu's own presets. Counted, never quoted.

    These are *not* HTTP routes and are deliberately in their own section. The
    dated baselines in the plan — 17 modes, 11 presets, 3 compound routes — are
    observations, not constants, and this recounts them from the candidate.
    """
    out: dict = {}

    # Modes come from the AKOÚŌ checkout when it is beside this one. Two entries
    # in skills/ are not listening modes, so the directory count is not the mode
    # count and the difference is stated rather than silently subtracted.
    akouo = REPO.parent / "akouo"
    skills_dir = akouo / "skills"
    non_modes = {"akouo-router", "reference-layer"}
    if skills_dir.is_dir():
        entries = sorted(p.name for p in skills_dir.iterdir() if p.is_dir())
        modes = [name for name in entries if name not in non_modes]
        out["akouo"] = {
            "source": "akouo/skills/",
            "observed_at": datetime.now(UTC).isoformat(),
            "scope": "External owner catalogue observation; not a Khipu source-tree invariant",
            "skill_directories": len(entries),
            "listening_modes": len(modes),
            "not_listening_modes": sorted(non_modes & set(entries)),
            "modes": modes,
            "note": (
                "Counted from the skills directory, which is authoritative along "
                "with akouo.manifest.json. app/src/akouo/types.ts omits "
                "agent-native-listening and reads one fewer; it is not used here."
            ),
        }
    else:
        out["akouo"] = {
            "source": "akouo/skills/",
            "available": False,
            "note": "No AKOÚŌ checkout beside this one; modes were not counted.",
        }

    # Route presets are *not* a constant in this repository. listening.py reads
    # them from `controls["route_presets"]`, which Khipu negotiates from
    # Oída — so a preset count is a dated runtime observation about a particular
    # owner, not a property of this source tree. Writing a static number here
    # would be exactly the conflation plan §3.4 warns about.
    out["route_presets"] = {
        "source": "negotiated from Oída at runtime (controls['route_presets'])",
        "static_count_available": False,
        "note": (
            "Counted only against a running owner, and true only for that owner "
            "at that moment. Any figure quoted without a date and an owner "
            "identity is unsupported."
        ),
    }

    return out


def build() -> dict:
    return {
        "contract": CONTRACT,
        "generated_at": datetime.now(UTC).isoformat(),
        "generated_by": "scripts/generate_inventory.py",
        "note": (
            "Regenerated from the app's own route registration, not from a previous "
            "count. An HTTP route, a listening route and an argumentative stage in "
            "the paper are three different things and are never summed together."
        ),
        "http": _http_section(),
        "listening": _listening_section(),
    }


def _stable(inventory: dict) -> str:
    """Only what the source tree determines, so --check compares content.

    Timestamps, the external AKOÚŌ catalogue and live preset observations are
    excluded. Sibling checkouts and running owners are not properties of this
    repository. Their dated observations stay in the generated record, but do
    not make a detached source candidate stale.
    """
    copy = json.loads(json.dumps(inventory))
    copy.pop("generated_at", None)
    copy.get("listening", {}).pop("akouo", None)
    presets = copy.get("listening", {}).get("route_presets")
    if isinstance(presets, dict):
        presets.pop("observation", None)
    return json.dumps(copy, indent=2, sort_keys=True, ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="fail if the written inventory is out of date"
    )
    args = parser.parse_args()

    inventory = build()
    if args.check:
        if not OUT.is_file():
            print(f"{OUT} does not exist; run without --check", file=sys.stderr)
            return 1
        existing = json.loads(OUT.read_text())
        if _stable(existing) != _stable(inventory):
            print(
                f"{OUT.relative_to(REPO)} is out of date. Regenerate it with "
                "scripts/generate_inventory.py.",
                file=sys.stderr,
            )
            return 1
        print(f"{OUT.relative_to(REPO)} is current")
        return 0

    OUT.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n")
    http = inventory["http"]
    for name, section in http.items():
        print(
            f"{name}: {section['total_path_method_pairs']} path/method pairs "
            f"across {section['distinct_paths']} paths {section['by_method']}"
        )
    listening = inventory["listening"]
    if "listening_modes" in listening.get("akouo", {}):
        print(f"akouo: {listening['akouo']['listening_modes']} listening modes")
    if "count" in listening.get("route_presets", {}):
        print(f"presets: {listening['route_presets']['count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
