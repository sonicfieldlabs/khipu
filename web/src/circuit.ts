/**
 * A circuit: a routed situated loop over live stations (Khipu `circuit.py`). The run carries
 * its rules as `options.circuit`; these are the types Khipu's pages read and write, and the
 * words they use for its moves.
 */
import { scoped } from "./api";

export type CircuitPattern =
  "least_recent" | "round_robin" | "novelty" | "daylight";

export type CircuitScoreRef = {
  title: string;
  purpose: "local" | "publication";
  score_sha256: string;
  orientation_sha256: string;
  policy_sha256: string;
};

/** `RunOptions.circuit` (`StationRules`): the same fields, the same bounds. */
export type CircuitSettings = {
  enabled: boolean;
  stations: string[];
  dwell_min: number;
  dwell_max: number;
  cooldown: number;
  pattern: CircuitPattern;
  max_depth: number;
  frame: string | null;
  allow_speech_content: boolean;
  sounding: boolean;
  max_failures: number;
  session_windows: number;
  session_hours: number;
  score?: CircuitScoreRef | null;
};

export const initialCircuit: CircuitSettings = {
  enabled: false,
  stations: [],
  dwell_min: 2,
  dwell_max: 4,
  cooldown: 6,
  pattern: "least_recent",
  max_depth: 2,
  frame: null,
  allow_speech_content: false,
  sounding: true,
  max_failures: 3,
  session_windows: 0,
  session_hours: 0,
};

export const BOUNDS = {
  dwell_min: [1, 12],
  dwell_max: [1, 24],
  cooldown: [0, 64],
  max_depth: [0, 4],
  max_failures: [1, 12],
  session_windows: [0, 5000],
  session_hours: [0, 72],
} as const satisfies Record<string, readonly [number, number]>;

export const PATTERNS: [CircuitPattern, string, string][] = [
  ["least_recent", "Least recent", "The station heard longest ago comes next."],
  ["round_robin", "Round robin", "The stations in their listed order."],
  [
    "novelty",
    "Novelty",
    "The station that may still say something new: never heard, then the fewest repeated or declined accounts.",
  ],
  [
    "daylight",
    "Daylight",
    "Stations where it is day (07:00 to 19:00 local, by the registry's time zones) first.",
  ],
];

/** One station a circuit may visit (`khipu/circuit-stations/v1`). */
export type CircuitStation = {
  id: string;
  name: string;
  place: string;
  time_zone: string | null;
  kind: string | null;
  state: "admitted" | "candidate" | "unchecked" | "excluded";
  tier: string | null;
  checked_at: string | null;
  analysis: boolean;
  analysis_reason: string | null;
  capture: boolean | null;
  capture_reason: string | null;
  lease: boolean | null;
  lease_reason: string | null;
  lease_seconds: number | null;
  publication: boolean;
};

export type CircuitStations = {
  contract: "khipu/circuit-stations/v1";
  stations: CircuitStation[];
  oida_connected: boolean;
};

/** `khipu/circuit-readiness/v1`: whether the run's circuit can run, and what it will not do. */
export type CircuitReadiness = {
  contract: "khipu/circuit-readiness/v1";
  status: "off" | "ready" | "limited" | "refused";
  cannot: string[];
  will_not: string[];
  stations: {
    id: string;
    known: boolean;
    name?: string;
    capture?: boolean | null;
    lease?: boolean | null;
  }[];
  decider?: {
    provider_id: string | null;
    fallback_provider_id: string | null;
  };
  session?: { windows: number; hours: number };
};

export type CircuitMove = {
  index: number;
  at: string | null;
  action: string;
  status: string | null;
  move: string | null;
  layer: string | null;
  depth: number | null;
  ear: string | null;
  confidence: string | null;
  decider: string | null;
  reasoning: string | null;
  alternative_reading: string | null;
  station: string | null;
  station_label: string | null;
  route: string | null;
  listening_mode: string | null;
  model: string | null;
  held: boolean;
  released: string | null;
  record_id: string | null;
  from_record_id: string | null;
  sounding: { model: string | null; sounds: (string | null)[] } | null;
};

/** `khipu/circuit-chain/v1`: what a chain kept of its circuit. */
export type ChainCircuit = {
  contract: "khipu/circuit-chain/v1";
  chain_id: string;
  status: string | null;
  rules: Partial<CircuitSettings>;
  score: CircuitScoreRef | null;
  memory: {
    session_id: string | null;
    revision: number | null;
    unsynced: boolean | null;
    listenings: number | null;
    windows: number | null;
    current_source: string | null;
  };
  moves: CircuitMove[];
  counts: Record<string, number>;
  held_windows: {
    sha256: string | null;
    status: string | null;
    reason: string | null;
    listenings: number;
    audio_deleted: boolean | null;
    ended_at: string | null;
  }[];
  station_failures: {
    station: string | null;
    at: string | null;
    error: string | null;
    cooled_until_window: number | null;
    in_a_row: number | null;
  }[];
  not_offered: { actions: string[] | null; reason: string | null }[];
  ended: { step_bound: boolean; session_bound: boolean; reason: string | null };
  session: {
    id: string;
    chains: string[];
    windows: number | null;
    listenings?: number | null;
    ended_by: string | null;
  } | null;
};

export type RunMemoryView = {
  contract: "khipu/run-memory-view/v1";
  session_id: string;
  memory: {
    revision?: number;
    totals?: {
      windows?: number;
      steps?: number;
      moves?: Record<string, number>;
      layers?: Record<string, number>;
    };
    sources?: Record<
      string,
      {
        windows?: number;
        visits?: number;
        declined?: number;
        repeated?: number;
      }
    >;
  } | null;
  steps: unknown[];
  navigator: string | null;
};

/** The words History and the Station use for a move. */
export const MOVE_WORDS: Record<string, string> = {
  relisten_same: "Heard the window again",
  switch_source: "Moved to a station",
  new_fragment: "Heard a new window",
  sound: "Sounded",
  hear_sounding: "Heard the sounding",
  analyze: "Analysed",
  reason: "Reasoned",
  retrieve: "Retrieved memories",
  stop: "Stopped",
};

export const LAYER_WORDS: Record<string, string> = {
  general: "general",
  focused: "focused",
  corrective: "corrective",
  sounding: "sounding",
  recall: "recall",
  closing: "closing",
};

/** An AKOÚŌ mode id as words: `signal-inspection-listening` → "signal inspection". */
export const ear = (id: string | null | undefined) =>
  id ? id.replace(/-listening$/, "").replace(/-/g, " ") : "—";

const controlApi = scoped("/api/owner/control/", "Control is unavailable");
const reasoningApi = scoped(
  "/api/owner/reasoning/",
  "Reasoning is unavailable",
);
const memoryApi = scoped("/api/owner/memory/", "Memory is unavailable");

export const circuitStations = (signal?: AbortSignal) =>
  controlApi<CircuitStations>("circuit/stations", { signal });

export const circuitReadiness = (options: unknown, signal?: AbortSignal) =>
  controlApi<{ status: string; circuit?: CircuitReadiness }>("plan/preview", {
    body: options,
    signal,
  }).then((preview) => preview.circuit ?? null);

export type LoadedScore = CircuitScoreRef & {
  contract: "khipu/circuit-score-load/v1";
  options: {
    source: Record<string, unknown>;
    decision: Record<string, unknown>;
    circuit: CircuitSettings;
    [key: string]: unknown;
  };
};

export const loadCircuitScore = (text: string) =>
  controlApi<LoadedScore>("circuit/score", { body: { text } });

export const chainCircuit = (chainId: string, signal?: AbortSignal) =>
  reasoningApi<ChainCircuit>(`chains/${encodeURIComponent(chainId)}/circuit`, {
    signal,
  });

export const runMemory = (sessionId: string, signal?: AbortSignal) =>
  memoryApi<RunMemoryView>(`runs/${encodeURIComponent(sessionId)}`, {
    signal,
  });

/** The circuit a run would carry: clamped to its bounds, dwell ordered. */
export function circuitSettings(value: Partial<CircuitSettings> | undefined) {
  const v = { ...initialCircuit, ...(value ?? {}) };
  const clamp = (key: keyof typeof BOUNDS, n: number) => {
    const [low, high] = BOUNDS[key];
    return Math.min(high, Math.max(low, Number.isFinite(n) ? n : low));
  };
  const out: CircuitSettings = {
    ...v,
    stations: [...new Set(v.stations)].slice(0, 64),
    dwell_min: clamp("dwell_min", Math.round(v.dwell_min)),
    dwell_max: clamp("dwell_max", Math.round(v.dwell_max)),
    cooldown: clamp("cooldown", Math.round(v.cooldown)),
    max_depth: clamp("max_depth", Math.round(v.max_depth)),
    max_failures: clamp("max_failures", Math.round(v.max_failures)),
    session_windows: clamp("session_windows", Math.round(v.session_windows)),
    session_hours: clamp("session_hours", v.session_hours),
  };
  if (out.dwell_max < out.dwell_min) out.dwell_max = out.dwell_min;
  if (!out.score) delete out.score;
  return out;
}
