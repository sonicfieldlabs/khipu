# Direct Codex listening

Khipu can submit one authorized WAV to a fresh Codex App Server and return an
AKOÚŌ structured agent report. This is an operator-only research endpoint.
It bypasses Oída for discovery, audio processing and inference. The Khipu owner
application still provides workspace and transport admission. Ordinary runs,
presets, scheduled work and the dashboard keep their existing Oída behavior.

A direct report is transient by default. Add `"remember": true` to the
listen request for a [private listening record](listening-records.md).
The usage ledger keeps the execution receipt without audio or report text.
Saving an account does not start re-listening.
See [direct reasoning](direct-reasoning.md) for text-only questions, comparisons
and routing with separate permissions.
Prepare an excerpt you have authority to send. Khipu accepts no file path,
source URL, radio reference, memory link or arbitrary prompt template here.

## Configure one workspace

The default installation does nothing on startup with Codex. To register the
adapter on macOS, use the station's private `trial_root/khipu-harnesses/`
directory, outside the checkout and served files. Use directory mode 0700.
The selected active workspace must have no Eval preset. Use its actual ID
from Khipu's workspace response. Create a mode 0600 `codex.json` owned by
the operator, with placeholders replaced.

```json
{
  "workspace_id": "ws_0123456789abcdef01234567",
  "executable": "<resolved absolute path to the standalone codex binary>",
  "sha256": "<64 lowercase hexadecimal digits for that executable>",
  "auth_file": "<resolved absolute path to the existing Codex auth.json>",
  "tokens_per_turn": 16000
}
```

Use the native Codex 0.179.0 binary. Resolve any symlinks before computing
the digest. The separate, private, operator-owned login file must already
contain a working ChatGPT sign-in. Codex reads it directly through a read-only
sandbox grant. Khipu does not import credentials or start a login. If renewal
is needed, use the normal Codex sign-in outside Khipu and rediscover models.

Add an `openai` entry to the same directory's `limits.json`, preserving any
other providers. These example limits permit two ten-second calls.

```json
{
  "openai": {
    "billing": "subscription",
    "calls": 2,
    "audio_ms": 20000,
    "tokens": 32000,
    "concurrency": 1,
    "deadline_seconds": 90
  }
}
```

Restart Khipu after registering or replacing a configuration. Removing
`codex.json` blocks further submissions and requests cancellation of active
work. Restart to clear registration. Keep the ledger intact. Merely opening
the Models page does not launch Codex or establish account availability.

## Discover and submit

Use the local operator origin with the current `X-Khipu-Workspace` and
`X-Khipu-Generation` headers on both POSTs. Khipu refuses agent-attributed,
remote, stale and transport-held submissions.

1. Send `POST /api/owner/harnesses/codex/discover`. The server checks the
   signed-in account and pages through the visible model catalog. It returns
   audio-and-text models with `capability.target`, `efforts` and `default_effort`.
   The deployment ID binds the executable, account and login-file revision.
   Discovery never sends audio and never starts an inference turn.
2. Choose a row and an advertised effort. Generate a unique operation ID
   before sending the request. Use the digest of the complete WAV bytes,
   including any metadata, for the source-specific grant. A permitted
   optional `focus_question` also requires `external.text: true`.
3. Send the JSON object below to `POST /api/owner/harnesses/codex/listen`.
   Replace the example target with the complete discovered target. Reusing a
   previous ID, changing the clip without a fresh matching grant or selecting
   an unavailable model or effort stops the request.

```json
{
  "operation": "audition-001",
  "target": {
    "harness_id": "codex",
    "transport": "codex_app_server",
    "provider_id": "openai",
    "role": "listening",
    "model_id": "gpt-6.3-astra",
    "deployment_id": "<copy from discovery>"
  },
  "effort": "medium",
  "allow_external_audio": true,
  "external": {
    "kind": "file",
    "ref": "sha256:<lowercase hex digest of the WAV>",
    "speech": true
  },
  "wav_base64": "<base64 WAV bytes without a data URL prefix>"
}
```

The WAV must contain 16-bit integer PCM, one or two channels, 8–48 kHz,
at most 60 seconds and at most 12,000,000 bytes. The server computes
duration from decoded frames, rounding up to whole milliseconds for admission.
It repacks only PCM frames in a clean WAV at the same rate and channel count.
It transmits a native inline audio item and a fixed instruction plus the
permitted question. No path, metadata tags or prior conversation is attached.

## Interpret a result

The success response contains `status`, `report` and `receipt`. Khipu builds
the report's identity, evidence links and scope and validates it against
`akouo/agent-report/v0.1`. Its claims are informational model accounts.
Digital measurements must come from a separate measurement pipeline.

The receipt includes source and submitted hashes, frames, sample format,
requested deployment, effort, effective model, reroutes, thread and turn
identifiers, completion, error and usage. The effective model is the model
confirmed at thread start plus any App Server reroute notifications.
This is protocol attribution. The App Server does not separately attest
the backend weights. A reported reroute invalidates the listening result,
even if the service subsequently returns to the requested model.

Use `GET /api/owner/harnesses/jobs/{operation}` to inspect settlement and
`POST /api/owner/harnesses/jobs/{operation}/cancel` to stop. A terminal failed,
interrupted, rerouted or malformed turn produces no accepted report. An
unconfirmed submission retains its full reservation and concurrency slot.
Do not submit the same work under a fresh ID after a lost connection.
[Limits and recovery](contracts/control/README.md#direct-harness-limits-and-recovery)
describe the shared ledger and cancellation semantics.

The token reservation is an admission budget. App Server does not expose a
hard per-turn generation ceiling on this path. If actual usage exceeds the
reservation, Khipu records the full usage and withholds the report. Missing
counters hold the reservation. Subscription tokens are never priced as API
charges. Khipu sends a single turn-start request and never retries a lost
turn. The provider's internal transport is outside Khipu's accounting.

## Isolation and scope

Each call uses a new macOS sandbox, private temporary home, stripped
environment and bounded stdio. The process cannot fork or read project files.
Its only permitted outbound socket leads to a loopback relay that accepts
CONNECT for `chatgpt.com:443` only. TLS terminates at Codex and ChatGPT.
The adapter requires an ephemeral thread, empty environments, no inherited
instructions and confirmed isolated dynamic tools with an empty tool list.
It refuses approval requests, unexpected tools and ambiguous responses.
An ephemeral thread controls local persistence. The provider's own retention
terms still apply.

The adapter targets the [App Server protocol](https://learn.chatgpt.com/docs/app-server)
and the [0.179.0 native audio input types](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/app-server-protocol/src/protocol/v2/turn.rs).
The isolated thread feature is experimental. Recheck the generated protocol
and rerun the isolated qualification before supporting another binary version.
