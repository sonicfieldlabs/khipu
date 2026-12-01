/**
 * The Station's only network client. Every request goes to Khipu's read-only
 * Station routes on the page's own origin, through the base and the fetch function
 * in `routes`, which the host sets before the Station mounts. Responses are
 * size-bounded and parsed strictly; nothing here can write to Khipu.
 */
import type { StationEvent } from "../contracts/types.ts";
import {
  ContractError,
  isObject,
  validateEvent,
  validateSessions,
  validateTimeline,
} from "../contracts/validate.ts";

export class KhipuError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export interface Hello {
  contract: "telar/station-hello/v1";
  server_time: string;
  settings_revision?: number;
  freshness_budget_seconds?: number;
  workspace: {
    id: string;
    slug: string;
    name: string;
    kind?: string;
    generation?: string;
  } | null;
  epoch: string;
  high_water_offset: number;
  events: number;
  sharing: {
    audience: string;
    streams: Record<string, boolean>;
    content: Record<string, boolean>;
    audio: Record<string, boolean>;
  };
  projector: {
    state: string;
    last_tick: string | null;
    last_error: string | null;
    owner_reads: string;
    last_owner_tick?: string;
  };
  producer: { system: string; version: string };
}

export interface FeedPage {
  settings_revision?: number;
  epoch: string;
  after: number;
  offset: number;
  high_water_offset: number;
  has_more: boolean;
  events: StationEvent[];
}

export type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

/**
 * Where the Station's requests go, and how they are made. The defaults are Khipu's own routes;
 * a host may replace them once, before the Station mounts (Khipu wraps `fetch` to check that each
 * answer comes from the workspace the page belongs to).
 */
export const routes: {
  station: string;
  packages: string;
  packageFiles: string;
  fetch: Fetch;
} = {
  station: "/api/station/v1/",
  packages: "/api/owner/station/packages",
  packageFiles: "/api/owner/station/packages/",
  fetch: (input, init) => fetch(input, init),
};

export function configureRoutes(values: Partial<typeof routes>) {
  Object.assign(routes, values);
}

const LIMIT = 16 * 1024 * 1024;

export function deadline(signal?: AbortSignal, ms = 60_000): AbortSignal {
  return signal
    ? AbortSignal.any([signal, AbortSignal.timeout(ms)])
    : AbortSignal.timeout(ms);
}

export async function bounded(
  response: Response,
  limit: number,
  signal = deadline(),
): Promise<Uint8Array> {
  if (Number(response.headers.get("content-length") ?? 0) > limit) {
    void response.body?.cancel().catch(() => {});
    throw new KhipuError("Response too large", 413);
  }
  if (signal.aborted) {
    void response.body?.cancel().catch(() => {});
    signal.throwIfAborted();
  }
  if (!response.body) return new Uint8Array();
  const reader = response.body.getReader();
  const abort = () => {
    void reader.cancel(signal.reason).catch(() => {});
  };
  signal.addEventListener("abort", abort, { once: true });
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (done) break;
      size += value.byteLength;
      if (size > limit) {
        void reader.cancel().catch(() => {});
        throw new KhipuError("Response too large", 413);
      }
      chunks.push(value);
    }
  } finally {
    signal.removeEventListener("abort", abort);
    reader.releaseLock();
  }
  const out = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out;
}

export function explain(status: number, detail: string): string {
  if (status === 403 && /not sharing/i.test(detail))
    return "Khipu is not sharing with the Station. Turn sharing on in the Station section.";
  if (status === 502 || status === 504 || status === 0)
    return "Khipu is not reachable.";
  return detail || `Khipu answered ${status}`;
}

export async function khipuJson<T>(
  path: string,
  fetchImpl: Fetch = routes.fetch,
  signal?: AbortSignal,
  limit = LIMIT,
): Promise<T> {
  const requestSignal = deadline(signal);
  let response: Response;
  try {
    response = await fetchImpl(`${routes.station}${path}`, {
      cache: "no-store",
      credentials: "same-origin",
      redirect: "error",
      signal: requestSignal,
    });
  } catch (error) {
    if ((error as Error).name === "AbortError" && signal?.aborted) throw error;
    throw new KhipuError("Khipu is not reachable.", 0);
  }
  const text = new TextDecoder().decode(
    await bounded(response, response.ok ? limit : 64 * 1024, requestSignal),
  );
  let value: unknown = null;
  try {
    value = JSON.parse(text);
  } catch {
    if (response.ok)
      throw new KhipuError(
        "Khipu returned an unreadable response",
        response.status,
      );
  }
  if (!response.ok) {
    const detail =
      typeof (value as { detail?: unknown })?.detail === "string"
        ? (value as { detail: string }).detail
        : "";
    throw new KhipuError(explain(response.status, detail), response.status);
  }
  return value as T;
}

function natural(value: unknown): boolean {
  return Number.isSafeInteger(value) && Number(value) >= 0;
}
function text(value: unknown): boolean {
  return typeof value === "string" && value.length > 0 && value.length <= 400;
}
export function validateHello(value: unknown): Hello {
  const bad = () => {
    throw new ContractError("hello: malformed envelope");
  };
  if (!isObject(value)) return bad();
  if (
    value.contract !== "telar/station-hello/v1" ||
    !text(value.epoch) ||
    !natural(value.high_water_offset) ||
    !natural(value.events) ||
    typeof value.server_time !== "string" ||
    !Number.isFinite(Date.parse(value.server_time))
  )
    bad();
  if (
    value.settings_revision !== undefined &&
    !natural(value.settings_revision)
  )
    bad();
  if (
    value.freshness_budget_seconds !== undefined &&
    !(
      typeof value.freshness_budget_seconds === "number" &&
      Number.isFinite(value.freshness_budget_seconds) &&
      value.freshness_budget_seconds > 0
    )
  )
    bad();
  if (value.workspace !== null) {
    if (
      !isObject(value.workspace) ||
      ![value.workspace.id, value.workspace.slug, value.workspace.name].every(
        text,
      )
    )
      bad();
    for (const key of ["kind", "generation"])
      if (
        (value.workspace as Record<string, unknown>)[key] !== undefined &&
        !text((value.workspace as Record<string, unknown>)[key])
      )
        bad();
  }
  if (
    !isObject(value.producer) ||
    !text(value.producer.system) ||
    !text(value.producer.version)
  )
    bad();
  if (!isObject(value.sharing) || value.sharing.audience !== "local") bad();
  for (const key of ["streams", "content", "audio"]) {
    const map = (value.sharing as Record<string, unknown>)[key];
    if (
      !isObject(map) ||
      !Object.values(map).every((x) => typeof x === "boolean")
    )
      bad();
  }
  if (!isObject(value.projector) || !text(value.projector.state)) bad();
  const projector = value.projector as Record<string, unknown>;
  for (const key of ["last_tick", "last_owner_tick"])
    if (
      projector[key] !== undefined &&
      projector[key] !== null &&
      !(
        typeof projector[key] === "string" &&
        Number.isFinite(Date.parse(projector[key] as string))
      )
    )
      bad();
  for (const key of ["last_error", "owner_reads"])
    if (
      projector[key] !== undefined &&
      projector[key] !== null &&
      typeof projector[key] !== "string"
    )
      bad();
  return value as unknown as Hello;
}
export const loadHello = async (fetchImpl?: Fetch, signal?: AbortSignal) =>
  validateHello(await khipuJson("hello", fetchImpl, signal, 256 * 1024));

export function validateFeed(value: unknown): FeedPage {
  if (
    !isObject(value) ||
    !text(value.epoch) ||
    ![value.after, value.offset, value.high_water_offset].every(natural) ||
    typeof value.has_more !== "boolean" ||
    !Array.isArray(value.events) ||
    value.events.length > 500
  )
    throw new ContractError("feed: malformed envelope");
  if (
    value.settings_revision !== undefined &&
    !natural(value.settings_revision)
  )
    throw new ContractError("feed: malformed revision");
  const page = value as unknown as FeedPage;
  if (
    page.offset < page.after ||
    page.offset > page.high_water_offset ||
    (page.has_more && page.offset <= page.after)
  )
    throw new ContractError("feed: invalid cursor progress");
  return {
    ...page,
    events: page.events.map((event, index) =>
      validateEvent(event, `feed[${index}]`),
    ),
  };
}

export const loadSessions = async (
  fetchImpl?: Fetch,
  signal?: AbortSignal,
  cursor?: string,
) =>
  validateSessions(
    await khipuJson(
      `sessions${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`,
      fetchImpl,
      signal,
    ),
  );

export const loadTimeline = async (
  key: string,
  fetchImpl?: Fetch,
  signal?: AbortSignal,
) => {
  const [kind, ...rest] = key.split(":");
  const id = rest.join(":");
  return validateTimeline(
    await khipuJson(
      `sessions/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/timeline`,
      fetchImpl,
      signal,
    ),
  );
};

export async function loadFeedPage(
  epoch: string | null,
  after: number,
  fetchImpl?: Fetch,
  signal?: AbortSignal,
) {
  const query = new URLSearchParams({ after: String(after), limit: "500" });
  if (epoch) query.set("epoch", epoch);
  const page = await khipuJson<FeedPage>(`feed?${query}`, fetchImpl, signal);
  const parsed = validateFeed(page);
  if (parsed.after !== after || (epoch !== null && parsed.epoch !== epoch))
    throw new ContractError("feed: request cursor mismatch");
  return parsed;
}
