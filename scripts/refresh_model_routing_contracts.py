"""Regenerate model-routing schema and canonical fixtures from their Python contracts."""

import argparse
import json
from pathlib import Path

from khipu.model_contracts import (
    DecisionContext,
    DecisionProposal,
    DecisionSettings,
    RunRoleSelections,
)

MODELS = {
    "decision-context": DecisionContext,
    "decision-proposal": DecisionProposal,
    "decision-settings": DecisionSettings,
    "role-selections": RunRoleSelections,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", choices=list(MODELS))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / "docs/contracts/model-routing"
    for name in args.names or MODELS:
        model = MODELS[name]
        value = model.model_validate_json((root / f"{name}.example.json").read_text())
        (root / f"{name}.canonical.json").write_text(
            json.dumps(value.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        )
        (root / f"{name}.schema.json").write_text(
            json.dumps(model.model_json_schema(), indent=2) + "\n"
        )
        print(name)


if __name__ == "__main__":
    main()
