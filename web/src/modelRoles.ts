import { roleLabel } from "./harness";
import type { Catalog, FederatedModelRow, FederatedRole } from "./catalog";
import type { Options } from "./khipuSettings";
import type { SituatedSettings } from "./ReasoningPanel";

export type { FederatedRole };

export type RoleSummaryRow = {
  key: "listening" | "router" | "reasoning" | "sounding";
  label: string;
  status: string;
  detail?: string;
  href: string;
  unavailable?: boolean;
  off?: boolean;
};

function catalogModelLabel(options: Options, catalog: Catalog): string | null {
  const source = options.source;
  if (source.audio_model) {
    const row = catalog.models.find(
      (m) => m.audio_model?.deployment_id === source.audio_model?.deployment_id,
    );
    return row ? `${row.name} (${row.id})` : source.audio_model.deployment_id;
  }
  if (source.model_id) {
    const row = catalog.models.find((m) => m.id === source.model_id);
    return row ? `${row.name} (${row.id})` : source.model_id;
  }
  return null;
}

export function listeningRow(
  options: Options,
  catalog: Catalog,
): RoleSummaryRow {
  const route = catalog.routes.find(
    (r) => r.id === options.source.route_preset,
  );
  const measured = !!route && route.moss_passes.length === 0;
  if (options.source.kind === "cosmic")
    return {
      key: "listening",
      label: "Observation route",
      status: "no audio model",
      href: "#listening",
    };
  const label = catalogModelLabel(options, catalog);
  if (measured && !label)
    return {
      key: "listening",
      label: "Measured signal (DSP)",
      status: "no audio model",
      href: "#listening",
    };
  const row = label
    ? catalog.models.find(
        (m) =>
          m.id === options.source.model_id ||
          (!!options.source.audio_model &&
            m.audio_model?.deployment_id ===
              options.source.audio_model.deployment_id),
      )
    : undefined;
  const unavailable = !row?.available;
  return {
    key: "listening",
    label: label || "Choose a listening model",
    status: unavailable
      ? (row?.unavailable_reason ?? "unavailable")
      : row?.loaded
        ? "loaded in this runtime"
        : row?.available
          ? "available"
          : "listed",
    detail: row?.audio_model?.deployment_id,
    href: "#listening",
    unavailable,
  };
}

export function reasoningRow(
  options: Options,
  catalog: Catalog,
): RoleSummaryRow {
  if (!options.reasoning)
    return {
      key: "reasoning",
      label: "Off",
      status: "reasoning off",
      href: "#reasoning",
      off: true,
    };
  if (options.reasoning_harness)
    return {
      key: "reasoning",
      label: roleLabel(options.reasoning_harness, options.reasoning_effort),
      status: "External text · checked at dispatch",
      href: "#reasoning",
    };
  const provider = catalog.providers.find((p) => p.id === options.provider_id);
  const model = options.model_id || "provider default";
  return {
    key: "reasoning",
    label: `${provider?.name ?? options.provider_id} · ${model}`,
    status: provider?.enabled ? "enabled provider" : "provider disabled",
    href: "#reasoning",
    unavailable: provider ? !provider.enabled : true,
  };
}

export function soundingRow(
  options: Options,
  catalog: Catalog,
): RoleSummaryRow {
  if (options.generation === "off")
    return {
      key: "sounding",
      label: "Off",
      status: "sounding off",
      href: "#generation",
      off: true,
    };
  const generator = catalog.generators.find(
    (g) => g.id === options.generation_model,
  );
  return {
    key: "sounding",
    label: generator?.name ?? options.generation_model,
    status: generator
      ? generator.available
        ? `available · ${options.duration}s`
        : "unavailable"
      : "reading GERM catalog…",
    href: "#generation",
    unavailable: generator ? !generator.available : undefined,
  };
}

/** The routing core as it exists now; the decision service connects in T3/T4. */
export function routerRow(options: Options, catalog: Catalog): RoleSummaryRow {
  void catalog;
  if (options.decision_harness)
    return {
      key: "router",
      label: roleLabel(options.decision_harness, options.decision_effort),
      status: "External text · stop on failure",
      href: "#routing",
    };
  if (options.decision?.enabled && options.decision.provider_id) {
    return {
      key: "router",
      label: options.decision.provider_id,
      status: "selected · readiness checked before each run",
      href: "#routing",
    };
  }
  return {
    key: "router",
    label: "Off",
    status: "decision routing off",
    off: true,
    href: "#routing",
  };
}

/** One compact row of the Quick Setup current-model strip. */
export function currentModelRows(
  options: Options,
  catalog: Catalog,
): RoleSummaryRow[] {
  return [
    listeningRow(options, catalog),
    routerRow(options, catalog),
    reasoningRow(options, catalog),
    soundingRow(options, catalog),
  ];
}

export type AnalysisChip = {
  id: string;
  label: string;
  href: string;
  status: "available" | "unavailable" | "configured";
  detail?: string;
};

/** The Quick Setup extended-analysis strip: Events, Rhythm, Speech, Similarity, Pitch, Qualities. */
export function extendedAnalysisChips(
  options: Options,
  catalog: Catalog,
): AnalysisChip[] {
  const task = (id: string) => catalog.specialistTasks.find((t) => t.id === id);
  const chip = (id: string, label: string, href: string): AnalysisChip => {
    const row = task(id);
    return {
      id,
      label,
      href,
      status: row
        ? row.available
          ? "available"
          : "unavailable"
        : "unavailable",
      detail: row?.available
        ? undefined
        : (row?.detail ?? "Not provisioned and validated"),
    };
  };
  const clap = catalog.modelFederation?.rows.find((r) =>
    r.roles.includes("retrieval"),
  );
  const pitch = catalog.research?.tools.find((t) => t.id === "basic-pitch");
  const speech = task("transcribe");
  return [
    chip("tag_events", "Events", "#listening"),
    chip("track_beats", "Rhythm", "#listening"),
    {
      id: "speech",
      label: "Speech",
      href: "#listening",
      status: speech?.available ? "available" : "unavailable",
      detail: speech?.available
        ? options.source.speech_vad === false
          ? "VAD gating off"
          : options.source.speech_alignment
            ? "with word alignment"
            : undefined
        : (speech?.detail ?? "Not provisioned and validated"),
    },
    {
      id: "similarity",
      label: "Similarity",
      href: "#memory",
      status: clap?.available ? "available" : "unavailable",
      detail:
        clap?.unavailable_reason ??
        (clap?.available ? "CLAP retrieval" : undefined),
    },
    {
      id: "pitch",
      label: "Pitch",
      href: "#generation",
      status: pitch?.available ? "available" : "unavailable",
      detail: pitch?.available
        ? undefined
        : (pitch?.reason ?? "Research instruments are not provisioned"),
    },
    {
      id: "qualities",
      label: "Qualities",
      href: "#acoustics",
      status: "available",
      detail: "Measured DSP profiles",
    },
  ];
}

/** Search/filter over the federated inventory (plan §5.2). */
export function filterFederated(
  rows: FederatedModelRow[] | null,
  query: string,
  role: FederatedRole | "all",
  owner: string | "all",
): FederatedModelRow[] {
  const wanted = query.trim().toLowerCase();
  return (rows ?? [])
    .filter((row) => (role === "all" ? true : row.roles.includes(role)))
    .filter((row) => (owner === "all" ? true : row.owner === owner))
    .filter((row) => {
      if (!wanted) return true;
      const haystack = [
        row.id,
        row.label,
        row.detail,
        row.qualification,
        row.unavailable_reason,
      ]
        .filter((value): value is string => typeof value === "string")
        .join(" ")
        .toLowerCase();
      return haystack.includes(wanted);
    });
}

export type ActionChip = { label: string; on: boolean };

/** Read-only permitted-actions summary derived from the situated rules. */
export function permittedActions(
  config: SituatedSettings | null,
): ActionChip[] {
  if (!config) return [];
  const rules = config.rules;
  return [
    { label: "Execute next moves", on: rules.autonomous },
    { label: "Loop", on: rules.loop },
    {
      label:
        rules.relisten === "never"
          ? "Re-listen never"
          : rules.relisten === "gaps"
            ? "Re-listen on gaps"
            : "Re-listen whenever useful",
      on: rules.relisten !== "never",
    },
    {
      label:
        rules.continuation === "never"
          ? "Continue never"
          : rules.continuation === "relations"
            ? "Continue on relations"
            : "Continue whenever useful",
      on: rules.continuation !== "never",
    },
    { label: "Branch in Discovery", on: rules.branch },
    { label: "Generate", on: rules.generate },
    { label: "Review generated", on: !!rules.review_generation },
  ];
}

export type AgentOverride = { name: string; fields: string[] };

/** Which swarm agents override the shared model selections (plan §5.1). */
export function agentOverrides(
  agents: unknown,
  options: Options,
): AgentOverride[] {
  const overrides: AgentOverride[] = [];
  for (const agent of Array.isArray(agents) ? agents : []) {
    if (!agent || typeof agent !== "object") continue;
    const steps = (agent as { steps?: (Options | { options?: Options })[] })
      .steps;
    if (!Array.isArray(steps)) continue;
    const fields = new Set<string>();
    for (const item of steps) {
      if (!item || typeof item !== "object") continue;
      const step = "source" in item ? item : item.options;
      if (!step) continue;
      const listeningChanged =
        step.source?.model_id !== options.source.model_id ||
        step.source?.audio_model?.deployment_id !==
          options.source.audio_model?.deployment_id ||
        step.source?.route_preset !== options.source.route_preset;
      if (listeningChanged) fields.add("listening");
      if (
        step.reasoning_harness?.deployment_id !==
          options.reasoning_harness?.deployment_id ||
        step.reasoning_effort !== options.reasoning_effort ||
        step.reasoning !== options.reasoning ||
        step.provider_id !== options.provider_id ||
        step.model_id !== options.model_id
      )
        fields.add("reasoning");
      if (step.generation_model !== options.generation_model)
        fields.add("sounding");
      if (
        step.decision_harness?.deployment_id !==
          options.decision_harness?.deployment_id ||
        step.decision_effort !== options.decision_effort ||
        JSON.stringify(step.decision ?? null) !==
          JSON.stringify(options.decision ?? null)
      )
        fields.add("router");
    }
    if (fields.size)
      overrides.push({
        name: String(agent.name ?? "agent"),
        fields: [...fields],
      });
  }
  return overrides;
}
