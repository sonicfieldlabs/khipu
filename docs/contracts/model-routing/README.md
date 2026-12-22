# Model-routing contracts

Versioned contracts for the four independent role selections (listening,
reasoning, sounding, decision), the specialist task+deployment selection, and
the bounded decision-routing pipeline (`DecisionSettings` → `DecisionContext`
→ `DecisionProposal`). Schemas, example fixtures and validators define the
maintained contract.

Each contract has three files:

- `<name>.schema.json` — the Pydantic-generated JSON Schema (the test
  `test_schemas_are_generated_from_validators` pattern extended to these).
- `<name>.example.json` — a portable fixture shared by the Python and
  TypeScript suites.
- `<name>.canonical.json` — the canonical serialization of that exact fixture:
  the validated model serialized with sorted keys and no whitespace
  (`json.dumps(model_dump(mode="json"), sort_keys=True, separators=(",", ":"))`).
  The Python test re-validates the example and asserts the canonical dump
  matches byte for byte; the TypeScript test parses the example and
  re-serializes it the same way and must produce the same bytes. That is the
  parity check.

`RunRoleSelections` is the reference contract for the four roles. The live
request uses [RunOptions](../control/README.md). Decision routing and reasoning
are independently enabled. In the reference contract, `enabled: null` inherits
the run default. `DecisionSettings.enabled` defaults to `false`.

## Harness identity and availability

`GET /api/owner/models` adds a `harnesses` list to the existing version 1
model federation response. A harness is the connection Khipu will use to reach
a model. A provider can appear through more than one connection.

| Harness ID | Transport | Current behavior |
| --- | --- | --- |
| `oida` | `oida_http` | Uses the configured Oída owner and its existing admission checks |
| `codex` | `codex_app_server` | [One-window audio](../../codex-listening.md) when explicitly configured |
| `antigravity` | `antigravity_acp` | [One-window Gemini audio](../../antigravity-listening.md) when explicitly configured |

`enabled` reports registration and configuration. Oída's `available` reports
whether its listening catalog answered. The direct entries have
`available: null`. Reading the federation never launches a CLI. The operator can
request fresh catalogs with `POST /api/owner/harnesses/codex/discover`
or `POST /api/owner/harnesses/antigravity/discover`. The existing Oída
provider catalogs still have their own probes. For
example, a row for Oída's Codex provider belongs to `oida_http` and cannot
enable `codex_app_server`.

Direct discovery separates audio `models` from `text_models.reasoning`
and `text_models.decision`. Select the complete `capability.target` and
an advertised effort for each [direct text role](../../direct-reasoning.md).
Text availability alone gives no evidence of audio support.

Listening, reasoning and decision rows may include a `harness` object. Inspect
`provider_available`, `authenticated`, `audio_input`, `text_input`,
`locality`, `operations`, `qualification` and `verified` independently.
Unknown facts stay null, with `unknown` for locality. The operation list
describes supported roles such as transcription. The qualification label
and verification flag retain the owner's scope. For example,
`local_runtime_detected` says nothing about listening accuracy. A catalog
read supplies no evidence that a model ran on a particular recording.

An exact listening pin comes from the row's `harness.target`. The configured
MOSS profiles `instruct` and `thinking` resolve at the owner and therefore
have null targets. They remain usable through their existing selectors.
For an exact pin select a registered deployment row. Inspect the actual
pass receipts for execution evidence. A digest identifying a request
cannot establish that the requested model heard it.

## Fine-tuned reasoner provenance

`fine-tune-provenance.schema.json` fixes — in advance of any training — the
provenance a future audio-grounded fine-tuned reasoner must carry: domain,
artifact version, base checkpoint, the hash of a consented, attributed
training-data manifest, and a held-out evaluation identity pointing at a
retained qualification record. The dataset itself (consent-scoped, held-out
inquiries) is a separate later deliverable; no fine-tuned model exists and no
training claim is made anywhere.
