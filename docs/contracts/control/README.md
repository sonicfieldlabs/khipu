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

## Optional harness pins

The [model catalog](../model-routing/README.md#harness-identity-and-availability)
describes the connection and the evidence available for each role.
The three optional fields are `source.harness` for listening,
`reasoning_harness` for reasoning and `decision_harness` for routing.
Each pin names the harness, transport, role, provider, model and deployment.
Omitting all three preserves the existing serialized options and analysis
digests. No saved data needs migration.

For a local listening, copy the complete `harness.target` from an available
registered Oída deployment. This example uses illustrative IDs.

```json
{
  "source": {
    "kind": "file",
    "ref": "fixture.wav",
    "label": "Synthetic example",
    "explicit_passes": ["caption"],
    "harness": {
      "harness_id": "oida",
      "transport": "oida_http",
      "role": "listening",
      "provider_id": "oida_moss",
      "model_id": "example/4B-Instruct",
      "deployment_id": "dep-instruct"
    }
  }
}
```

Khipu derives the Oída `audio_model` selector from this pin. A supplied selector
must agree and a legacy `model_id` cannot be combined with a pin. Execution
requires an unambiguous, available local deployment with confirmed audio
input and the required operations. Preview and start check configured
comparative steps, including inherited explicit passes. The owner catalog
is checked again at dispatch. A named profile retains its owner-managed route
mapping. DSP-only listening needs no pin.

A reasoning or decision pin requires its stage to be enabled with the same
provider and model. A pinned decision must stop on failure. Presets and programs
can store these choices independently. These workflows still require a connected
record-producing listener. Direct auditions through
[Codex](../../codex-listening.md) and [Antigravity](../../antigravity-listening.md)
have separate one-window endpoints. A top-level `remember` boolean defaults
to false. See [listening records](../../listening-records.md) for the local
policy gate, record identity and recovery.

For [direct text](../../direct-reasoning.md), pair each role's target with
its own `reasoning_effort` or `decision_effort` from discovery. A decision
also requires `decision.allow_external_text`. Both roles require text, speech
and memory grants on the source. Oída's own text providers continue to use
their existing selectors without a deployment pin. Preview checks local
configuration and permissions. The worker verifies the live selection at
dispatch. A pin never grants permission or changes a provider setting.

## External processing

Khipu checks each source and comparative pass before capture and again at
dispatch. The source starts with all grants off. The legacy top-level
`allow_external_audio` remains readable and grants nothing. The following
fragment belongs inside `source` for a file whose audio and potential voices
may be processed externally.

```json
{
  "kind": "file",
  "ref": "fixture.wav",
  "allow_external_audio": true,
  "external": {
    "kind": "file",
    "ref": "fixture.wav",
    "speech": true,
    "text": false,
    "memory": false,
    "web": false
  }
}
```

| Operation | Required permissions |
| --- | --- |
| Hosted audio | Source audio and speech, explicit deployment and an enabled owner budget |
| Focus question or active Oída listening identity | Text in addition to the audio grants |
| Informed comparison or retained context | Text and memory in addition to the audio grants |
| External reasoning | Text and speech, plus memory when retained accounts are included |
| External decision, including provider fallback | Text, speech, memory and the decision stage's own `allow_external_text` |
| Web context | Web and text, even with a local reasoner |

Only the local operator can grant access. An ordinary draft does not preserve
these permissions. Explicitly saved run options can include them. Internal
resolution of the same source or its retained excerpt preserves the binding.
Switching source invalidates it. A radio source also needs admission and
`rights.uses.external_processing = "allowed"` in the source registry.
Unchecked stations and cosmic signals cannot be sent to external providers.
Provider credentials, covenants and budgets remain independent constraints.

An external session decider requires a specific `model_id` and explicit
`allow_external_text`, `allow_external_speech` and `allow_external_memory`
in `recursion`. A local fallback receives no external grant. Agents cannot
supply these permissions through an order or an approval field.

## Direct harness limits and recovery

Direct listening starts disabled. The operator can configure
[Codex](../../codex-listening.md) and [Antigravity](../../antigravity-listening.md)
independently, each for a single workspace. The HTTP contract accepts no executable, login or worker registration. A private operator policy at
`trial_root/khipu-harnesses/limits.json` can constrain a registered worker.
This example illustrates the units and does not activate a worker.

```json
{
  "openai": {
    "billing": "subscription",
    "calls": 3,
    "audio_ms": 30000,
    "concurrency": 1,
    "deadline_seconds": 90,
    "tokens": 6000
  }
}
```

Limits apply across workspaces. Calls, audio duration and tokens accumulate
for the life of the ledger. The deadline applies per call. Changing billing
mode does not release outstanding capacity. Metered execution also requires a
`cost_microusd` ceiling and a verified per-call bound in millionths of a US
dollar. A subscription has no dollar fields with numeric values. Usage
separates reported quantities from reservations held against a limit. Oída
keeps its own API trial ledger and can additionally cap `calls`,
`audio_seconds`, `concurrency` and `output_tokens` per provider under
`provider_limits` in its budget configuration.

The local operator can inspect `GET /api/owner/harnesses/usage`, check one
operation at `GET /api/owner/harnesses/jobs/{operation}` and request
`POST /api/owner/harnesses/jobs/{operation}/cancel`. Usage spans the operator's
workspaces. The response includes `allowances` for current registrations
and up to 100 recent `jobs` in the active workspace. The remaining counts
describe station limits. Provider quotas can differ. A missing balance means
the configured limits are unavailable. Reading usage never requests model
discovery. Only the originating workspace can read a job receipt or cancel it.
A stop before submission
releases capacity. A confirmed late result is discarded and its usage counted.
An interrupted submission without a confirmed response becomes
`unknown_remote_outcome` and holds its reservation and concurrency slot.
Recovery skips live senders. Only a trusted adapter with a confirmed outcome
may reconcile a hold. An operation ID can never be replayed automatically.
The ledger stores deployment identities, accounting, status and confirmed
execution receipts. It excludes prompts, audio, source paths and report text.

Direct workers require the macOS process sandbox, use fresh private
directories, bounded pipes and deadlines, and deny project access and child
processes. Local protocol workers have no network. Codex and Antigravity each use a
separate loopback relay restricted to that service's hosts. Unsupported
systems refuse direct execution. Local Oída listening remains independent.
