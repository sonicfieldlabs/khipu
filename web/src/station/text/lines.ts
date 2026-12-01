/**
 * One log line per event, in the Station's own words.
 *
 * Every line here is a template filled from an event's typed facts. It is ours,
 * and the interface styles it as ours. A line never states what a listener heard:
 * that is the record's text, which Khipu shares separately and the Station quotes.
 */
import type { StationEvent } from "../contracts/types.ts";
import { isFailure, type StationState } from "../store/reduce.ts";

export interface Line {
  id: string;
  tag: string;
  text: string;
  /** The clock that placed the line, and whether it is the event's own. */
  at?: string;
  placedByOwnClock: boolean;
  basis: StationEvent["basis"];
  tone: "plain" | "failure" | "muted";
  family: StationEvent["family"];
  run?: string;
  event: StationEvent;
}

const s = (value: unknown) =>
  typeof value === "string" && value ? value : undefined;
const n = (value: unknown) => (typeof value === "number" ? value : undefined);
const join = (...parts: (string | undefined | false)[]) =>
  parts.filter(Boolean).join(" · ");
const seconds = (ms: unknown) =>
  typeof ms === "number"
    ? `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`
    : undefined;
const plural = (count: number | undefined, word: string) =>
  count === undefined
    ? undefined
    : `${count} ${count === 1 ? word : word.endsWith("y") && !/[aeiou]y$/.test(word) ? `${word.slice(0, -1)}ies` : `${word}s`}`;

/** A circuit's move words; a word this core does not know reads as "Circuit move". */
const CIRCUIT_MOVE: Record<string, string> = {
  relisten_same: "Heard the window again",
  switch_source: "Moved to a station",
  new_fragment: "Heard a new window",
  sound: "Sounded",
  analyze: "Analysed",
  reason: "Reasoned",
  retrieve: "Retrieved memories",
  stop: "Stopped",
};

function tagFor(event: StationEvent): string {
  const role = event.actor?.role;
  if (role === "listener") return event.actor?.lane ?? "listener";
  if (role === "coordinator")
    return event.subject.kind === "swarm" ? "swarm" : event.subject.kind;
  if (role === "owner") return s(event.facts?.owner) ?? "owner";
  if (event.family === "transport") return event.actor?.lane ?? "khipu";
  return role ?? event.family;
}

function ordinal(state: StationState, id: unknown) {
  const record = typeof id === "string" ? state.records.get(id) : undefined;
  return record ? `#${record.ordinal}` : "a memory outside this view";
}

function describe(event: StationEvent, state: StationState): string {
  const f = event.facts ?? {};
  const model = event.actor?.deployment?.model;
  const provider = event.actor?.deployment?.provider;
  switch (event.kind) {
    case "run.admitted":
      return join(
        "Source admitted",
        s(f.source_kind),
        s(f.route_preset),
        s(f.listening_mode),
        n(f.window_seconds) !== undefined && `${f.window_seconds} s window`,
        s(f.retention_mode),
      );
    case "run.stage_started":
      return `${s(f.stage) ?? "stage"} under way${f.waiting ? " (waiting for shared hardware)" : ""}`;
    case "run.stage_completed":
      return join(`${s(f.stage) ?? "stage"} done`, seconds(f.latency_ms));
    case "listening.account_retained":
      return n(f.passes)
        ? join(
            "Account retained",
            `${plural(n(f.passes), "pass")} by ${(f.models as string[] | undefined)?.join(", ") || "an unnamed model"}`,
          )
        : "Account retained · no model pass recorded (DSP route or not stated)";
    case "listening.analysis_reused":
      return "Reused another run's analysis · one analysis, not independent corroboration";
    case "listening.relisten":
    case "listening.move":
      return join(
        "Re-listening",
        s(f.listening_mode),
        s(f.route_preset),
        model,
      );
    case "listening.generated_review":
      return "Listening to the generated sound as a new subject";
    // A circuit's moves (13 November 2026): the move, its layer and ear, and who decided.
    case "listening.circuit_move":
      return join(
        CIRCUIT_MOVE[s(f.move) ?? ""] ?? "Circuit move",
        s(f.station),
        s(f.layer),
        s(f.ear)
          ?.replace(/-listening$/, "")
          .replace(/-/g, " "),
        s(f.confidence) && `${f.confidence} confidence`,
        f.held === true && "held window",
        provider && `decided by ${provider}`,
      );
    case "listening.window_released":
      return join(
        "Held window released",
        plural(n(f.listenings), "listening"),
        f.audio_deleted === true
          ? "audio deleted"
          : f.audio_deleted === false
            ? "audio not deleted"
            : undefined,
      );
    case "memory.acoustic_hypothesis":
      return `${plural(n(f.candidates), "acoustic resemblance")} (inferred, not identity)`;
    case "reasoning.decision_requested":
      return join(
        "Decision requested",
        plural(n(f.compared), "compared memory"),
        plural(n(f.context_sources), "context source"),
      );
    case "reasoning.decision_completed":
      return join(
        `Decided: ${s(f.action) ?? "undetermined"}`,
        provider && model ? `${provider} / ${model}` : (provider ?? model),
        seconds(f.latency_ms),
      );
    case "routing.admitted":
      return join("Router admitted", s(f.action), provider);
    case "routing.refused":
      return join("Router refused", s(f.action), provider);
    case "memory.record_retained": {
      const record = state.records.get(
        typeof event.refs?.record === "string" ? event.refs.record : "",
      );
      return join(
        record ? `Memory #${record.ordinal} retained` : "Memory retained",
        plural(n(f.listening_count), "account"),
        plural(n(f.honest_absence_count), "absence"),
      );
    }
    case "memory.landmark":
      return `Landmark: ${ordinal(state, event.refs?.record)}`;
    case "sounding.job_submitted":
      return join("Generation submitted", provider, model, s(f.mode));
    case "sounding.rendered":
    case "sounding.available":
      return join(
        "Sound rendered",
        n(f.duration_seconds) !== undefined && `${f.duration_seconds} s`,
        provider,
        model,
      );
    case "program.started":
      return join(
        `${s(f.program_kind) ?? "Program"} started`,
        s(f.role),
        plural(n(f.cycles_planned), "cycle"),
        plural(n(f.steps_planned), "step"),
      );
    case "program.step":
      return join(
        `cycle ${f.cycle ?? "?"}`,
        `step ${f.step ?? "?"}`,
        event.status,
      );
    case "program.event":
      return join(
        `Program event: ${s(f.event_family) ?? "unknown"}`,
        event.status,
      );
    case "program.ended":
      return join(
        `${event.subject.kind} ${event.status ?? "ended"}`,
        plural(n(f.runs), "run"),
      );
    case "modulation.applied":
      return join(
        "Modulation",
        plural(n(f.applied), "change"),
        (f.destinations as string[] | undefined)?.join(", "),
      );
    case "swarm.started":
      return `Swarm started · ${plural(n(f.agents), "agent")}`;
    case "swarm.agent_joined":
      return `${event.actor?.lane ?? "agent"} joined`;
    case "path.started":
      return join("Attention path opened", s(f.origin));
    case "path.ended":
      return join(
        `Attention path ${event.status ?? "ended"}`,
        f.has_error === true && "error recorded",
      );
    case "discovery.started":
      return "Discovery started";
    case "discovery.ended":
      return join(
        `Discovery ${event.status ?? "ended"}`,
        plural(n(f.candidates), "candidate"),
      );
    case "signal.candidate_found":
      return join("Candidate found", s(f.provider));
    case "signal.candidate_listened":
      return join("Candidate listened to", s(f.provider));
    case "signal.candidate_failed":
      return join("Candidate failed", s(f.provider));
    case "signal.station_cooled":
      return join(
        "Station cooled after a failed capture",
        s(f.station),
        n(f.cooled_until_window) !== undefined &&
          `until window ${f.cooled_until_window}`,
        n(f.failures_in_a_row) !== undefined &&
          `${f.failures_in_a_row} in a row`,
      );
    case "operation.started":
      return join(`${s(f.operation_kind) ?? "operation"} started`, model);
    case "transport.mode":
      return `Transport ${s(f.mode) ?? "changed"}`;
    case "memory.record_withheld":
      return `Memory ${ordinal(state, event.refs?.record)} is now withheld under current policy`;
    case "memory.record_available":
      return `Memory ${ordinal(state, event.refs?.record)} is readable again`;
    case "operation.completed":
    case "operation.failed":
    case "operation.ended":
      return join(
        `${s(f.operation_kind) ?? "operation"} ${event.status ?? "ended"}`,
        seconds(f.latency_ms),
      );
    default:
      if (event.kind.startsWith("run."))
        return join(
          `Run ${event.status ?? "ended"}`,
          f.has_error === true && "error recorded",
          f.recovered === true && "recovered",
        );
      return event.kind;
  }
}

export function lineFor(event: StationEvent, state: StationState): Line {
  return {
    id: event.id,
    tag: tagFor(event),
    text: describe(event, state),
    at: event.order_at,
    placedByOwnClock: event.order_basis === "native_clock",
    basis: event.basis,
    tone: isFailure(event)
      ? "failure"
      : event.kind === "run.stage_completed"
        ? "muted"
        : "plain",
    family: event.family,
    run: typeof event.refs?.run === "string" ? event.refs.run : undefined,
    event,
  };
}

/** Log lines for everything but the graph, which the Memory Map draws. */
export const logLines = (state: StationState): Line[] =>
  state.events
    .filter((event) => event.family !== "graph")
    .map((event) => lineFor(event, state));

/** How an event's shared text is shown: appended as a label, or quoted as the record's words. */
export function contentMode(
  event: StationEvent,
): "label" | "quote" | undefined {
  if (!event.content_ref) return undefined;
  switch (event.kind) {
    case "run.admitted":
    case "operation.started":
    case "signal.candidate_found":
    case "sounding.rendered":
    case "sounding.available":
      return "label";
    case "listening.account_retained":
    case "signal.candidate_listened":
    case "reasoning.decision_completed":
      return "quote";
    default:
      return undefined;
  }
}
