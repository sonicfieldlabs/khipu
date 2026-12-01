# M0 model-listening contracts

These are versioned **application** contracts, owned by Central's
`model_contracts.py`. Generated JSON Schema is the portable handoff to Oída in M1;
there is no new AKOÚŌ mode, Earworm record version or MASA term. M0 performs no
provider dispatch, settings migration, model loading, network discovery or billing.
Live routes still reject unknown request fields. M1 must explicitly admit these
contracts; schema availability must not be presented as runtime availability.

- `ModelSelection`: either legacy local `model_id` or a registered provider/model/
  deployment tuple. Supplying both is refused, even if they appear equivalent.
- `ListeningSequence`: one hash-bound excerpt, 1–8 ordered steps, declared call
  and monetary limits, and stop/skip failure policy. The source and excerpt hashes
  are distinct; sample indices refer to the source at the declared sample rate.
  No excerpt longer than 60 seconds. Repeated routes/models are permitted; step
  IDs are unique. Informed context may refer only to distinct earlier steps.
- `PassReceipt`: requested/actual selection, provider revision if known, source,
  excerpt and submitted rendition identity, transform disclosures, prompt hash,
  route/mode/context, timing, usage, cost, status and record reference. Unknown
  usage/cost stays null. Completed receipts require identity and output reference;
  a different actual model is refused under this strict-selection contract.
- `admit`: matches the host's registered deployment tuple and verifies every
  required route role and modality. This is structural admission only. Readiness,
  current consent, authoritative source bytes, budget reservations and credentials
  must be checked by Oída before dispatch in M1/M2.
- `bind_receipt`: verifies step, model, route, modality and excerpt attribution.
  Informed-context record resolution remains an owner check before dispatch and
  retention; referencing a prior step is not itself permission to disclose it.

Examples use a deliberately fictitious model and modality. They prove contract
shape only, not provider readiness. Actual route roles and modality IDs must come
from AKOÚŌ, deployment identities from Oída. The existing Earworm deployment
schema/registry remains the resource-admission authority; do not fork it here.

`legacy-schema-hashes.json` freezes the pre-M0 `Selection` and `Plan` schemas.
The live classes are unchanged, including snapshot payloads using those types.
There is no automatic migration or global assignment change. M3 must preserve the
old modality-list ordering/skipping rules when compiling old presets; new explicit
step lists may intentionally repeat a modality with another model.

The selected trial budget is $5 **shared across all runs/providers**, not $5 per
sequence. This reusable schema does not hardcode that session-specific ceiling.
M2 must enforce the lower of the per-sequence bound and remaining shared trial
reservation. Missing usage cannot release the reservation as if it cost zero.

Candidate IDs, official source links and documented limits are frozen for planning
in the parent integration plan's §3, checked 2026-09-12. They are not an installed
registry. M1 must admit exact deployment identities and record revisions returned
by providers; cloud model listings alone do not prove successful audio inference.

Acceptance: `tests/test_model_contracts.py` validates portable examples, generated
schema consistency, legacy schema preservation, ordered/informed context, four
passes, role/deployment mismatch, bounded excerpts, strict selection, unknown usage
and receipt attribution. The full Python suite is also run for regression coverage.
