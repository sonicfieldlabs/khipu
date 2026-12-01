#!/usr/bin/env python3
"""Observe owner availability into an explicit private output.

Catalogue membership, availability, deployment and qualification remain distinct.
Unavailable observations never overwrite retained evidence. Use --output outside
the repository; --check compares that output against a fresh owner observation.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

CONTRACT = "centaur/qualification-matrix/v2"
# The v1 observation is historical evidence, not a mutable status cache.

OIDA = "http://127.0.0.1:8865"
CENTRAL = "http://127.0.0.1:5288"

#: What an entry needs before it could be qualified. Each is a different task
#: with a different owner and, for two of them, a different budget.
BLOCKERS = {
    "weights_not_downloaded": (
        "Owner reports not installed for this catalogue ID. Physical weight "
        "inventory and alias reconciliation are required before authorizing a download."
    ),
    "no_credential": (
        "A cloud model with no stored credential. Needs a key in the Keychain and "
        "the provider enabled, which are two separate actions."
    ),
    "hardware_absent": (
        "Needs hardware this machine does not have. A provision task, not a software defect."
    ),
    "experimental": "Marked experimental by its own catalogue entry.",
    "cloud_unavailable_undetermined": "Owner reports unavailable; credential, provider and model-access causes are not established.",
    "installed_unavailable": "Owner reports installed but unavailable; backend admission requires investigation.",
    "availability_undetermined": "Owner did not provide a boolean availability observation.",
    "none": "Owner advertises availability; execution and qualification are not established here.",
}


def _get(url: str, timeout: float = 8.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310
            value = json.loads(response.read().decode("utf-8"))
            return value if isinstance(value, dict) else None
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None


def classify(entry: dict) -> str:
    """Why this entry cannot be run, in the vocabulary above."""
    if entry.get("available") is True:
        return "none"
    if entry.get("available") is not False:
        return "availability_undetermined"
    name = str(entry.get("name") or "")
    if "experimental" in name.lower():
        return "experimental"
    if "CUDA" in name:
        return "hardware_absent"
    # `installed: None` is a cloud deployment: never locally installed, and not
    # defective for it. `installed: False` is a local model without weights.
    if entry.get("installed") is None:
        return "cloud_unavailable_undetermined"
    if entry.get("installed") is False:
        return "weights_not_downloaded"
    return "installed_unavailable"


def build() -> dict:
    caps = _get(f"{OIDA}/capabilities")
    options = _get(f"{CENTRAL}/api/owner/listening/options")
    runtime = _get(f"{CENTRAL}/runtime.json")

    if (
        not isinstance(caps, dict)
        or not isinstance(caps.get("legacy_models"), list)
        or not all(isinstance(entry, dict) for entry in caps["legacy_models"])
    ):
        return {
            "contract": CONTRACT,
            "generated_at": datetime.now(UTC).isoformat(),
            "observed": False,
            "note": (
                "No running owner answered, so no cell could be observed. An "
                "unobserved matrix is not an empty one: nothing here says a model "
                "does or does not work."
            ),
        }

    entries = caps.get("legacy_models") or []
    deployments = caps.get("deployments") or []

    cells = []
    for entry in entries:
        blocker = classify(entry)
        cells.append(
            {
                "catalogue_id": entry.get("id"),
                "name": entry.get("name"),
                "capabilities": entry.get("capabilities") or [],
                # The six dimensions, kept apart (centaur/capability-state/v1).
                "catalogue": bool(entry.get("catalogued", True)),
                "provisioning": (
                    "installed"
                    if entry.get("installed")
                    else ("not_applicable" if entry.get("installed") is None else "not_installed")
                ),
                "runtime": "loaded" if entry.get("loaded") else "not_loaded",
                "qualification": entry.get("qualification_level") or "unqualified",
                "admission": "available" if entry.get("available") else "unavailable",
                # Never inferred. Only an operation receipt naming this exact
                # deployment can fill this in.
                "historical_use": "not_established_here",
                "blocker": blocker,
                "blocker_detail": BLOCKERS[blocker],
                "size_gb": entry.get("size_gb"),
            }
        )

    by_blocker: dict[str, int] = {}
    for cell in cells:
        by_blocker[cell["blocker"]] = by_blocker.get(cell["blocker"], 0) + 1

    runnable = [c for c in cells if c["blocker"] == "none"]

    return {
        "contract": CONTRACT,
        "generated_at": datetime.now(UTC).isoformat(),
        "observed": True,
        "observed_from": {
            "oida": OIDA,
            "central": CENTRAL,
            "workspace": ((runtime or {}).get("workspace") or {}).get("slug"),
            "generation": ((runtime or {}).get("workspace") or {}).get("generation"),
            "options_observed": options is not None,
            "runtime_observed": runtime is not None,
        },
        "totals": {
            "catalogued": len(cells),
            "advertised_available": len(runnable),
            "blocked": len(cells) - len(runnable),
            "by_blocker": dict(sorted(by_blocker.items())),
            # Oída's own distinction, preserved because it is the honest one.
            "owner_deployments": len(deployments),
        },
        "advertised_available": [c["name"] for c in runnable],
        "cells": cells,
        "route_surface": {
            "route_presets": len(options.get("route_presets") or [])
            if options is not None
            else None,
            "compound_routes": len(options.get("compound_routes") or [])
            if options is not None
            else None,
            "specialist_tasks": len(options.get("specialist_tasks") or [])
            if options is not None
            else None,
            "note": (
                "Negotiated from the owner at this moment, not a constant. A route "
                "count without a workspace and a date names no subject."
            ),
        },
        "what_this_does_not_say": [
            "That an advertised available entry has been run. Only a receipt establishes that.",
            "That a blocked entry is broken. Four different situations are "
            "distinguished, and three of them are provision tasks rather than "
            "defects.",
            "That `deployments: 0` means nothing works. It is Oída's distinction "
            "between a catalogue and a deployment, and it is worth keeping.",
        ],
    }


def _stable(matrix: dict) -> str:
    copy = json.loads(json.dumps(matrix))
    copy.pop("generated_at", None)
    copy.get("observed_from", {}).pop("generation", None)
    for cell in copy.get("cells", []):
        cell.pop("runtime", None)  # loaded-ness changes minute to minute
    return json.dumps(copy, indent=2, sort_keys=True, ensure_ascii=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.expanduser().resolve()
    if out.is_relative_to(REPO.resolve()):
        parser.error("owner observations must be written outside the repository")

    matrix = build()
    if not matrix.get("observed"):
        print(
            "Owner observation unavailable; existing matrix preserved; not checked", file=sys.stderr
        )
        return 2
    if args.check:
        if not out.is_file():
            print(f"{out} does not exist", file=sys.stderr)
            return 1
        if _stable(json.loads(out.read_text())) != _stable(matrix):
            print(f"{out.relative_to(REPO)} is out of date", file=sys.stderr)
            return 1
        print(f"{out.relative_to(REPO)} is current")
        return 0

    out.write_text(json.dumps(matrix, indent=2, ensure_ascii=False) + "\n")
    if matrix.get("observed"):
        t = matrix["totals"]
        print(
            f"{t['catalogued']} catalogued · {t['advertised_available']} advertised available · "
            f"{t['blocked']} blocked {t['by_blocker']}"
        )
        print(f"owner deployments: {t['owner_deployments']}")
    else:
        print("no owner answered; matrix written as unobserved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
