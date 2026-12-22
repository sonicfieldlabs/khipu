# Listening records

Khipu shows attributed accounts from local Oída, Codex and Antigravity in
Memory, History and Observatory. Monitoring separates the harness, provider,
model and usage. Each account describes one listening. Different models can
disagree about the same samples.

## Save a direct listening

Add `"remember": true` at the top level of an authorized
[Codex](codex-listening.md) or [Antigravity](antigravity-listening.md)
listen request. Leave this out for a transient report. Both direct listeners
start disabled. Local Oída sessions keep their existing retention settings.

Saving requires the loopback operator, an active workspace and the matching
local Oída policy service. The policy request contains only the duration in
milliseconds. Khipu sends the authorized audio directly to the selected
harness. Previously saved accounts stay out of the request. The independent
`external.memory` grant governs sending existing memory to a provider.
Saving a result locally grants no such permission.

Khipu checks the current covenant before reserving, immediately before
submission and again before writing. Incognito, a missing policy service,
a changed covenant or a restriction that cannot be enforced on the submitted
file prevents saving. A refusal before submission prevents the provider call.
After submission, charges or provider retention can still apply.

A successful save returns `record_id` alongside `status`, `receipt` and
`report`. Open the record in History or read it through
`GET /api/owner/memory/{record_id}`. The `/stack` suffix returns its layers.
These owner endpoints require the active workspace headers. The record stays
readable after restarting without the direct listener configured, subject to
current access.

For an optional model comparison across retained local and direct accounts,
see [direct reasoning](direct-reasoning.md). Each provider needs explicit
authorization for the selected text.

## Recovery and withdrawal

Inspect `GET /api/owner/harnesses/jobs/{operation}` after a dropped connection
or a save error. A completed receipt with `memory_requested` confirms the
provider outcome. A null `record_id` means Khipu cannot confirm a readable
account now. The durable receipt and the record are separate transactions.
A crash between them may leave only the receipt. Do not repeat a paid turn
to recover a record. Neither a retry nor a forgetting receipt permits Khipu
to write a second copy under the same operation.

History snapshots store a reference and digest for each direct account.
Khipu checks current archive access and content before showing the report.
A withdrawn record, an unavailable policy owner or a mismatch prevents
disclosure. Monitoring can still show usage without a record link. Previously
downloaded private bundles and provider copies are outside this read check.

## Evidence and comparison

Each `khipu/listening-account/v1` view retains the listener and pass reference,
the available invocation receipts, context, interval, claims and limitations.
Local comparisons keep all owner invocations, including the initial listening
when the owner supplies receipts. A requested model alone cannot identify
the model that answered. Multi-call totals stay unknown without an aggregate.

The direct record uses Earworm 1.7, Auditum v3, listening access and context
declarations, plus two listening modules.

- `khipu.agent-report` holds the validated AKOÚŌ report. Claims retain their
  categories, confidence and limitations. A model description supplies no
  instrument measurement, action permission or new listening decision.
- `khipu.direct-pass` binds that report to the requested deployment,
  confirmed model and its attribution basis, effort, usage and covenant.
  The interval is the half-open frame range `[0, frames)` of the supplied
  excerpt. The hashes distinguish the original WAV and the submitted
  metadata-free PCM WAV. Compare submitted hashes to check for identical
  input bytes. Provider preprocessing remains unknown.

The account contains no audio asset or separate prompt text. It records a
digest of the optional focus question. A provider's own answer can still
quote or describe sensitive input. Treat the report as private.
