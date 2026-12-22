# Direct Gemini listening through Antigravity

A local operator can send one authorized WAV to a fresh Antigravity CLI
session through ACP. Khipu returns an AKOÚŌ agent report and an execution
receipt. This path bypasses Oída for discovery and inference. The station
keeps using Oída for ordinary runs, saved programs and automatic work.
Neither opening Models nor starting an offline station contacts Google.

A direct report is transient by default. Add `"remember": true` to the
listen request for a [private listening record](listening-records.md).
The usage ledger keeps the execution receipt without audio or report text.
Saving an account does not start re-listening.
See [direct reasoning](direct-reasoning.md) for text-only questions, comparisons
and routing with separate permissions.
An external provider may retain its own copy. Use only material cleared for that provider.

## Operator setup

The adapter starts disabled. It targets macOS and the native Antigravity
CLI **1.6.2**. The operator must already have a file-based Google AI
subscription login. Khipu accepts the Plus, Pro and Ultra plan names.
The live qualification used Ultra. API keys, pay-as-you-go accounts and
interactive login are outside this adapter. Review any credit or overage
settings in your Google account before enabling the adapter.

Use the private directory `trial_root/khipu-harnesses/` outside the checkout
and served files. Use mode 0700 and operator-owned configuration files with
mode 0600. Create `antigravity.json` with the actual active workspace ID,
resolved local paths and the trusted executable's SHA-256. The workspace
must be active, unarchived and free of an Eval preset.

```json
{
  "workspace_id": "ws_0123456789abcdef01234567",
  "executable": "<absolute path to the agy binary>",
  "sha256": "<64 lowercase hexadecimal digits>",
  "auth_file": "<absolute path to the CLI's private antigravity-oauth-token file>",
  "tokens_per_turn": 64000
}
```

Add a separate `google` entry to `limits.json` in the same directory. Keep
existing entries, including `openai` when using [Codex](codex-listening.md).
The limits below admit at most two turns totaling 20 seconds.

```json
{
  "google": {
    "billing": "subscription",
    "calls": 2,
    "audio_ms": 20000,
    "tokens": 128000,
    "concurrency": 1,
    "deadline_seconds": 120
  }
}
```

Restart Khipu after registering or replacing the file. Removing
`antigravity.json` revokes admission and signals active work to stop.
Restart to clear its registration. Preserve the ledger across changes.

## Discover and listen

Use the loopback owner origin and current `X-Khipu-Workspace` and
`X-Khipu-Generation` headers. Both POSTs require operator access and
an open transport. Agent-attributed calls are refused.

1. Send `POST /api/owner/harnesses/antigravity/discover` without audio.
   Khipu checks the executable, audio prompt capability and signed-in session.
   Each row contains a `capability.target` and its own `efforts` array.
   Only the active selection exposes a default effort. A null default
   requires an explicit choice. The current adapter recognizes standalone
   Neon, Carbon, Helium and Hydrogen when advertised. Orchestrators and
   non-Gemini models are excluded. ACP advertises audio for the server.
   A row with `qualification: "advertised"` and `verified: false` is not
   evidence that the selected model has processed audio.
2. Copy the whole target and choose an effort from that row. Create a unique
   operation ID. Send the following structure to
   `POST /api/owner/harnesses/antigravity/listen`. Hash the original WAV,
   including any metadata. An optional `focus_question` also requires
   `external.text: true`. No source paths, URLs or previous accounts are
   accepted. The explicit speech grant is required even for synthetic clips.

```json
{
  "operation": "gemini-audition-001",
  "target": {
    "harness_id": "antigravity",
    "transport": "antigravity_acp",
    "provider_id": "google",
    "role": "listening",
    "model_id": "gemini-4-neon",
    "deployment_id": "<copy from discovery>"
  },
  "effort": "medium",
  "allow_external_audio": true,
  "external": {
    "kind": "file",
    "ref": "sha256:<lowercase hex digest of the original WAV>",
    "speech": true
  },
  "wav_base64": "<base64 WAV bytes without a data URL prefix>"
}
```

Khipu accepts mono or stereo signed 16-bit PCM at 8–48 kHz, up to 60
seconds and 12,000,000 bytes. It rounds the decoded duration up to whole
milliseconds, repacks just the samples and sends one native
[ACP audio block](https://agentclientprotocol.com/protocol/v1/content)
with MIME type `audio/wav`. Both decoded and base64 sizes fit within
[Google's attachment limits](https://antigravity.google/docs/ide/extensions/acp/).
No transcript, metadata tags or answer key accompany the fixed instructions.

## Evidence and accounting

The deployment pin binds the executable digest, login file revision and
subscription tier. Khipu rechecks the catalog in a new session and requires
confirmation of both model and thinking level before sending audio. The
receipt attributes the model to ACP session configuration. ACP does not
independently attest the backend weights or the provider's internal routing.
A conflicting selection, tool event or unrelated session update stops processing.

Khipu joins one assistant message and validates the JSON locally. Only a
confirmed `end_turn` with a valid report and no budget violation can produce
an accepted account. The model supplies qualitative claims and limitations.
Khipu supplies identity, frame counts and both original and submitted hashes.
The result has no measurement or action authority.

Use [limits and recovery](contracts/control/README.md#direct-harness-limits-and-recovery)
to inspect usage, cancel a job or investigate a held reservation. ACP
`session/cancel` is a notification. A missing terminal response holds the
concurrency slot and full reservation. Khipu never retries the prompt.
It reads turn token counters, ignores context occupancy and holds the token
reservation if counters are missing. The subscription token budget governs
admission. It cannot cap generation inside Google. An overrun is recorded in
full and the report withheld. Include Antigravity's own instructions and
reasoning overhead when planning trials. Token counts from different
harnesses are not interchangeable measures of price or listening quality.

## Isolation and retention

Each request starts one sandboxed `agy acp` process with an empty working
directory, a fresh private home and no inherited environment, project,
hooks, plugins or MCP servers. The original login file is read-only.
The [CLI permission policy](https://antigravity.google/docs/permissions/?tab=cli)
uses strict review plus deny rules for files, commands, URLs and MCP.
Khipu advertises no client tools and refuses server requests. The macOS
sandbox prevents subprocesses and project access. The embedded server
can bind loopback. Its only outbound connection is a local TLS tunnel
restricted to Google's OAuth and [Antigravity service endpoints](https://antigravity.google/docs/business/networking/).

The CLI can create local conversation databases, media, logs and refreshed
login state. Khipu requires an empty session list, starts a new session,
requests close after a confirmed result and removes the temporary home on
exit, cancellation and handled failures. A machine crash or forced termination
of Khipu itself can leave private temporary files. Session closure cannot
guarantee provider deletion. Do not use this path for material that must
stay offline.
