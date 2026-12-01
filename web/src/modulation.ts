/**
 * Browser mirror of the modulation contract (`listeningstackweb/modulation`).
 *
 * Khipu's server evaluates the authoritative preview (`/preview`); these
 * evaluators reproduce it for the idle scope and the resolved column. Random-based
 * behaviour (`sample_hold`, `random`, `walk`) is not mirrored — the browser shows
 * the server curve for those. Numeric agreement with the Python evaluators is
 * pinned by `tests/fixtures/modulation-vectors.json` to 1e-9.
 */

export type ClockSpec = {
  heartbeat_seconds: number;
  start_phase_reset: boolean;
};
export type CosmicSourceSpec = {
  type: "cosmic";
  id: string;
  name?: string;
  signal_id: string;
  mode: "live" | "fixture";
  field: "normalized" | "value";
  range_min: number;
  range_max: number;
  hold_stale: boolean;
  max_age_seconds: number;
  uncertainty_output?: number | null;
};
export type LFOSourceSpec = {
  type: "lfo";
  id: string;
  name?: string;
  waveform:
    "sine" | "triangle" | "saw" | "ramp_down" | "square" | "sample_hold";
  period_seconds: number | null;
  period_steps: number | null;
  phase: number;
  pulse_width: number;
  seed: number;
};
export type RandomSourceSpec = {
  type: "random";
  id: string;
  name?: string;
  distribution: "uniform" | "gaussian" | "walk";
  seed: number;
  rate_every_steps: number | null;
  rate_every_seconds: number | null;
  smoothing: number;
  walk_step: number;
};
export type SequencerSourceSpec = {
  type: "sequencer";
  id: string;
  name?: string;
  values: number[];
  step_length_steps: number | null;
  step_length_seconds: number | null;
  loop: "forward" | "pingpong" | "once_hold";
  interpolate: "none" | "linear" | "smooth";
  swing: number;
};
/**
 * A deterministic modulator: an expression over the feedback dictionary. A
 * model-backed kind was considered and retired — its whole input was a handful of
 * numbers, which an expression maps reproducibly and without spending budget.
 */
export type AgentSourceSpec = {
  type: "agent";
  id: string;
  name?: string;
  kind: "function";
  expression: string;
  every_n_steps: number;
  /** Held when an expression cannot be evaluated for these inputs. */
  fallback: number;
};
export type SourceSpec =
  | CosmicSourceSpec
  | LFOSourceSpec
  | RandomSourceSpec
  | SequencerSourceSpec
  | AgentSourceSpec;

export type RouteSpec = {
  id: string;
  source_id: string;
  destination: string;
  amount: number;
  offset: number;
  curve: string;
  slew_seconds: number;
  mode: "set" | "add" | "multiply";
  gate: number;
  edge: "level" | "rising" | "falling" | "both";
  hold_samples: number;
  combine: "sum" | "last";
  options: string[] | null;
};

export type ModulationPlan = {
  enabled: boolean;
  clock: ClockSpec;
  sources: SourceSpec[];
  routes: RouteSpec[];
  notes: string;
};

export type DestinationSpec = {
  id: string;
  shape: "number" | "choice" | "switch" | "gate" | "text";
  group: string;
  label: string;
  requires?: string | null;
  min?: number;
  max?: number;
  step?: number;
  integer?: boolean;
  options?: string[];
};

export type Sampled = { value: number | null; basis: string };

export type ModulationCatalogEntry = DestinationSpec & { options?: string[] };

export type ModulationCatalog = {
  contract: string;
  /** Owners whose catalogs could not be read; their option lists are empty, not offered. */
  unavailable?: string[];
  destinations: ModulationCatalogEntry[];
  /** Numeric source parameters another source may drive, with their ranges. */
  parameters: Record<string, Record<string, [number, number]>>;
  choices: {
    radios: { id: string; name: string }[];
    cosmic_signals: { id: string; label: string; unit: string }[];
    /** One entry per signal (a provider may publish several); what a cosmic modulation source reads. */
    cosmic_readings?: {
      id: string;
      label: string;
      unit: string;
      source: string;
    }[];
    library: { key: string; title: string }[];
    specialists: { id: string; name: string; available: boolean }[];
    generators: {
      id: string;
      available: boolean;
      min_duration: number | null;
      max_duration: number | null;
    }[];
  };
};

/** A sample record as the engine emits it (`monitoring/state` and `/preview`). */
export type SampleRecord = {
  source_id: string;
  type: string;
  t: number;
  cycle: number;
  step: number;
  value: number | null;
  basis: string;
  stale: boolean;
  status?: "applied" | "held" | "skipped" | "uncertainty" | "refused";
  raw?: number | null;
};

export type EngineSnapshot = {
  program_id: string;
  enabled: boolean;
  samples: SampleRecord[];
  history: SampleRecord[];
};

export type PreviewPoint = { t: number; steps: number; value: number | null };

export type PreviewResponse = {
  contract: string;
  horizon_seconds: number;
  resolution: number;
  /** Which clock the preview advanced its step-counted sources on. */
  steps_basis?: string;
  sources: { source_id: string; points: PreviewPoint[] }[];
  options?: Record<string, any>;
  applied?: {
    destination: string;
    from: unknown;
    to: unknown;
    routes: string[];
  }[];
  skipped?: { route_id: string | null; destination: string; reason: string }[];
};

const SOURCE_TYPES = ["cosmic", "lfo", "random", "sequencer", "agent"];

/**
 * Make a stored draft loadable. Browser storage and saved plans outlive schema
 * changes, so unknown source types, sources the retired model-backed kind left
 * behind, and routes pointing at sources that no longer exist are dropped rather
 * than carried into a submission Khipu would refuse.
 */
export function sanitizeModulation(value: unknown): ModulationPlan | null {
  const draft = value as Partial<ModulationPlan> | null;
  if (
    !draft ||
    typeof draft.enabled !== "boolean" ||
    !Array.isArray(draft.sources) ||
    !Array.isArray(draft.routes)
  )
    return null;
  const sources = draft.sources.filter((source) => {
    const row = source as Partial<SourceSpec> & { kind?: string };
    if (
      typeof row?.id !== "string" ||
      !SOURCE_TYPES.includes(row.type as string)
    )
      return false;
    return row.type !== "agent" || row.kind === "function";
  });
  const known = new Set(sources.map((source) => source.id));
  const routes = draft.routes.filter((route) => {
    const row = route as Partial<RouteSpec>;
    return (
      typeof row?.id === "string" &&
      typeof row.destination === "string" &&
      typeof row.source_id === "string" &&
      known.has(row.source_id)
    );
  });
  return { ...emptyModulation(), ...draft, sources, routes };
}

export const emptyModulation = (): ModulationPlan => ({
  enabled: false,
  clock: { heartbeat_seconds: 1, start_phase_reset: true },
  sources: [],
  routes: [],
  notes: "",
});

export const clamp = (value: number, low = 0, high = 1) =>
  Math.max(low, Math.min(high, value));

/** Python `%g` with six significant digits, for basis strings. */
function formatG(value: number): string {
  const exponent = Math.floor(Math.log10(Math.abs(value)));
  if (exponent < -4 || exponent >= 6) return value.toExponential(5);
  let text = value.toPrecision(6);
  if (text.includes(".")) text = text.replace(/\.?0+$/, "");
  return text;
}

export function lfoValue(
  spec: LFOSourceSpec,
  seconds: number,
  steps: number,
): Sampled {
  const period = spec.period_seconds ?? spec.period_steps;
  if (period == null)
    return { value: null, basis: `${spec.waveform} · no period set` };
  const clock = spec.period_seconds != null ? seconds : steps;
  const position = clock / period + spec.phase;
  const phase = position % 1;
  let value: number | null;
  if (spec.waveform === "sine")
    value = 0.5 + 0.5 * Math.sin(2 * Math.PI * phase);
  else if (spec.waveform === "triangle")
    value = phase < 0.5 ? 2 * phase : 2 - 2 * phase;
  else if (spec.waveform === "saw") value = phase;
  else if (spec.waveform === "ramp_down") value = 1 - phase;
  else if (spec.waveform === "square") value = phase < spec.pulse_width ? 1 : 0;
  else
    return {
      value: null,
      basis: `${spec.waveform} · period ${formatG(period)}${
        spec.period_seconds != null ? "s" : " steps"
      } · phase ${phase.toFixed(3)} · evaluated by Khipu`,
    };
  return {
    value: clamp(value),
    basis: `${spec.waveform} · period ${formatG(period)}${
      spec.period_seconds != null ? "s" : " steps"
    } · phase ${phase.toFixed(3)}`,
  };
}

function pingpong(index: number, count: number): number {
  if (count === 1) return 0;
  const period = 2 * count - 2;
  const position = index % period;
  return position < count ? position : period - position;
}

export function sequencerValue(
  spec: SequencerSourceSpec,
  seconds: number,
  steps: number,
): Sampled {
  const inSteps = spec.step_length_steps != null;
  const length = inSteps ? spec.step_length_steps : spec.step_length_seconds;
  if (length == null)
    return { value: null, basis: `${spec.loop} · no step length set` };
  let position = Math.max(0, inSteps ? steps : seconds) / length;
  if (spec.swing > 0 && inSteps) {
    const pair = Math.floor(position / 2);
    const local = position % 2;
    const first = 1 + spec.swing;
    position =
      local < first
        ? pair * 2 + local / first
        : pair * 2 + 1 + (local - first) / (1 - spec.swing);
  }
  const ordinal = Math.floor(position);
  let fraction = position - ordinal;
  const count = spec.values.length;
  let index: number;
  let following: number;
  if (spec.loop === "once_hold") {
    index = Math.min(ordinal, count - 1);
    following = Math.min(index + 1, count - 1);
    if (ordinal >= count - 1) fraction = 0;
  } else if (spec.loop === "pingpong") {
    index = pingpong(ordinal, count);
    following = pingpong(ordinal + 1, count);
  } else {
    index = ordinal % count;
    following = (ordinal + 1) % count;
  }
  let value = spec.values[index];
  if (spec.interpolate !== "none" && following !== index) {
    const weight =
      spec.interpolate === "smooth"
        ? fraction * fraction * (3 - 2 * fraction)
        : fraction;
    value = value + (spec.values[following] - value) * weight;
  }
  return {
    value: clamp(value),
    basis: `${spec.loop} · step ${index + 1}/${count} · ${spec.interpolate} · length in ${
      inSteps ? "steps" : "s"
    }`,
  };
}

export function curveValue(curve: string, value: number): number {
  if (curve === "exp") return value * value;
  if (curve === "log") return Math.sqrt(Math.max(0, value));
  if (curve.startsWith("steps:")) {
    const levels = Number(curve.slice(6));
    return clamp(Math.floor(clamp(value) * levels) / (levels - 1));
  }
  return value;
}

export function slewValue(
  previous: number | null,
  target: number,
  dt: number,
  seconds: number,
): number {
  if (previous === null || seconds <= 0 || dt <= 0) return target;
  return previous + (target - previous) * (1 - Math.exp(-dt / seconds));
}

/**
 * Map one source value onto one destination. Numeric destinations return the
 * *delta* from `base`, exactly as the server does; choices return the option
 * string; switches return the level.
 */
export function mapValue(
  route: RouteSpec,
  value: number,
  destination: DestinationSpec,
  base?: number | null,
): number | string | boolean | null {
  const signal =
    curveValue(route.curve, clamp(value)) * route.amount + route.offset;
  if (destination.shape === "number") {
    const min = destination.min ?? 0;
    const max = destination.max ?? 1;
    const span = max - min;
    const baseValue =
      typeof base === "number" && Number.isFinite(base) ? base : 0;
    if (route.mode === "add") return signal * span;
    if (route.mode === "multiply") return baseValue * signal - baseValue;
    return min + clamp(signal) * span - baseValue;
  }
  if (destination.shape === "choice" || destination.shape === "text") {
    const options = route.options || [];
    if (!options.length) return null;
    return options[
      Math.min(
        options.length - 1,
        Math.max(0, Math.floor(clamp(signal) * options.length)),
      )
    ];
  }
  return clamp(signal) >= route.gate;
}

export function describeSource(sample: {
  value: number | null;
  basis: string;
}): string {
  if (sample.value == null) return `— · ${sample.basis}`;
  return `${sample.value.toFixed(2)} · ${sample.basis}`;
}
