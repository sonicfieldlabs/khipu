import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
import type { DecisionSettings, Options } from "../web/src/khipuSettings.ts";
import {
  decisionSettings,
  initial,
  initialDecision,
} from "../web/src/khipuSettings.ts";
import type { FederatedModelRow, ModelFederation } from "../web/src/catalog.ts";

const ROUTING = new URL("../docs/contracts/model-routing/", import.meta.url);
const read = (name: string) => readFileSync(new URL(name, ROUTING), "utf8");

/** Sorted-key, whitespace-free serialization — the TS half of the parity check. */
function canonicalize(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalize).join(",")}]`;
  if (value && typeof value === "object") {
    const keys = Object.keys(value).sort();
    return `{${keys.map((key) => `${JSON.stringify(key)}:${canonicalize((value as Record<string, unknown>)[key])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

test("decision-settings round-trips to the canonical Python bytes", () => {
  const example = JSON.parse(
    read("decision-settings.example.json"),
  ) as DecisionSettings;
  const canonical = read("decision-settings.canonical.json");
  assert.equal(canonicalize(example), canonical.trim());
  assert.equal(example.contract, "telar/decision-routing/settings/v1");
  assert.equal(example.allow_external_text, false);
});

test("role-selections round-trips and keeps the four roles independent", () => {
  const example = JSON.parse(read("role-selections.example.json")) as {
    listening: { role: string; provider_id: string | null };
    reasoning: {
      role: string;
      provider_id: string | null;
      enabled: boolean | null;
    };
    sounding: { role: string };
    decision: {
      role: string;
      provider_id: string | null;
      enabled: boolean | null;
    };
    specialists: { task: string; deployment: unknown }[];
  };
  const canonical = read("role-selections.canonical.json");
  assert.equal(canonicalize(example), canonical.trim());
  // Changing reasoning must not imply changing decision: separate fields.
  const changed = JSON.parse(read("role-selections.example.json"));
  changed.reasoning.provider_id = "claude";
  assert.equal(changed.decision.provider_id, "rules");
  assert.equal(example.reasoning.provider_id, "google");
  for (const role of [
    "listening",
    "reasoning",
    "sounding",
    "decision",
  ] as const) {
    assert.equal(example[role].role, role);
  }
  assert.equal(example.reasoning.enabled, true);
  assert.equal(example.specialists[0].deployment, null);
});

test("decision-context and decision-proposal round-trip to canonical bytes", () => {
  const context = JSON.parse(read("decision-context.example.json"));
  assert.equal(
    canonicalize(context),
    read("decision-context.canonical.json").trim(),
  );
  assert.equal(context.contract, "telar/decision-routing/context/v1");
  assert.ok(context.source_sha256.length === 64);
  const proposal = JSON.parse(read("decision-proposal.example.json"));
  assert.equal(
    canonicalize(proposal),
    read("decision-proposal.canonical.json").trim(),
  );
  for (const value of Object.values(proposal.probabilities ?? {})) {
    assert.ok(typeof value === "number");
    assert.ok(value >= 0 && value <= 1);
  }
});

test("shared run options carry the decision selection off by default", () => {
  assert.equal(initial.decision.contract, "telar/decision-routing/settings/v1");
  assert.equal(initial.decision.enabled, false);
  assert.deepEqual(initial.decision.limits, initialDecision.limits);
  // Reasoning stays separate: the defaults differ and one can be on alone.
  assert.equal(initial.reasoning, false);
  assert.notEqual(initial.decision.provider_id, initial.provider_id);
  const merged: Options = { ...initial, ...({} as Partial<Options>) };
  assert.equal(merged.decision.enabled, false);
});

test("federated rows carry truthful availability", () => {
  const example = {
    contract: "telar/model-federation/v1",
    observed_at: "2026-09-20T23:00:00+00:00",
    sources: { oida: "ok", akousmata: "ok" },
    rows: [
      {
        owner: "oida",
        roles: ["listening"],
        id: "instruct",
        label: "MOSS 4B Instruct",
        kind: "model",
        available: true,
        catalog_status: "ok",
      },
      {
        owner: "akousmata",
        roles: ["retrieval"],
        id: "clap-local",
        label: "CLAP acoustic retrieval",
        kind: "space",
        available: false,
        unavailable_reason: "CLAP has not been provisioned",
        catalog_status: "ok",
      },
    ],
  } satisfies ModelFederation;
  assert.equal(example.contract, "telar/model-federation/v1");
  const rows: FederatedModelRow[] = example.rows;
  assert.ok(rows.every((row) => row.roles.length > 0));
  assert.ok(
    rows.every((row) =>
      row.catalog_status === "unavailable" ? !row.available : true,
    ),
  );
});

test("decisionSettings emits exactly the Python contract's keys from Oída's routing payload", () => {
  const schema = JSON.parse(read("decision-settings.schema.json"));
  const oida = {
    ...initialDecision,
    contract: "oida/routing/settings/v1",
    provider_id: "local",
    limits: { ...initialDecision.limits, max_steps: 7, stray: 1 },
    _revision: "r1",
    extra: true,
  };
  const value = decisionSettings(oida);
  assert.deepEqual(
    Object.keys(value).sort(),
    Object.keys(schema.properties).sort(),
  );
  assert.deepEqual(
    Object.keys(value.limits).sort(),
    Object.keys(schema.$defs.DecisionLimits.properties).sort(),
  );
  assert.equal(value.contract, schema.properties.contract.const);
  assert.equal(value.revision, "r1");
  assert.equal(value.provider_id, "local");
  assert.equal(value.limits.max_steps, 7);
  assert.deepEqual(
    Object.keys(decisionSettings(initial.decision)).sort(),
    Object.keys(schema.properties).sort(),
  );
});
