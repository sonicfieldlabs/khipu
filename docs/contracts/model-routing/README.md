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

`RunRoleSelections` is the shape a run carries for all four roles; `decision`
is deliberately separate from `reasoning`, and `enabled: null` on a role means
"inherits the run default", never "on". `DecisionSettings.enabled` defaults to
`false`: legacy disabled reasoning must not unexpectedly enable autonomous
routing, and legacy enabled situated configurations keep their own
compatibility path.

## Fine-tuned reasoner provenance

`fine-tune-provenance.schema.json` fixes — in advance of any training — the
provenance a future audio-grounded fine-tuned reasoner must carry: domain,
artifact version, base checkpoint, the hash of a consented, attributed
training-data manifest, and a held-out evaluation identity pointing at a
retained qualification record. The dataset itself (consent-scoped, held-out
inquiries) is a separate later deliverable; no fine-tuned model exists and no
training claim is made anywhere.
