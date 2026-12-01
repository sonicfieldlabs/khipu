# Control contracts (I-3, 29 September 2026)

`RunOptions.schema.json` is the JSON Schema Pydantic generates for `khipu.control.RunOptions`, the
body of `/api/owner/control/plan/preview` and `/api/owner/control/run` (`options`).

- `tests/test_run_options_contract.py` fails when the file no longer equals the validator's schema.
- `tests/runOptionsContract.test.ts` holds the frontend's default options, and a Quick Setup
  hydrated from Oída's routing payload, to this schema. That is the check K-01 lacked.

Regenerate it after changing `RunOptions`:

```
env -u VIRTUAL_ENV uv run --no-sync python -c "from khipu.control import RunOptions; import json, pathlib; pathlib.Path('docs/contracts/control/RunOptions.schema.json').write_text(json.dumps(RunOptions.model_json_schema(), indent=2, sort_keys=True) + '\n')"
```
