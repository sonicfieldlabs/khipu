# Model-listening contracts

Versioned **application** contracts, owned by Khipu's `model_contracts.py`. The generated JSON
Schema is what Oída receives; there is no new AKOÚŌ mode, Earworm record version or MASA term.
These contracts perform no provider dispatch, settings migration, model loading, network discovery
or billing. Live routes still reject unknown request fields, and a schema being available is not a
runtime being available.

- `ModelSelection`: either a legacy local `model_id` or a registered provider/model/deployment
  tuple. Supplying both is refused, even if they appear equivalent.
- `ListeningSequence`: one hash-bound excerpt, 1–8 ordered steps, declared call and monetary
  limits, and a stop/skip failure policy. The source and excerpt hashes are distinct; sample
  indices refer to the source at the declared sample rate. No excerpt is longer than 60 seconds.
  Repeated routes and models are permitted; step IDs are unique. Informed context may refer only
  to distinct earlier steps.
- `PassReceipt`: requested and actual selection, provider revision if known, source, excerpt and
  submitted rendition identity, transform disclosures, prompt hash, route, mode and context,
  timing, usage, cost, status and record reference. Unknown usage or cost stays null. A completed
  receipt requires identity and an output reference; a different actual model is refused under
  this strict-selection contract.
- `admit`: matches the host's registered deployment tuple and verifies every required route role
  and modality. This is structural admission only. Readiness, current consent, authoritative
  source bytes, budget reservations and credentials are checked by Oída before dispatch.
- `bind_receipt`: verifies step, model, route, modality and excerpt attribution. Resolving an
  informed context's records remains an owner check before dispatch and retention; referencing a
  prior step is not itself permission to disclose it.

The examples use a deliberately fictitious model and modality. They prove the contract's shape
only, not a provider's readiness. Route roles and modality IDs come from AKOÚŌ, deployment
identities from Oída. Earworm's deployment schema and registry remain the resource-admission
authority.

`legacy-schema-hashes.json` freezes the earlier `Selection` and `Plan` schemas. The live classes
are unchanged, including snapshot payloads that use those types. There is no automatic migration
or global assignment change; old presets keep their modality-list ordering and skipping rules,
while new explicit step lists may repeat a modality with another model.

A trial budget is shared across all runs and providers, not set per sequence: the enforced bound
is the lower of the sequence's own limit and what remains of the shared reservation. Missing usage
never releases a reservation as if it cost zero. Cloud model listings alone do not prove that a
model can listen to audio; exact deployment identities and the revisions providers return are
admitted one by one.

`tests/test_model_contracts.py` checks the portable examples, the generated schemas, the legacy
schemas, ordered and informed context, role and deployment mismatches, bounded excerpts, strict
selection, unknown usage and receipt attribution.
