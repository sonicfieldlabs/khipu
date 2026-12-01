import assert from "node:assert/strict";
import { test } from "node:test";
import {
  agentOverrides,
  currentModelRows,
  extendedAnalysisChips,
  filterFederated,
  permittedActions,
} from "../web/src/modelRoles.ts";
import type { Catalog, FederatedModelRow } from "../web/src/catalog.ts";
import { initial, type Options } from "../web/src/khipuSettings.ts";
import type { SituatedSettings } from "../web/src/ReasoningPanel.ts";

function options(changes: Partial<Options> = {}): Options {
  return { ...initial, ...changes };
}

function catalog(changes: Partial<Catalog> = {}): Catalog {
  return {
    owners: ["oida", "germ", "akousmata"],
    models: [
      {
        id: "instruct",
        name: "MOSS 4B Instruct",
        available: true,
        audio_model: {
          provider_id: "oida_moss",
          model_id: "instruct",
          deployment_id: "audio-1",
        },
      },
      { id: "uninstalled", name: "8B pair", available: false },
    ],
    routes: [
      {
        id: "basic",
        name: "Basic",
        moss_passes: ["caption"],
        enabled_by_default: true,
      },
    ],
    allRoutes: [],
    modalities: [],
    commands: [],
    specialistTasks: [
      {
        id: "tag_events",
        name: "EfficientAT · mn04_as",
        available: false,
        detail: "Not provisioned and validated",
      },
      {
        id: "track_beats",
        name: "Beat This! · small0",
        available: false,
        detail: "Not provisioned and validated",
      },
      {
        id: "transcribe",
        name: "Qwen3 ASR · 0.6B",
        available: false,
        detail: "Not provisioned and validated",
      },
    ],
    engine: {
      state: "cold",
      device: "mps",
      loaded_models: [],
      chunk_seconds: 45,
    },
    radioSources: [],
    captureError: null,
    providers: [
      {
        id: "local_structured",
        name: "local_structured",
        enabled: true,
        available: true,
        detail: "deterministic",
        locality: "local",
      },
      {
        id: "ollama",
        name: "Ollama",
        enabled: false,
        available: false,
        detail: "down",
        locality: "local",
      },
    ],
    radios: [],
    signals: [],
    cosmoError: null,
    uploads: false,
    macInputs: false,
    devices: [],
    generators: [
      {
        id: "sm-sfx",
        name: "Stable Audio 3 · Small SFX",
        provider: "stable_audio_mlx",
        available: true,
        min_duration: 0.1,
        max_duration: 120,
        operations: ["generate"],
      },
    ],
    research: {
      tools: [
        {
          id: "basic-pitch",
          name: "Basic Pitch",
          available: false,
          reason: "not provisioned",
        },
      ],
      candidates: [],
    },
    modelFederation: null,
    modulation: null,
    loaded: true,
    error: "",
    refresh: () => {},
    refreshDevices: async () => {},
    setProviders: () => {},
    ...changes,
  } as Catalog;
}

function row(changes: Partial<FederatedModelRow>): FederatedModelRow {
  return {
    owner: "oida",
    roles: ["listening"],
    id: "instruct",
    label: "MOSS 4B Instruct",
    kind: "model",
    available: true,
    catalog_status: "ok",
    ...changes,
  } as FederatedModelRow;
}

const byRole = <T extends { key: string }>(rows: T[], key: string): T => {
  const found = rows.find((r) => r.key === key);
  assert.ok(found, key);
  return found;
};

test("current-model rows show the four roles with truthful status", () => {
  const rows = currentModelRows(options(), catalog());
  assert.deepEqual(
    rows.map((r) => r.key),
    ["listening", "router", "reasoning", "sounding"],
  );
  const listening = byRole(rows, "listening");
  assert.equal(listening.href, "#listening");
  // No model is selected in the default fixture: the strip must say so.
  assert.equal(listening.label, "Choose a listening model");
  assert.equal(listening.status, "unavailable");
  const router = byRole(rows, "router");
  assert.equal(router.label, "Off");
  assert.equal(router.off, true);
  assert.equal(router.href, "#routing");
  const reasoning = byRole(rows, "reasoning");
  assert.equal(reasoning.label, "Off");
  assert.equal(reasoning.href, "#reasoning");
  const sounding = byRole(rows, "sounding");
  assert.equal(sounding.label, "Off");
  assert.equal(sounding.href, "#generation");
});

test("reasoning on and sounding on flip their strip rows", () => {
  const reasoning = byRole(
    currentModelRows(
      options({ reasoning: true, provider_id: "google" }),
      catalog(),
    ),
    "reasoning",
  );
  assert.ok(reasoning.label.includes("google"));
  assert.equal(reasoning.off, undefined);
  const sounding = byRole(
    currentModelRows(options({ generation: "prompt" }), catalog()),
    "sounding",
  );
  assert.equal(sounding.label, "Stable Audio 3 · Small SFX");
  assert.match(sounding.status, /available/);
  // Selection is visible; live readiness is checked before execution.
  const routed = byRole(
    currentModelRows(
      options({
        decision: {
          ...initial.decision,
          enabled: true,
          provider_id: "typesafe",
        },
      }),
      catalog(),
    ),
    "router",
  );
  assert.match(routed.status, /readiness checked/);
});

test("extended-analysis chips carry availability and reasons", () => {
  const chips = extendedAnalysisChips(options(), catalog());
  assert.deepEqual(
    chips.map((c) => c.id),
    ["tag_events", "track_beats", "speech", "similarity", "pitch", "qualities"],
  );
  for (const chip of chips) {
    if (chip.id === "qualities") {
      assert.equal(chip.status, "available"); // DSP profiles always run
    } else {
      assert.equal(chip.status, "unavailable");
      // Similarity has no owner row until the federation answers; the others
      // name the owner's own "not provisioned" reason.
      if (["tag_events", "track_beats", "speech", "pitch"].includes(chip.id))
        assert.ok(chip.detail, `${chip.label} needs a reason`);
    }
  }
});

test("filterFederated searches id, label, detail and reason and filters role/owner", () => {
  const rows = [
    row({}),
    row({
      id: "clap-local",
      label: "CLAP acoustic retrieval",
      roles: ["retrieval"],
      owner: "akousmata",
      available: false,
      unavailable_reason: "CLAP has not been provisioned",
      detail: "laion/larger_clap_general",
    }),
    row({
      id: "sm-sfx",
      label: "Small SFX",
      roles: ["sounding"],
      owner: "germ",
    }),
  ];
  assert.equal(filterFederated(rows, "", "all", "all").length, 3);
  assert.deepEqual(
    filterFederated(rows, "provisioned", "all", "all").map((r) => r.id),
    ["clap-local"],
  );
  assert.deepEqual(
    filterFederated(rows, "", "sounding", "all").map((r) => r.id),
    ["sm-sfx"],
  );
  assert.deepEqual(
    filterFederated(rows, "", "all", "akousmata").map((r) => r.id),
    ["clap-local"],
  );
  assert.equal(filterFederated(rows, "zzz-not-there", "all", "all").length, 0);
  assert.equal(filterFederated(null, "instruct", "all", "all").length, 0);
});

test("permitted-action chips reflect the situated rules", () => {
  const config = {
    enabled: true,
    provider_id: "local_structured",
    model_id: null,
    context: { sound: true, memories: true, web: false },
    attention: {
      follow_patterns: true,
      seek_contrast: false,
      trace_recurrence: true,
      widen_field: false,
    },
    boundaries: {
      time_seconds: 600,
      max_operations: 12,
      scope: "library",
      stop_when_stagnant: true,
      patience: 2,
      max_output_tokens: 2200,
    },
    relistening: { enabled: false, modalities: [] },
    rules: {
      autonomous: true,
      loop: false,
      relisten: "gaps",
      relisten_route: "deep",
      continuation: "relations",
      branch: false,
      generate: false,
      max_steps: 3,
      max_relistens: 1,
      max_branches: 1,
      max_generations: 1,
      generation_model: "sm-sfx",
      generation_seconds: 10,
    },
  } as unknown as SituatedSettings;
  const chips = permittedActions(config);
  const byLabel = Object.fromEntries(chips.map((c) => [c.label, c.on]));
  assert.equal(byLabel["Execute next moves"], true);
  assert.equal(byLabel["Loop"], false);
  assert.equal(byLabel["Re-listen on gaps"], true);
  assert.equal(byLabel["Branch in Discovery"], false);
  assert.equal(permittedActions(null).length, 0);
});

test("agent overrides name the roles a swarm agent changes", () => {
  const shared = options({ generation_model: "sm-sfx" });
  const agents = [
    {
      name: "Pier",
      steps: [{ options: { ...shared, generation_model: "medium" } }],
    },
    { name: "Inherits", steps: [{ options: shared }] },
    {
      name: "Different listener",
      steps: [
        {
          options: {
            ...shared,
            source: {
              ...shared.source,
              model_id: "thinking",
              route_preset: "deep",
            },
          },
        },
      ],
    },
  ];
  const overrides = agentOverrides(agents, shared);
  assert.deepEqual(overrides[0], { name: "Pier", fields: ["sounding"] });
  assert.equal(overrides.length, 2);
  assert.equal(overrides[1].name, "Different listener");
  assert.deepEqual(overrides[1].fields, ["listening"]);
  // No overrides at all when every agent inherits.
  assert.equal(
    agentOverrides([{ name: "A", steps: [{ options: shared }] }], shared)
      .length,
    0,
  );
});
