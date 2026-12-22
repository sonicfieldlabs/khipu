import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { request } from "./api";
import { useStackVisible } from "./useKhipuFeed";
import type { ModulationCatalog } from "./modulation";
import type {
  HarnessBinding,
  HarnessRole,
  HarnessTarget,
} from "./khipuSettings";

export type CatalogCheck = {
  age_seconds: number;
  refreshing: boolean;
  stale: boolean;
};
export type ModelControls = {
  operations?: string[];
  fixed?: { steps?: number; cfg_scale?: number };
  adjustable?: string[];
  seed_mode?: string;
  max_input_seconds?: number | null;
  min_duration?: number | null;
  max_duration?: number | null;
  constraints?: {
    negative_prompt?: boolean;
    max_prompt_chars?: number;
    max_lyrics_chars?: number;
    max_inpaint_ranges?: number;
    max_input_seconds?: number;
    variation_noise?: number[];
    bpm?: number[];
    meter?: string[];
  };
};
export type Capability = {
  identity?: {
    family?: string;
    variant?: string;
    provider?: string;
    model?: string;
    deployment?: string;
    task?: string;
  };
  state?: {
    available: boolean;
    reason?: string | null;
    reason_code?: string;
    simulated?: boolean;
  };
  usage?: {
    research_required?: boolean;
    research_enabled?: boolean;
    execution?: string;
    confirmation_required?: boolean;
    restrictions?: string;
  };
  resources?: {
    reservation_mib?: number;
    budget_mib?: number;
    measured_peak_mib?: number;
    device_peak_mib?: number;
    observed_peak_mib?: number;
    residency?: string;
    busy?: boolean;
    backend?: string;
    min_ram_gb?: number;
    heavy_threshold_mib?: number;
    heavy_limit?: number;
    platforms?: string[];
    dependencies?: string[];
    required_dtype?: string;
  };
  controls?: ModelControls;
};
export type Model = {
  capability?: Capability;
  audio_model?: import("./khipuSettings").AudioModel;
  unavailable_reason?: string;
  qualification_level?: string;
  id: string;
  name: string;
  description?: string;
  size_gb?: number;
  installed?: boolean;
  available: boolean;
  loaded?: boolean;
  capabilities?: string[];
  license?: string;
  revision?: string;
  sample_rate_hz?: number;
  input_representation?: {
    sample_rate_hz: number;
    channels: number;
  };
};
export type Route = {
  id: string;
  name: string;
  description?: string;
  moss_passes: string[];
  akouo_command?: string;
  enabled_by_default: boolean;
};
export type SpecialistDeployment = {
  capability?: Capability;
  catalog_check?: CatalogCheck;
  tasks?: string[];
  adapter?: string;
  revision?: string;
  measured_peak_memory_mib?: number;
  max_input_seconds?: number;
  license_review?: string;
  validated?: boolean;
  simulated?: boolean;
  profile?: { commercial_ok?: boolean };
  id: string;
  available: boolean;
  default: boolean;
  detail: string;
};
export type SpecialistTask = {
  id:
    | "tag_events"
    | "track_beats"
    | "transcribe"
    | "speech_quality"
    | "bioacoustics"
    | "audio_flamingo"
    | "music_flamingo"
    | "omni_3b"
    | "omni_7b";
  name: string;
  available: boolean;
  detail: string;
  /** T5: admitted deployments for the task; the first listed default. */
  deployments?: SpecialistDeployment[];
  variants?: Capability[];
};
export type Engine = {
  state: string;
  device: string | null;
  loaded_models: string[];
  chunk_seconds: number;
};
export type Provider = {
  id: string;
  name: string;
  enabled: boolean;
  available: boolean;
  detail: string;
  locality: string;
};
export type Station = {
  id: string;
  name: string;
  location: string;
  url: string;
  playback_url: string;
  website: string;
  country: string;
  region: string;
  check_status: "unchecked" | "ok" | "failed" | "stale";
  notes?: string;
  /** What the station's terms allow, from the source registry; absent from older servers. */
  source_conditions?: string;
  analysis?: boolean;
  oida_source?: {
    id: string;
    consent?: string;
    retention?: string;
    max_seconds?: number;
    registration_revision?: string;
  } | null;
};
export type Signal = {
  sourceStatus?: string;
  error?: string;
  epistemicStatus?: string;
  id: string;
  label: string;
  sourceId: string;
  unit: string;
  value?: number | null;
  normalized?: number | null;
  timestamp?: string;
  confidence?: string;
  staleAfterSeconds?: number;
  sourceUrl?: string;
};
export type Device = { id: string; label: string };
export type Generator = {
  capability?: Capability;
  model?: string;
  detail?: string;
  controls?: ModelControls;
  id: string;
  name: string;
  provider: string;
  available: boolean;
  min_duration: number;
  max_duration: number;
  operations: string[];
};
/** One GERM research instrument (Basic Pitch, RAVE) from /research/options. */
export type ResearchTool = {
  id: string;
  name: string;
  profile?: string;
  available: boolean;
  reason?: string | null;
  license?: string | null;
};

/** Mirrors `telar/model-federation/v1` (docs/contracts/model-routing). */
export type FederatedRole =
  | "listening"
  | "reasoning"
  | "sounding"
  | "decision"
  | "retrieval"
  | "analysis";
export type FederatedModelRow = {
  harness?:
    | (HarnessBinding & {
        role: HarnessRole;
        target: HarnessTarget | null;
        provider_available: boolean | null;
        authenticated: boolean | null;
        audio_input: boolean | null;
        text_input: boolean | null;
        locality: "local" | "external" | "unknown";
        operations: string[] | null;
        qualification: string | null;
        verified: boolean | null;
      })
    | null;
  capability?: Capability;
  catalog_check?: CatalogCheck;
  task_id?: string;
  deployment_id?: string;
  owner: "oida" | "germ" | "akousmata" | "cosmoaudition";
  roles: FederatedRole[];
  id: string;
  provider_id?: string;
  model_id?: string;
  capabilities?: string[];
  label: string;
  kind: "model" | "tool" | "engine" | "provider" | "space";
  deployment?: import("./khipuSettings").AudioModel | null;
  available: boolean;
  loaded?: boolean | null;
  qualification?: string | null;
  unavailable_reason?: string | null;
  detail?: string | null;
  size_gb?: number | null;
  locality?: string | null;
  catalog_status: "ok" | "unavailable";
};
export type ModelFederation = {
  harnesses?: (HarnessBinding & {
    enabled: boolean;
    available: boolean | null;
  })[];
  catalogs?: Record<string, any>;
  contract: "telar/model-federation/v1";
  observed_at: string;
  sources: Record<string, string>;
  rows: FederatedModelRow[];
};

export type Catalog = {
  /** Owners configured on Khipu (`oida`, `germ`, `akousmata`, `cosmoaudition`). */
  owners: string[];
  models: Model[];
  routes: Route[];
  allRoutes: Route[];
  modalities: string[];
  commands: { command: string; modes: string[]; summary: string }[];
  specialistLimit?: number;
  specialistTasks: SpecialistTask[];
  engine: Engine | null;
  radioSources: { id: string; consent: string; max_seconds?: number }[];
  captureError: string | null;
  providers: Provider[];
  radios: Station[];
  signals: Signal[];
  cosmoError: string | null;
  uploads: boolean;
  macInputs: boolean;
  devices: Device[];
  /** GERM generators from its capability catalog; empty until GERM answers. */
  generators: Generator[];
  /** GERM research instruments; null until the endpoint answers. */
  research: {
    tools: ResearchTool[];
    candidates: { name: string; status: string }[];
  } | null;
  /** Read-through federation of every owner catalog; null until the endpoint answers. */
  modelFederation: ModelFederation | null;
  /** Modulation destinations and choice lists; null until the endpoint answers. */
  modulation: ModulationCatalog | null;
  /** True once every configured owner catalog has answered at least once. */
  loaded: boolean;
  /** One line naming the catalogs that failed; empty when all answered. */
  error: string;
  refresh: () => void;
  refreshDevices: () => Promise<void>;
  setProviders: (value: Provider[]) => void;
};

const empty = {
  owners: [] as string[],
  models: [] as Model[],
  routes: [] as Route[],
  allRoutes: [] as Route[],
  modalities: [] as string[],
  commands: [] as Catalog["commands"],
  specialistTasks: [] as SpecialistTask[],
  engine: null as Engine | null,
  radioSources: [] as Catalog["radioSources"],
  captureError: null as string | null,
  providers: [] as Provider[],
  radios: [] as Station[],
  signals: [] as Signal[],
  cosmoError: null as string | null,
  uploads: false,
  macInputs: false,
  devices: [] as Device[],
  generators: [] as Generator[],
  research: null as Catalog["research"],
  modelFederation: null as ModelFederation | null,
  modulation: null as ModulationCatalog | null,
  loaded: false,
  error: "",
};

/**
 * One shared read of every owner catalog the Stack panels need. Reading a catalog
 * never loads a model or invokes an owner action; the engine block is re-read every
 * 15 s while Stack is visible so "Model loaded" stays current.
 */
export function useCatalog(): Catalog {
  const visible = useStackVisible();
  const [state, setState] = useState(empty);
  const [revision, setRevision] = useState(0);
  const owners = useRef<string[] | null>(null);
  const refresh = useCallback(() => setRevision((v) => v + 1), []);
  const refreshDevices = useCallback(async (signal?: AbortSignal) => {
    if (!owners.current?.includes("oida")) return;
    const value = await request<{ devices: Device[] }>(
      "/api/owner/sources/devices",
      { signal },
    );
    if (!signal?.aborted)
      setState((s) => ({ ...s, devices: value.devices ?? [] }));
  }, []);
  const setProviders = useCallback(
    (providers: Provider[]) => setState((s) => ({ ...s, providers })),
    [],
  );
  useEffect(() => {
    if (!visible) return;
    const c = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function readListening(first: boolean) {
      const value = await request("/api/owner/listening/options", {
        signal: c.signal,
        limit: 2 * 1024 * 1024,
        timeout: 75000,
      });
      applyListening(value, first);
    }
    function applyListening(value: any, first: boolean) {
      if (c.signal.aborted) return;
      const allRoutes: Route[] = value.route_presets ?? [];
      setState((s) => ({
        ...s,
        models: value.models ?? [],
        allRoutes,
        routes: allRoutes.filter((r) => r.enabled_by_default),
        modalities: value.controls?.modes ?? [],
        commands: value.controls?.commands ?? [],
        specialistLimit: Math.min(3, value.specialist_registry?.max_tasks ?? 3),
        specialistTasks: (value.specialist_tasks ?? []).filter(
          (task: SpecialistTask) => String(task.id) !== "aesthetics",
        ),
        engine: value.engine ?? null,
        radioSources: value.radio_sources ?? [],
        captureError: value.capture_error ?? null,
        ...(first
          ? {}
          : {
              error: s.error
                .replace("Listening availability unknown. ", "")
                .replace(/listening options; ?/, ""),
            }),
      }));
    }
    async function load() {
      const failed: string[] = [];
      try {
        const caps = await request<{ owners: string[] }>(
          "/api/owner/capabilities",
          {
            signal: c.signal,
            limit: 131072,
          },
        );
        owners.current = Array.isArray(caps.owners)
          ? caps.owners.filter((v): v is string => typeof v === "string")
          : [];
      } catch {
        owners.current = [];
      }
      if (c.signal.aborted) return;
      const have = owners.current;
      setState((s) => ({ ...s, owners: have }));
      const jobs: Promise<void>[] = [
        request("/api/owner/sources/catalog", {
          signal: c.signal,
          limit: 2 * 1024 * 1024,
        })
          .then((value) => {
            if (c.signal.aborted) return;
            setState((s) => ({
              ...s,
              radios: value.radios ?? [],
              signals: value.signals ?? [],
              cosmoError: value.cosmo_error ?? null,
              uploads: !!value.uploads,
              macInputs: !!value.mac_inputs,
            }));
          })
          .catch(() => {
            failed.push("source catalog");
          }),
      ];
      if (have.includes("oida"))
        jobs.push(
          refreshDevices(c.signal).catch(() => {
            failed.push("Mac inputs");
          }),
        );
      jobs.push(
        request("/api/owner/models", {
          signal: c.signal,
          limit: 2 * 1024 * 1024,
        })
          .then((value) => {
            if (c.signal.aborted) return;
            const catalogs = value.catalogs ?? {};
            if (catalogs.listening) applyListening(catalogs.listening, true);
            else if (have.includes("oida")) {
              failed.push("listening options");
              setState((s) => ({
                ...s,
                models: [],
                specialistTasks: [],
                engine: null,
              }));
            }
            for (const [owner, key] of [
              ["oida", "reasoning"],
              ["germ", "generation"],
              ["germ", "research"],
            ]) {
              if (have.includes(owner) && !catalogs[key])
                failed.push(`${key} catalog`);
            }
            setState((s) => ({
              ...s,
              modelFederation: {
                ...value,
                rows: Array.isArray(value.rows) ? value.rows : [],
              },
              providers: (catalogs.reasoning?.providers ?? []).filter(
                (p: Provider) => p.id !== "oida_moss",
              ),
              generators: catalogs.generation?.generators ?? [],
              research: catalogs.research
                ? {
                    tools: catalogs.research.tools ?? [],
                    candidates: catalogs.research.candidates ?? [],
                  }
                : null,
            }));
          })
          .catch(() => {
            failed.push("model federation");
            if (!c.signal.aborted)
              setState((s) => ({
                ...s,
                modelFederation: null,
                providers: [],
                generators: [],
                research: null,
                models: [],
                specialistTasks: [],
              }));
          }),
      );
      jobs.push(
        request<ModulationCatalog>("/api/owner/modulation/catalog", {
          signal: c.signal,
          limit: 2 * 1024 * 1024,
        })
          .then((value) => {
            if (c.signal.aborted) return;
            if (
              !Array.isArray(value.destinations) ||
              !value.choices ||
              !value.parameters
            )
              throw new Error("Incomplete modulation catalog");
            setState((s) => ({ ...s, modulation: value }));
          })
          .catch(() => {
            failed.push("modulation catalog");
          }),
      );
      await Promise.allSettled(jobs);
      if (c.signal.aborted) return;
      setState((s) => ({
        ...s,
        loaded: true,
        error: failed.length
          ? `Unavailable: ${failed.join(", ")}. Reload options when the service is ready.`
          : "",
      }));
      if (have.includes("oida")) {
        const tick = async () => {
          try {
            await readListening(false);
          } catch {
            if (!c.signal.aborted)
              setState((s) => ({
                ...s,
                models: [],
                specialistTasks: [],
                engine: null,
                modelFederation: s.modelFederation
                  ? {
                      ...s.modelFederation,
                      rows: s.modelFederation.rows.map((row) =>
                        row.owner === "oida" &&
                        (row.roles.includes("analysis") ||
                          row.roles.includes("listening"))
                          ? {
                              ...row,
                              available: false,
                              catalog_status: "unavailable" as const,
                              unavailable_reason:
                                "Last listening catalog is stale. Reload options.",
                            }
                          : row,
                      ),
                    }
                  : null,
                error: s.error.includes("Listening availability")
                  ? s.error
                  : "Listening availability unknown. " + s.error,
              }));
          }
          if (!c.signal.aborted) timer = setTimeout(tick, 15000);
        };
        timer = setTimeout(tick, 15000);
      }
    }
    void load();
    return () => {
      c.abort();
      clearTimeout(timer);
    };
  }, [visible, revision, refreshDevices]);
  const radios = useMemo(
    () => [
      ...state.radios,
      ...state.radioSources
        .filter(
          (source) =>
            source.id.startsWith("radio_") &&
            !state.radios.some((radio) => radio.id === source.id),
        )
        .map((source) => ({
          id: source.id,
          name: "Registered stream · " + source.id.slice(-8),
          location: "Temporary capture only",
          country: "Registered",
          region: "Registered sources",
          url: "",
          playback_url: "",
          website: "",
          check_status: "unchecked" as const,
          notes: "Registered directly with Oída.",
          oida_source: source,
        })),
    ],
    [state.radios, state.radioSources],
  );
  return useMemo(
    () => ({ ...state, radios, refresh, refreshDevices, setProviders }),
    [state, radios, refresh, refreshDevices, setProviders],
  );
}
