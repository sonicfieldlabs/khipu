import {
  BASES,
  FAMILIES,
  ORDER_BASES,
  SESSION_KINDS,
  type Sessions,
  type StationEvent,
  type Timeline,
} from "./types.ts";

/** Bounds a reader holds regardless of what a producer sends. */
export const LIMITS = { events: 200_000, sessions: 10_000, text: 400 } as const;

export class ContractError extends Error {}

const fail = (message: string): never => {
  throw new ContractError(message);
};
export const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const isTime = (value: unknown) =>
  typeof value === "string" &&
  value.length <= 64 &&
  Number.isFinite(Date.parse(value));
const shortString = (value: unknown) =>
  typeof value === "string" && value.length > 0 && value.length <= LIMITS.text;

const integer = (value: unknown) =>
  Number.isSafeInteger(value) && Number(value) >= 0;
function strings(row: Record<string, unknown>, keys: string[], where: string) {
  for (const key of keys)
    if (row[key] !== undefined && typeof row[key] !== "string")
      fail(`${where}: malformed ${key}`);
}
function counts(value: unknown, where: string) {
  if (!isObject(value) || !Object.values(value).every(integer))
    fail(`${where}: malformed counts`);
}
function sessionRow(value: unknown, where: string) {
  if (
    !isObject(value) ||
    !shortString(value.key) ||
    !shortString(value.id) ||
    !(SESSION_KINDS as readonly unknown[]).includes(value.kind)
  )
    return fail(`${where}: malformed session`);
  if (value.key !== `${value.kind}:${value.id}`)
    fail(`${where}: inconsistent session key`);
  strings(value, ["status", "started_at", "ended_at"], where);
  if (value.members !== undefined) counts(value.members, where);
}
function problems(value: unknown, where: string) {
  if (
    !Array.isArray(value) ||
    !value.every(
      (row) =>
        isObject(row) &&
        typeof row.locator === "string" &&
        typeof row.reason === "string",
    )
  )
    fail(`${where}: malformed problems`);
}

/** Copy a record into a prototype-free map so no key can resolve an inherited name. */
function plain<T>(value: Record<string, T>): Record<string, T> {
  const out = Object.create(null) as Record<string, T>;
  for (const [key, item] of Object.entries(value)) out[key] = item;
  return out;
}

export function validateEvent(value: unknown, where = "event"): StationEvent {
  if (!isObject(value)) return fail(`${where}: not an object`);
  if (value.contract !== "telar/station-event/v1")
    fail(`${where}: unknown contract`);
  if (typeof value.id !== "string" || !/^ev_[0-9a-f]{24}$/.test(value.id))
    fail(`${where}: malformed id`);
  if (!(FAMILIES as readonly unknown[]).includes(value.family))
    fail(`${where}: unknown family`);
  if (!(BASES as readonly unknown[]).includes(value.basis))
    fail(`${where}: unknown basis`);
  if (!shortString(value.kind)) fail(`${where}: malformed kind`);
  const subject = value.subject;
  if (
    !isObject(subject) ||
    !shortString(subject.owner) ||
    !shortString(subject.kind) ||
    !shortString(subject.id)
  )
    fail(`${where}: malformed subject`);
  const evidence = value.evidence;
  if (
    !isObject(evidence) ||
    !shortString(evidence.store) ||
    typeof evidence.locator !== "string"
  )
    fail(`${where}: malformed evidence`);
  if (value.clock !== undefined) {
    if (
      !isObject(value.clock) ||
      !shortString(value.clock.kind) ||
      !isTime(value.clock.at)
    )
      fail(`${where}: malformed clock`);
  }
  if (value.order_at !== undefined && !isTime(value.order_at))
    fail(`${where}: malformed order_at`);
  if (
    value.order_basis !== undefined &&
    !(ORDER_BASES as readonly unknown[]).includes(value.order_basis)
  )
    fail(`${where}: unknown order basis`);
  if (value.observed_at !== undefined && !isTime(value.observed_at))
    fail(`${where}: malformed observed_at`);
  if (value.basis === "observed_live" && value.observed_at === undefined)
    fail(`${where}: a live event must say when it was observed`);
  for (const key of ["facts", "refs", "content_ref", "actor"] as const) {
    if (value[key] !== undefined && !isObject(value[key]))
      fail(`${where}: malformed ${key}`);
  }
  if (value.position !== undefined && !Number.isSafeInteger(value.position))
    fail(`${where}: malformed position`);
  if (value.status !== undefined && typeof value.status !== "string")
    fail(`${where}: malformed status`);
  if (isObject(value.actor)) {
    strings(value.actor, ["role", "lane"], where);
    if (value.actor.deployment !== undefined) {
      if (!isObject(value.actor.deployment))
        fail(`${where}: malformed deployment`);
      strings(
        value.actor.deployment as Record<string, unknown>,
        ["provider", "model"],
        where,
      );
    }
  }
  for (const [key, item] of Object.entries(
    (value.facts ?? {}) as Record<string, unknown>,
  )) {
    if (!(
      typeof item === "string" ||
      typeof item === "boolean" ||
      (typeof item === "number" && Number.isFinite(item)) ||
      (Array.isArray(item) && item.every((x) => typeof x === "string"))
    ))
      fail(`${where}: malformed fact ${key}`);
  }
  for (const item of Object.values(
    (value.refs ?? {}) as Record<string, unknown>,
  ))
    if (!(
      typeof item === "string" ||
      (Array.isArray(item) && item.every((x) => typeof x === "string"))
    ))
      fail(`${where}: malformed reference`);
  for (const item of Object.values(
    (value.content_ref ?? {}) as Record<string, unknown>,
  ))
    if (!(
      typeof item === "string" ||
      (typeof item === "number" && Number.isFinite(item))
    ))
      fail(`${where}: malformed content reference`);
  const event = value as unknown as StationEvent;
  return {
    ...event,
    facts: event.facts ? plain(event.facts) : undefined,
    refs: event.refs ? plain(event.refs) : undefined,
  };
}

export function validateTimeline(value: unknown): Timeline {
  if (!isObject(value)) return fail("timeline: not an object");
  if (value.contract !== "telar/station-timeline/v1")
    fail("timeline: unknown contract");
  const session = value.session;
  if (
    !isObject(session) ||
    !shortString(session.key) ||
    !shortString(session.id) ||
    !(SESSION_KINDS as readonly unknown[]).includes(session.kind)
  )
    fail("timeline: malformed session");
  if (!Array.isArray(value.events) || value.events.length > LIMITS.events)
    fail("timeline: malformed events");
  for (const key of [
    "lanes",
    "boundaries",
    "problems",
    "cannot_establish",
  ] as const) {
    if (!Array.isArray(value[key])) fail(`timeline: malformed ${key}`);
  }
  counts(value.counts, "timeline");
  sessionRow(session, "timeline");
  if (
    !(BASES as readonly unknown[]).includes(value.basis) ||
    !isObject(value.limits)
  )
    fail("timeline: malformed basis or limits");
  for (const row of value.lanes as unknown[]) {
    if (!isObject(row) || !shortString(row.lane))
      fail("timeline: malformed lane");
    strings(
      row as Record<string, unknown>,
      ["role", "program", "swarm"],
      "lane",
    );
  }
  if (
    !(value.boundaries as unknown[]).every(
      (row) =>
        isObject(row) &&
        [row.kind, row.id, row.reason].every((x) => typeof x === "string"),
    )
  )
    fail("timeline: malformed boundary");
  problems(value.problems, "timeline");
  if (
    !(value.cannot_establish as unknown[]).every((x) => typeof x === "string")
  )
    fail("timeline: malformed limitations");
  const events = (value.events as unknown[]).map((item, index) =>
    validateEvent(item, `events[${index}]`),
  );
  const seen = new Set<string>();
  for (const item of events) {
    if (seen.has(item.id)) fail(`timeline: duplicate event ${item.id}`);
    seen.add(item.id);
  }
  return { ...(value as unknown as Timeline), events };
}

export function validateSessions(value: unknown): Sessions {
  if (!isObject(value)) return fail("sessions: not an object");
  if (value.contract !== "telar/station-sessions/v1")
    fail("sessions: unknown contract");
  if (!Array.isArray(value.sessions) || value.sessions.length > LIMITS.sessions)
    fail("sessions: malformed list");
  for (const [index, row] of (value.sessions as unknown[]).entries()) {
    if (
      !isObject(row) ||
      !shortString(row.key) ||
      !(SESSION_KINDS as readonly unknown[]).includes(row.kind)
    )
      fail(`sessions[${index}]: malformed row`);
  }
  (value.sessions as unknown[]).forEach((row, index) =>
    sessionRow(row, `sessions[${index}]`),
  );
  counts(value.counts, "sessions");
  if (value.problems !== undefined) problems(value.problems, "sessions");
  if (value.has_more !== undefined && typeof value.has_more !== "boolean")
    fail("sessions: malformed pagination");
  if (
    value.next_cursor !== undefined &&
    value.next_cursor !== null &&
    !shortString(value.next_cursor)
  )
    fail("sessions: malformed cursor");
  if (value.has_more && !shortString(value.next_cursor))
    fail("sessions: missing cursor");
  return value as unknown as Sessions;
}
