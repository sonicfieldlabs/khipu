/**
 * What Khipu shares with the Listening Station. The vocabulary is Khipu's
 * (`telar/station-event/v1`, `telar/station-timeline/v1`,
 * `telar/station-sessions/v1`); the Station adds nothing to an event.
 */

export const FAMILIES = [
  "signal",
  "listening",
  "processing",
  "reasoning",
  "routing",
  "memory",
  "graph",
  "sounding",
  "program",
  "swarm",
  "modulation",
  "transport",
] as const;
export type Family = (typeof FAMILIES)[number];

export const BASES = [
  "observed_live",
  "reconstructed_from_receipt",
  "deterministic_derived",
] as const;
export type Basis = (typeof BASES)[number];

export const ORDER_BASES = [
  "native_clock",
  "parent_clock",
  "derived_from_related_receipt",
] as const;
export type OrderBasis = (typeof ORDER_BASES)[number];

export const SESSION_KINDS = [
  "run",
  "loop",
  "chain",
  "swarm",
  "attention",
  "discovery",
  "session",
] as const;
export type SessionKind = (typeof SESSION_KINDS)[number];

export type Fact = string | number | boolean | string[];

export interface StationEvent {
  contract: "telar/station-event/v1";
  id: string;
  family: Family;
  kind: string;
  actor?: {
    role?: string;
    lane?: string;
    deployment?: { provider?: string; model?: string };
  };
  subject: { owner: string; kind: string; id: string };
  refs?: Record<string, string | string[]>;
  /** The native clock the receipt recorded. Absent when it recorded none. */
  clock?: { kind: string; at: string };
  /** What placed the event, and on which basis. */
  order_at?: string;
  order_basis?: OrderBasis;
  observed_at?: string;
  basis: Basis;
  status?: string;
  facts?: Record<string, Fact>;
  content_ref?: Record<string, string | number>;
  evidence: { store: string; locator: string };
  position?: number;
}

export interface Lane {
  lane: string;
  role?: string;
  program?: string;
  swarm?: string;
}

export interface Boundary {
  kind: string;
  id: string;
  reason: string;
}

export interface Timeline {
  contract: "telar/station-timeline/v1";
  session: {
    key: string;
    kind: SessionKind;
    id: string;
    status?: string;
    started_at?: string;
    ended_at?: string;
  };
  basis: Basis;
  lanes: Lane[];
  counts: Record<string, number>;
  events: StationEvent[];
  boundaries: Boundary[];
  problems: { locator: string; reason: string }[];
  limits: Record<string, unknown>;
  cannot_establish: string[];
}

export interface SessionRow {
  key: string;
  kind: SessionKind;
  id: string;
  status?: string;
  started_at?: string;
  ended_at?: string;
  members?: Record<string, number>;
}

export interface Sessions {
  has_more?: boolean;
  next_cursor?: string | null;
  problems?: { locator: string; reason: string }[];
  contract: "telar/station-sessions/v1";
  sessions: SessionRow[];
  counts: Record<string, number>;
}
