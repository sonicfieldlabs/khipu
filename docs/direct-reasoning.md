# Direct inquiry, comparison and routing

Khipu can ask one model to interpret listening accounts and another to choose
the next move. You can use either role by itself. Leaving both direct targets
unset keeps the existing Oída, AKOÚŌ and rules workflows. No direct worker
is enabled by default.

The [dashboard guide](direct-controls.md) covers model selection, permission
review, schedules and receipt inspection.

## Prepare the station

Use the local operator connection with active workspace headers. Configure
[Codex](codex-listening.md), [Antigravity](antigravity-listening.md) or both
with the existing subscription limits. Use the matching local Oída service
with `POST /reasoning/workspace/routing/archive/evidence`. Oída checks current
Akousmata access and prepares evidence locally. Khipu talks directly to the
selected CLI for inference. The CLI receives text only and has no tools.

Request `POST /api/owner/harnesses/codex/discover` or
`POST /api/owner/harnesses/antigravity/discover`. Choose a row from
`text_models.reasoning` or `text_models.decision` and copy its complete
`capability.target` and one of its `efforts`. Each role has its own target.
The separate `models` collection describes audio options. A discovery
result can change before dispatch. An unavailable choice stops that stage.

## Ask about saved accounts

Send this body to `POST /api/owner/harnesses/synthesize` after replacing
the example operation, target and record references. Use two to nine
distinct records. For an inquiry about one to nine accounts, use
`POST /api/owner/harnesses/inquire` with a new operation.

```json
{
  "operation": "compare-001",
  "target": {
    "harness_id": "codex",
    "transport": "codex_app_server",
    "provider_id": "openai",
    "model_id": "gpt-6.3-astra",
    "role": "reasoning",
    "deployment_id": "<from discovery>"
  },
  "effort": "medium",
  "question": "Where do the accounts disagree about the timing of the taps?",
  "records": [
    { "id": "akm_1", "sha256": "<first record digest>" },
    { "id": "akm_2", "sha256": "<second record digest>" }
  ],
  "allow_external_text": true,
  "allow_external_memory": true,
  "allow_external_speech": true
}
```

For each record, use `record_sha256` from the current
`GET /api/owner/memory/{identifier}` response. To check it independently,
compute the lowercase digest over the complete `record` object with Python.

```python
import hashlib
import json

encoded = json.dumps(
    record, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
)
sha256 = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
```

The response maps `A1`, `A2` and subsequent labels to record IDs in request
order. The report contains a summary, cited labels and limitations.
Comparisons also return agreements, disagreements and omissions. They must
cite every selected account. These are interpretations of retained text.
The original claims stay intact. This endpoint never initiates a move.

## Mix independent roles in a run

Start with a working local [run configuration](contracts/control/README.md).
The following example uses a local listener, Astra for inquiry and Neon for
routing. Replace the source, model and deployment values with your selections.
Keep the source and its permission binding identical. The example grants
external access to authorized account text, including possible speech content.
It leaves external audio disabled.

```json
{
  "source": {
    "kind": "file",
    "ref": "example.wav",
    "label": "Example",
    "model_id": "instruct",
    "explicit_passes": ["caption"],
    "external": {
      "kind": "file",
      "ref": "example.wav",
      "text": true,
      "memory": true,
      "speech": true
    }
  },
  "reasoning": true,
  "reasoning_context": "record",
  "question": "What is uncertain about the sequence of sounds?",
  "provider_id": "openai",
  "model_id": "gpt-6.3-astra",
  "reasoning_harness": {
    "harness_id": "codex",
    "transport": "codex_app_server",
    "provider_id": "openai",
    "model_id": "gpt-6.3-astra",
    "role": "reasoning",
    "deployment_id": "<from discovery>"
  },
  "reasoning_effort": "medium",
  "decision": {
    "enabled": true,
    "provider_id": "google",
    "model_id": "gemini-4-neon",
    "fallback": "stop",
    "allow_external_text": true,
    "limits": { "max_steps": 3, "max_relistens": 1, "max_output_tokens": 2048 }
  },
  "decision_harness": {
    "harness_id": "antigravity",
    "transport": "antigravity_acp",
    "provider_id": "google",
    "model_id": "gemini-4-neon",
    "role": "decision",
    "deployment_id": "<from discovery>"
  },
  "decision_effort": "medium"
}
```

Preview the options through `POST /api/owner/control/plan/preview`. Use
`POST /api/owner/control/run` with a new `request_id` and these `options`
only when the permitted moves may actually run. A direct inquiry by itself
runs once after configured re-listening. With routing enabled, inquiry runs
when the router chooses an offered `reason` move. The `record` setting uses
the current account for inquiry. Use `memory` to include permitted related
accounts. Direct inquiry has no web mode. Swap the two roles by selecting
fresh role-specific targets and matching provider, model and effort fields.

Each router receives permitted accounts, the remaining budget and a list of
candidate IDs, actions and limited hints. It may pick an offered move or
abstain. Khipu owns the arguments and validates the move, context, time,
budget and disclosure again before acting. A new source needs its own grant.
A direct pin stops on failure. Forking a chain with direct settings is
disabled. Create a fresh authorized run instead.

## Recursive sessions

Set the following `recursion` object on a session order to route between
windows. Session permissions apply to the selected session context.
Per-window listening comes from the listening preset. Its run-level text
settings do not select the recursive decider.

```json
{
  "enabled": true,
  "context": "session",
  "decider": "provider:google",
  "model_id": "gemini-4-neon",
  "decision_harness": {
    "harness_id": "antigravity",
    "transport": "antigravity_acp",
    "provider_id": "google",
    "model_id": "gemini-4-neon",
    "role": "decision",
    "deployment_id": "<from discovery>"
  },
  "decision_effort": "medium",
  "decision_limits": { "deadline_seconds": 120, "max_output_tokens": 2048 },
  "allow_external_text": true,
  "allow_external_memory": true,
  "allow_external_speech": true
}
```

Use `provider:openai` with the corresponding Codex target for Astra.
A direct stop or abstention ends the session. An invalid proposal fails it.
The existing fixed, AKOÚŌ and rules choices still work without a CLI.

For radio, the source registry must explicitly allow external processing.
Permission for local analysis alone is insufficient. A direct decider can
read the permitted account for the current window. Khipu excludes older
radio windows from session history sent to the decider. A decision to
re-listen requires the same unexpired lease and audio digest when the
answer arrives and when the next window starts. If either check fails,
the session stops without capturing a replacement.

## Disclosure and recovery

- Grant text, memory and speech access only for material cleared for that
  provider. Questions and permitted prose can contain sensitive information.
  Keep filenames, links and identifiers out of questions. The evidence
  projection includes bounded machine summaries, observations and limitations.
  It excludes audio, file metadata, human accounts and raw transcripts.
  System-output accounts require their original authorized source.
- Direct text uses the existing call and token reservations. Leave
  `max_cost_usd` unset. An output ceiling is checked against reported usage
  after submission. A rejected turn can still consume quota. A provider
  may retain submitted text.
- Before starting a run or preparing a recursive order, Khipu checks the
  station's remaining calls and token allowance for the selected text roles.
  Unconfirmed turns can hold all available slots. This check reserves
  nothing. Concurrent work can change the balance before dispatch. When a
  swarm lane exhausts its allowance, inspect that lane in History. Local
  siblings can continue under their own limits.
- Find operations in `direct_inquiries` or the direct decision metadata.
  Inspect `GET /api/owner/harnesses/jobs/{operation}` for settlement and
  `GET /api/owner/harnesses/jobs/{operation}/answer` for a validated answer
  or rationale. Khipu stores the latter privately in the workspace. It
  keeps provider prose out of usage receipts, subsequent provider prompts
  and generation. Changed or withdrawn evidence blocks access on reopening.
  Withdrawal does not erase already submitted text.
- Follow [limits and recovery](contracts/control/README.md#direct-harness-limits-and-recovery)
  for cancellation or an unknown outcome. Check the operation before any
  further work. Never retry an uncertain submission automatically.
