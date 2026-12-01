"""I-3: the RunOptions schema the frontend is tested against is Pydantic's own."""

import json
from pathlib import Path

from khipu.control import RunOptions

SCHEMA = Path(__file__).resolve().parents[1] / "docs/contracts/control/RunOptions.schema.json"


def test_run_options_schema_is_generated_from_the_validator():
    # Regenerate with docs/contracts/control/README.md's command when RunOptions changes.
    assert json.loads(SCHEMA.read_text()) == RunOptions.model_json_schema()


def test_the_schema_forbids_unknown_keys_like_the_validator():
    schema = json.loads(SCHEMA.read_text())
    assert schema["additionalProperties"] is False
    assert schema["$defs"]["DecisionSettings"]["additionalProperties"] is False
