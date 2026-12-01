/**
 * The Station's state is a reduction of events, nothing else.
 *
 * Applying the same event twice changes nothing, so a live feed delivered in
 * pages, a retried page, and a complete timeline replayed at once all arrive at
 * the same state. The reducer derives what is visible; it adds nothing to the
 * evidence and infers no relation an event does not name.
 */
import type { Fact, StationEvent } from "../contracts/types.ts";

export type Ref = Record<string, string | number>;

export interface LaneState {
  lane: string;
  run?: string;
  program?: string;
  swarm?: string;
  stage?: string;
  stageState?: "admitted" | "started" | "completed" | "ended";
  runStatus?: string;
  sourceKey?: string;
  routePreset?: string;
  listeningMode?: string;
  windowSeconds?: number;
  retention?: string;
  /** Where the source's label can be asked for; the label itself is content. */
  sourceRef?: Ref;
  lastAt?: string;
}

export interface SourceState {
  key: string;
  /** Audio is sound admitted to be listened to; control is a signal that changes options. */
  traffic: "audio" | "control";
  /** Admitted as a run's source, offered by a discovery provider, or a control signal. */
  origin: "admitted" | "discovery" | "control";
  label: string;
  uses: number;
  lastAt?: string;
}

export interface RecordState {
  id: string;
  ordinal: number;
  /** Whether the ordinal is Khipu's workspace ordinal or only this view's order. */
  ordinalScope: "workspace" | "view";
  at?: string;
  listeningCount?: number;
  absences?: number;
  disagreements?: number;
  sourceType?: string;
  basis: StationEvent["basis"];
  summaryRef?: Ref;
  /** Khipu's latest word on whether the record is readable. */
  visibility: "available" | "withheld";
}

export interface SoundState {
  alias: string;
  at?: string;
  durationSeconds?: number;
  provider?: string;
  model?: string;
  run?: string;
  records: string[];
  parents: string[];
  audioKey?: string;
  /** From GERM's own kind: made by the stack, or a listening's input. */
  role: "output" | "input" | "other";
  /** The owner's kind, e.g. `recording`, or `research_sample` for radio input Oída kept locally. */
  kind?: string;
  /** When the owner deletes it; set for research samples. */
  expiresAt?: string;
  titleRef?: Ref;
}

export interface GraphNode {
  id: string;
  kind: string;
  status?: string;
  at?: string;
  stub: boolean;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  edgeType: string;
  traffic?: string;
  basis?: string;
}

export interface ProgramState {
  id: string;
  kind: string;
  status?: string;
  cycle?: number;
  step?: number;
  cyclesPlanned?: number;
  swarm?: string;
  startedAt?: string;
  ended: boolean;
}

export interface StationState {
  seen: Set<string>;
  events: StationEvent[];
  lanes: Map<string, LaneState>;
  sources: Map<string, SourceState>;
  runSource: Map<string, string>;
  records: Map<string, RecordState>;
  sounds: Map<string, SoundState>;
  nodes: Map<string, GraphNode>;
  edges: Map<string, GraphEdge>;
  programs: Map<string, ProgramState>;
  latest?: { stage: string; family: string; lane?: string; at?: string };
  transportMode?: string;
  lastAt?: string;
  counts: {
    events: number;
    failures: number;
    decisions: number;
    relistens: number;
    reuses: number;
    passes: number;
    records: number;
    sounds: number;
  };
}

export function createState(): StationState {
  return {
    seen: new Set(),
    events: [],
    lanes: new Map(),
    sources: new Map(),
    runSource: new Map(),
    records: new Map(),
    sounds: new Map(),
    nodes: new Map(),
    edges: new Map(),
    programs: new Map(),
    counts: {
      events: 0,
      failures: 0,
      decisions: 0,
      relistens: 0,
      reuses: 0,
      passes: 0,
      records: 0,
      sounds: 0,
    },
  };
}

const FAILED = new Set(["failed", "refused", "interrupted", "exhausted"]);

/** A terminal failure, counted once, as Khipu counts it. */
export function isFailure(event: StationEvent): boolean {
  const kind = event.kind;
  return (
    kind.endsWith(".failed") ||
    kind.endsWith(".refused") ||
    kind.endsWith("_failed") ||
    (kind.endsWith(".ended") && FAILED.has(event.status ?? ""))
  );
}

const str = (value: Fact | undefined) =>
  typeof value === "string" ? value : undefined;
const num = (value: Fact | undefined) =>
  typeof value === "number" ? value : undefined;
const list = (value: string | string[] | undefined) =>
  Array.isArray(value) ? value : [];
const ref = (event: StationEvent, key: string) => {
  const value = event.refs?.[key];
  return typeof value === "string" ? value : undefined;
};

function lane(
  state: StationState,
  name: string | undefined,
): LaneState | undefined {
  if (!name) return undefined;
  let value = state.lanes.get(name);
  if (!value) {
    value = { lane: name };
    state.lanes.set(name, value);
  }
  return value;
}

function useSource(
  state: StationState,
  key: string,
  traffic: SourceState["traffic"],
  label: string,
  at?: string,
) {
  const origin = key.startsWith("provider:")
    ? "discovery"
    : key.startsWith("control:")
      ? "control"
      : "admitted";
  const source = state.sources.get(key) ?? {
    key,
    traffic,
    origin,
    label,
    uses: 0,
  };
  source.uses += 1;
  if (at && (!source.lastAt || at > source.lastAt)) source.lastAt = at;
  state.sources.set(key, source);
}

export function applyEvent(
  state: StationState,
  event: StationEvent,
): StationState {
  if (state.seen.has(event.id)) return state;
  state.seen.add(event.id);
  state.events.push(event);
  const at = event.order_at;
  if (at && (!state.lastAt || at > state.lastAt)) state.lastAt = at;
  state.counts.events += 1;
  if (isFailure(event)) state.counts.failures += 1;
  const facts = event.facts ?? {};
  const current = lane(state, event.actor?.lane);
  if (current && at) current.lastAt = at;
  const run = ref(event, "run");

  switch (event.kind) {
    case "run.admitted": {
      const kind = str(facts.source_kind) ?? "unknown";
      const key = `source:${kind}`;
      useSource(state, key, "audio", kind, at);
      if (run) state.runSource.set(run, key);
      if (current) {
        Object.assign(current, {
          run,
          program: ref(event, "program"),
          swarm: ref(event, "swarm"),
          stage: "source",
          stageState: "admitted",
          runStatus: undefined,
          sourceKey: key,
          routePreset: str(facts.route_preset),
          listeningMode: str(facts.listening_mode),
          windowSeconds: num(facts.window_seconds),
          retention: str(facts.retention_mode),
          sourceRef: event.content_ref,
        });
      }
      break;
    }
    case "run.stage_started":
    case "run.stage_completed": {
      const stage = str(facts.stage) ?? "unknown";
      if (current && (!current.run || current.run === run)) {
        current.stage = stage;
        current.stageState =
          event.kind === "run.stage_started" ? "started" : "completed";
      }
      state.latest = {
        stage,
        family: event.family,
        lane: event.actor?.lane,
        at,
      };
      break;
    }
    case "listening.account_retained":
      state.counts.passes += num(facts.passes) ?? 0;
      break;
    case "listening.analysis_reused":
      state.counts.reuses += 1;
      break;
    case "listening.circuit_move": {
      // A circuit that hears a new window of a station: that station is the source in use.
      const station = str(facts.station);
      if (station && facts.new_window === true) {
        const key = `station:${station}`;
        useSource(state, key, "audio", station, at);
        if (current) current.sourceKey = key;
      }
      break;
    }
    case "listening.relisten":
      state.counts.relistens += 1;
      break;
    case "reasoning.decision_completed":
      state.counts.decisions += 1;
      break;
    case "signal.candidate_found": {
      const provider = str(facts.provider) ?? "unknown";
      useSource(state, `provider:${provider}`, "audio", provider, at);
      break;
    }
    case "operation.started": {
      const kind = str(facts.source_kind);
      if (kind && !run) useSource(state, `source:${kind}`, "audio", kind, at);
      // A listening started from Khipu's Listening panel is an operation, not a run.
      if (!run && str(facts.operation_kind) === "listening" && current) {
        Object.assign(current, {
          run: `op:${event.subject.id}`,
          program: undefined,
          swarm: undefined,
          stage: "listening",
          stageState: "started",
          runStatus: undefined,
          sourceKey: kind ? `source:${kind}` : undefined,
          routePreset: str(facts.modality),
          listeningMode: undefined,
          windowSeconds: num(facts.window_seconds),
          retention: undefined,
          sourceRef: event.content_ref,
        });
      }
      break;
    }
    case "operation.completed":
    case "operation.failed":
    case "operation.ended":
      if (current && current.run === `op:${event.subject.id}`) {
        current.stageState = "ended";
        current.runStatus = event.status;
      }
      break;
    case "transport.mode":
      state.transportMode = str(facts.mode);
      break;
    case "memory.record_withheld":
    case "memory.record_available": {
      const record = state.records.get(
        ref(event, "record") ?? event.subject.id,
      );
      if (record)
        record.visibility =
          event.kind === "memory.record_withheld" ? "withheld" : "available";
      break;
    }
    case "modulation.applied":
      useSource(state, "control:modulation", "control", "modulation", at);
      break;
    case "program.started":
      state.programs.set(event.subject.id, {
        id: event.subject.id,
        kind: str(facts.program_kind) ?? event.subject.kind,
        status: "running",
        cyclesPlanned: num(facts.cycles_planned),
        swarm: ref(event, "swarm"),
        startedAt: event.clock?.at ?? at,
        ended: false,
      });
      break;
    case "program.step": {
      const program = state.programs.get(event.subject.id);
      if (program)
        Object.assign(program, {
          cycle: num(facts.cycle),
          step: num(facts.step),
        });
      break;
    }
    case "program.ended": {
      const program = state.programs.get(event.subject.id);
      if (program)
        Object.assign(program, { ended: true, status: event.status });
      break;
    }
    case "memory.record_retained": {
      const id = ref(event, "record") ?? event.subject.id;
      if (!state.records.has(id)) {
        const workspace = num(facts.ordinal);
        state.records.set(id, {
          id,
          ordinal: workspace ?? state.records.size + 1,
          ordinalScope: workspace === undefined ? "view" : "workspace",
          at: event.clock?.at ?? at,
          listeningCount: num(facts.listening_count),
          absences: num(facts.honest_absence_count),
          disagreements: num(facts.disagreement_count),
          sourceType: str(facts.source_type),
          basis: event.basis,
          summaryRef: event.content_ref,
          visibility: "available",
        });
        state.counts.records = state.records.size;
      }
      break;
    }
    case "sounding.rendered":
    case "sounding.available": {
      const alias = ref(event, "sound") ?? event.subject.id;
      if (!state.sounds.has(alias)) {
        state.sounds.set(alias, {
          alias,
          at: event.clock?.at ?? at,
          durationSeconds: num(facts.duration_seconds),
          provider: event.actor?.deployment?.provider,
          model: event.actor?.deployment?.model,
          run,
          records: list(event.refs?.records),
          parents: list(event.refs?.parents),
          audioKey: str(facts.audio_key),
          role: roleOf(
            str(facts.sound_role),
            str(facts.sound_kind),
            event.kind,
          ),
          kind: str(facts.sound_kind),
          expiresAt: str(facts.expires_at),
          titleRef: event.content_ref,
        });
        state.counts.sounds = state.sounds.size;
      }
      break;
    }
    case "graph.node_added":
      state.nodes.set(event.subject.id, {
        id: event.subject.id,
        kind: str(facts.node_kind) ?? "unknown",
        status: event.status,
        at,
        stub: facts.stub === true,
      });
      break;
    case "graph.edge_added": {
      const source = str(facts.source);
      const target = str(facts.target);
      if (source && target)
        state.edges.set(event.subject.id, {
          id: event.subject.id,
          source,
          target,
          edgeType: str(facts.edge_type) ?? "unknown",
          traffic: str(facts.traffic_type),
          basis: str(facts.edge_basis),
        });
      break;
    }
    default:
      if (
        event.kind.startsWith("run.") &&
        current &&
        (!current.run || current.run === run)
      ) {
        current.stageState = "ended";
        current.runStatus = event.status;
      }
  }
  return state;
}

function roleOf(
  role: string | undefined,
  kind: string | undefined,
  eventKind: string,
): SoundState["role"] {
  if (role === "output" || role === "input" || role === "other") return role;
  // A sound a run rendered is output even when the event predates sound_role.
  if (
    eventKind === "sounding.rendered" ||
    kind === "generated" ||
    kind === "output"
  )
    return "output";
  return ["recording", "upload", "import", "discovery"].includes(kind ?? "")
    ? "input"
    : "other";
}

/** The retained input excerpt of a record, when the library lists one. */
export const inputFor = (state: StationState, record: string) =>
  [...state.sounds.values()].find(
    (sound) => sound.role === "input" && sound.records.includes(record),
  );

export function reduceEvents(events: Iterable<StationEvent>): StationState {
  const state = createState();
  for (const event of events) applyEvent(state, event);
  return state;
}

/** Programs that have started and not ended by the cursor. */
export const activePrograms = (state: StationState) =>
  [...state.programs.values()].filter((program) => !program.ended);
