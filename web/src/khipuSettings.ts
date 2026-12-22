export type AudioModel = {
  provider_id: string;
  model_id: string;
  deployment_id: string;
};
export type HarnessBinding =
  | { harness_id: "oida"; transport: "oida_http" }
  | { harness_id: "codex"; transport: "codex_app_server" }
  | { harness_id: "antigravity"; transport: "antigravity_acp" };
export type HarnessRole = "listening" | "reasoning" | "decision";
export type HarnessTarget<R extends HarnessRole = HarnessRole> = AudioModel & {
  role: R;
} & (
    | Extract<HarnessBinding, { harness_id: "oida" }>
    | (Extract<HarnessBinding, { harness_id: "codex" }> & {
        provider_id: "openai";
      })
    | (Extract<HarnessBinding, { harness_id: "antigravity" }> & {
        provider_id: "google";
      })
  );
import type { CircuitSettings } from "./circuit";
import type { Aperture } from "./aperture";
export type Source = {
  folder_sweep?: { mode: string; seed: number; membership: string[] };
  aperture?: Aperture;
  kind: "library" | "radio" | "file" | "microphone" | "cosmic" | "simulated";
  ref: string;
  label: string;
  mode: "live" | "fixture";
  start_seconds: number;
  seconds?: number;
  live_end_seconds?: number | null;
  speech_task?: "transcribe" | "translate";
  speech_vad?: boolean;
  speech_language?: "English" | "Spanish" | "Portuguese" | null;
  speech_alignment?: boolean;
  audio_model?: AudioModel | null;
  harness?: HarnessTarget<"listening"> | null;
  model_id: string | null;
  route_preset: string;
  listening_mode: string | null;
  retain_library_audio: boolean;
  retention_mode?: RetentionMode;
  buffer_ttl_seconds?: number | null;
  external?: {
    kind: Source["kind"];
    ref: string;
    speech?: boolean;
    text?: boolean;
    memory?: boolean;
    web?: boolean;
  } | null;
  allow_external_audio?: boolean;
  specialist_tasks?: import("./catalog").SpecialistTask["id"][];
  /** T5: explicit deployment per task (T1 AudioModel envelope); omitted = owner default. */
  specialist_deployments?: Record<string, AudioModel | null>;
};

/** Keep the two owner model selectors mutually exclusive, including migrated drafts. */
export function normalizeSourceModel(source: Source): Source {
  if (
    source.kind === "cosmic" &&
    (source.specialist_tasks?.length ||
      source.speech_task === "translate" ||
      Object.keys(source.specialist_deployments ?? {}).length)
  ) {
    source = {
      ...source,
      specialist_tasks: [],
      specialist_deployments: {},
      speech_task: "transcribe",
    };
  }
  return source.audio_model && source.model_id
    ? { ...source, model_id: null }
    : source;
}

export function listeningModelPatch(model?: {
  id: string;
  audio_model?: AudioModel | null;
}): Pick<Source, "model_id" | "audio_model"> {
  // Oída's named local profiles also expose their resolved deployment for
  // observability. Keep selecting those profiles by ID: the profile owns the
  // route-role mapping, while an explicit registry deployment is capability
  // checked as that narrower deployment.
  return model?.audio_model && model.audio_model.model_id !== model.id
    ? { model_id: null, audio_model: model.audio_model }
    : { model_id: model?.id || null, audio_model: null };
}
export type RetentionMode = "preserve" | "temp_buffer" | "do_not_preserve";

export type InitiatorClass =
  | "operator_manual"
  | "deterministic_policy"
  | "model_proposed_admitted"
  | "schedule_program_dispatch";

export type ExecutionState =
  | "proposed"
  | "admitted"
  | "dispatched"
  | "scheduled"
  | "rendered"
  | "human_playback"
  | "refused"
  | "cancelled"
  | "error";

/**
 * What an account's presence amounted to. Eligibility and delivery are
 * recordable; influence is a comparison and is never asserted by a receipt.
 */
export type ContextLinkage =
  "configured_eligibility" | "delivered_context" | "unlinked";

export type ActionAuthority = {
  contract: "centaur/action-authority/v1";
  operation_id: string;
  operation_type: string;
  initiator_class: InitiatorClass;
  authority_source: string;
  execution_state: ExecutionState;
  context_linkage: ContextLinkage;
  is_authorizing: boolean;
  independent_branch: boolean;
  decision_ref?: {
    decision_id?: string | null;
    decision_summary?: string | null;
    action?: string | null;
    linkage?: string;
    is_authorizing?: boolean;
  } | null;
  detail?: string;
};

export type GenerationModel =
  | "sm-sfx"
  | "sm-music"
  | "medium"
  | "synth-additive"
  | "synth-chirp"
  | "synth-band-noise"
  | "synth-fm"
  | "synth-pulse"
  | "synth-string"
  | "ace-turbo";

/** Mirrors `telar/decision-routing/settings/v1` in docs/contracts/model-routing. */
export type DecisionAction =
  | "stop"
  | "relisten"
  | "analyze"
  | "retrieve"
  | "reason"
  | "generate"
  | "switch_source"
  | "branch";
export type DecisionLimits = {
  deadline_seconds: number;
  max_output_tokens: number;
  max_cost_usd: number | null;
  max_steps: number;
  max_relistens: number;
  max_generations: number;
  max_branches: number;
};
export type DecisionSettings = {
  contract: "telar/decision-routing/settings/v1";
  enabled: boolean;
  provider_id: string | null;
  model_id: string | null;
  allowed_actions: DecisionAction[];
  fallback: "stop" | "provider";
  fallback_provider_id: string | null;
  fallback_model_id: string | null;
  /** Listening transcripts/memory metadata need their own permission (plan §7.3). */
  allow_external_text: boolean;
  limits: DecisionLimits;
  revision: string | null;
};
export const initialDecision: DecisionSettings = {
  contract: "telar/decision-routing/settings/v1",
  enabled: false,
  provider_id: null,
  model_id: null,
  allowed_actions: [],
  fallback: "stop",
  fallback_provider_id: null,
  fallback_model_id: null,
  allow_external_text: false,
  limits: {
    deadline_seconds: 120,
    max_output_tokens: 1024,
    max_cost_usd: null,
    max_steps: 12,
    max_relistens: 4,
    max_generations: 3,
    max_branches: 5,
  },
  revision: null,
};

/**
 * Khipu's decision settings read from any routing payload. Oída's config carries its own
 * contract id and a `_revision`; the run contract forbids both, so only known keys pass.
 */
export function decisionSettings(value: object): DecisionSettings {
  const v = value as Partial<DecisionSettings> & {
    _revision?: string | null;
    limits?: Partial<DecisionLimits>;
  };
  const limits = { ...initialDecision.limits };
  for (const key of Object.keys(limits) as (keyof DecisionLimits)[]) {
    const limit = v.limits?.[key];
    if (limit !== undefined) Object.assign(limits, { [key]: limit });
  }
  return {
    contract: initialDecision.contract,
    enabled: v.enabled ?? initialDecision.enabled,
    provider_id: v.provider_id ?? null,
    model_id: v.model_id ?? null,
    allowed_actions: [...(v.allowed_actions ?? [])],
    fallback: v.fallback ?? initialDecision.fallback,
    fallback_provider_id: v.fallback_provider_id ?? null,
    fallback_model_id: v.fallback_model_id ?? null,
    allow_external_text: v.allow_external_text ?? false,
    limits,
    revision: v.revision ?? v._revision ?? null,
  };
}

export type Options = {
  aperture?: Aperture;
  share_analysis?: boolean;
  initiator_class?: InitiatorClass;
  acoustic_retrieval?: "off" | "related" | "contrast";
  review_generation?: boolean;
  allow_external_audio?: boolean;
  source: Source;
  memory: "record_audio" | "record";
  retention_mode?: RetentionMode;
  buffer_ttl_seconds?: number | null;
  reasoning: boolean;
  reasoning_harness?: HarnessTarget<"reasoning"> | null;
  reasoning_effort?: string | null;
  decision_effort?: string | null;
  decision_harness?: HarnessTarget<"decision"> | null;
  reasoning_sound: boolean;
  provider_id: string;
  model_id: string | null;
  reasoning_context: "record" | "memory" | "web" | "memory_web";
  question: string;
  /** Decision routing, kept separate from reasoning (plan §5.1); off by default. */
  decision: DecisionSettings;
  /** A circuit over live stations; runs only with decision routing on (`circuit.ts`). */
  circuit?: CircuitSettings;
  generation: "off" | "prompt" | "listening" | "memory" | "audio";
  generation_model: GenerationModel;
  generation_profiles?: Record<
    string,
    {
      duration: number;
      generation_steps: number;
      generation_guidance: number;
      generation_negative: string;
    }
  >;
  generation_edit?: "variation" | "inpaint" | "continue";
  generation_ranges?: [number, number][];
  generation_synthesis?: Record<string, number | number[]>;
  generation_music?: {
    bpm?: number;
    key?: string;
    meter?: string;
    language?: string;
    lyrics?: string;
  };
  direction: string;
  duration: number;
  mutation: number;
  generation_audio_keys: string[];
  generation_steps: number;
  generation_guidance: number;
  generation_seed: number;
  generation_negative: string;
};
export const initial: Options = {
  source: {
    kind: "library",
    ref: "",
    label: "Library",
    mode: "live",
    start_seconds: 0,
    model_id: null,
    route_preset: "basic",
    listening_mode: null,
    retain_library_audio: true,
    retention_mode: "preserve",
    buffer_ttl_seconds: null,
    allow_external_audio: false,
  },
  allow_external_audio: false,
  memory: "record_audio",
  retention_mode: "preserve",
  buffer_ttl_seconds: null,
  reasoning: false,
  reasoning_sound: true,
  provider_id: "local_structured",
  model_id: null,
  reasoning_context: "memory",
  question:
    "Explain this listening, distinguish observations from interpretation, and suggest a useful next direction.",
  decision: initialDecision,
  generation: "off",
  generation_model: "sm-sfx",
  direction: "",
  duration: 10,
  mutation: 0.45,
  generation_audio_keys: [],
  generation_steps: 8,
  generation_guidance: 1,
  generation_seed: -1,
  generation_negative: "",
};

/** A plan cannot be resolved until the operator has selected a concrete source. */
export function canPreviewPlan(options: Options): boolean {
  return options.source.ref.trim().length > 0;
}

/** Generator ranges known to Khipu; GERM's catalog overrides them when present. */
export type GeneratorRange = { min_duration?: number; max_duration?: number };
const SHORT: string[] = [
  "ace-turbo",
  "synth-additive",
  "synth-string",
  "synth-chirp",
  "synth-band-noise",
  "synth-fm",
  "synth-pulse",
];
export function maximumDuration(model: string, range?: GeneratorRange) {
  if (range?.max_duration) return range.max_duration;
  return model === "medium" ? 380 : SHORT.includes(model) ? 30 : 120;
}
export function minimumDuration(model: string, range?: GeneratorRange) {
  if (range?.min_duration) return range.min_duration;
  return model === "ace-turbo" ? 10 : 1;
}
export const isSynth = (model: string) => model.startsWith("synth-");
export const usesPlannerDefaults = (model: string) => SHORT.includes(model);
export function clampDuration(
  model: string,
  value: number,
  range?: GeneratorRange,
) {
  return Math.max(
    minimumDuration(model, range),
    Math.min(value, maximumDuration(model, range)),
  );
}

export function selectGenerator(
  options: Options,
  model: GenerationModel,
  range?: GeneratorRange,
): Options {
  if (model === options.generation_model) return options;
  const current = {
    duration: options.duration,
    generation_steps: options.generation_steps,
    generation_guidance: options.generation_guidance,
    generation_negative: options.generation_negative,
  };
  const profiles = {
    ...options.generation_profiles,
    [options.generation_model]: current,
  };
  const previous = profiles[model] ?? {
    ...current,
    duration: clampDuration(model, current.duration, range),
  };
  return {
    ...options,
    ...previous,
    generation_model: model,
    generation_synthesis: {},
    generation_profiles: profiles,
  };
}

export type Disclosure = Pick<Source, "external" | "allow_external_audio">;
export function externalFor(
  source: Pick<Source, "kind" | "ref">,
  value: Disclosure,
): Disclosure {
  const grant = value.external;
  if (!grant || source.kind !== grant.kind || source.ref !== grant.ref)
    return { allow_external_audio: false, external: null };
  return {
    allow_external_audio: value.allow_external_audio === true,
    external: grant,
  };
}
