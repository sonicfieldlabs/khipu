import { roleLabel } from "./harness";
/**
 * The Listen group's reads and orders (DESIGN.md §6): the line, sessions, their preview, saved
 * orders and orders in plain words. The desk's Now, Sessions and Line pages and the phone's
 * Now, Line and Session tabs share them.
 */
import { request } from "./api";

export type LineItem = {
  id: string;
  kind: "session" | "listening";
  state: string;
  next: boolean;
  summary?: { label?: string; timing?: string; device_label?: string };
  origin?: { ingress?: string; device_label?: string; agent?: string };
  position?: { place: number; behind: string[] };
  workspace?: string;
  created_at?: string;
};
export type Current =
  | {
      kind: "session";
      id: string;
      title: string;
      background: boolean;
      run?: string | null;
      yielding: boolean;
      state: string;
      current?: {
        label?: string;
        source?: string;
        window?: number;
        of?: number;
      } | null;
    }
  | { kind: "run"; id: string; label?: string; stage?: string }
  | { kind: "program"; id: string; step?: number }
  | null;
export type Line = {
  contract: string;
  transport: string;
  current: Current;
  waiting: LineItem[];
  yielded: { id: string; title?: string }[];
  background: { id: string; title?: string } | null;
  agenda: { entry: string; target?: string; due: number }[];
  settled: LineItem[];
  elsewhere: { workspace: string; waiting: number }[];
};

export async function readLine(signal?: AbortSignal): Promise<Line> {
  const value = await request<Partial<Line>>("/api/owner/line", { signal });
  if (!Array.isArray(value?.waiting) || !Array.isArray(value.settled))
    throw new Error("The line answered in an unknown form");
  return {
    contract: String(value.contract ?? ""),
    transport: String(value.transport ?? "unknown"),
    current: value.current ?? null,
    waiting: value.waiting,
    yielded: Array.isArray(value.yielded) ? value.yielded : [],
    background: value.background ?? null,
    agenda: Array.isArray(value.agenda) ? value.agenda : [],
    settled: value.settled,
    elsewhere: Array.isArray(value.elsewhere) ? value.elsewhere : [],
  };
}

export const lineAction = (id: string, action: "next" | "cancel") =>
  request<LineItem>(`/api/owner/line/${encodeURIComponent(id)}/${action}`, {
    method: "POST",
  });

export const skipThisAudio = (run: string, session?: string) =>
  request("/api/owner/line/skip", { method: "POST", body: { run, session } });

export const lineStateText: Record<string, string> = {
  waiting: "Waiting",
  dispatching: "Starting",
  heard: "Heard",
  waiting_workspace: "Waits for its workspace",
  refused: "Refused",
  cancelled: "Removed",
  expired: "Expired",
  needs_review: "Needs your review",
};

export function itemLabel(item: LineItem): string {
  return (
    item.summary?.label || (item.kind === "session" ? "Session" : "A listening")
  );
}

export function itemOrigin(item: LineItem): string {
  const origin = item.origin ?? {};
  if (origin.agent) return `ordered by ${origin.agent.replace(/^agent:/, "")}`;
  if (origin.device_label) return `from ${origin.device_label}`;
  return origin.ingress === "tailnet" ? "from the phone" : "from this computer";
}

export type SessionView = {
  id: string;
  title: string;
  state: string;
  end?: string | null;
  end_reason?: string | null;
  started_at?: string;
  ended_at?: string | null;
  windows: number;
  sounds: number;
  failed: number;
  listened_seconds?: number;
  order: SessionOrder;
  origin?: { agent?: string; device_label?: string };
  report?: string | null;
  current?: { label?: string; source?: string } | null;
};

export const readSessions = (signal?: AbortSignal) =>
  request<{ sessions: SessionView[] }>("/api/owner/sessions?limit=30", {
    signal,
  }).then((v) => (Array.isArray(v?.sessions) ? v.sessions : []));

export const readSession = (id: string, signal?: AbortSignal) =>
  request<SessionView>(`/api/owner/sessions/${encodeURIComponent(id)}`, {
    signal,
  });

export type Brief = {
  session: string;
  state: string;
  heard: {
    sounds: number;
    windows: number;
    by_source: { source: string; windows: number }[];
  };
  moves: {
    move: number;
    source: string;
    label?: string;
    status?: string;
    record?: string | null;
  }[];
  remaining: { seconds: number | null; sounds: number | null };
  elapsed_seconds: number;
};

export const readBrief = (id: string, signal?: AbortSignal) =>
  request<Brief>(`/api/owner/sessions/${encodeURIComponent(id)}/brief`, {
    signal,
  });

export const stopSession = (id: string) =>
  request(`/api/owner/sessions/${encodeURIComponent(id)}/stop`, {
    method: "POST",
  });

export const continueSession = (id: string) =>
  request<SessionView>(
    `/api/owner/sessions/${encodeURIComponent(id)}/continue`,
    { method: "POST" },
  );

export const closeSession = (id: string) =>
  request<SessionView>(`/api/owner/sessions/${encodeURIComponent(id)}/close`, {
    method: "POST",
  });

export type SessionCeilings = {
  revision: number;
  session_hours: number;
  disk_floor_gib: number;
  memory_give_up_minutes: number;
};

export const readSessionCeilings = (signal?: AbortSignal) =>
  request<SessionCeilings>("/api/owner/sessions/ceilings", { signal });

export const saveSessionCeilings = (
  changes: Partial<Omit<SessionCeilings, "revision">>,
  expected_revision: number,
) =>
  request<SessionCeilings>("/api/owner/sessions/ceilings", {
    method: "PUT",
    body: { changes, expected_revision },
  });

export const saveSessionPreset = (
  id: string,
  name: string,
  order: SessionOrder,
  expected_revision: number,
) =>
  request<SavedOrder>(`/api/owner/sessions/presets/${encodeURIComponent(id)}`, {
    method: "PUT",
    body: { name, order, expected_revision },
  });

export const deleteSessionPreset = (id: string) =>
  request<{ removed: string }>(
    `/api/owner/sessions/presets/${encodeURIComponent(id)}`,
    { method: "DELETE" },
  );

export type DecisionAdmissions = {
  local_planner: {
    result_sha256: string;
    admitted_at?: string;
    set_sha256?: string;
  } | null;
};

export const readDecisionAdmissions = (signal?: AbortSignal) =>
  request<DecisionAdmissions>("/api/owner/decisions/admissions", { signal });

/** The session order (`khipu/session-order/v1`) as the form writes it. */
export type SessionOrder = {
  title: string;
  sources: {
    radio?: { stations: string[] } | null;
    pools?: { pool: string; folders?: string[] | null }[];
    inputs?: { input: string }[];
  };
  selection?: { mode: "all" | "count" | "endless"; count?: number | null };
  hearing?: { file?: { mode: "first" | "whole" } };
  timing: {
    form: "open" | "bounded" | "pulsed";
    hours?: number | null;
    sounds?: number | null;
    pulse?: { listen_seconds: number; every_seconds: number } | null;
  };
  recursion?: {
    enabled: boolean;
    context?: string;
    decider?: string;
    model_id?: string;
    decision_harness?: import("./khipuSettings").HarnessTarget<"decision">;
    decision_effort?: string;
    decision_limits?: { deadline_seconds: number; max_output_tokens: number };
    allow_external_text?: boolean;
    allow_external_speech?: boolean;
    allow_external_memory?: boolean;
    lease_seconds?: number | null;
  };
  listening: { preset: string };
  relay?: "settings" | "private";
  workspace?: string | null;
};

export type Preview = {
  digest: string;
  order: SessionOrder;
  workspace: { id?: string | null; slug?: string | null };
  preset: { id: string; name?: string };
  sources: {
    stations: string[];
    files: number;
    file_seconds: number;
    inputs: string[];
    cannot: { source: string; reason: string }[];
  };
  window_seconds: number;
  expect: {
    listenings_per_hour: number;
    listenings: number | null;
    disk_bytes: number;
    free_bytes: number;
  };
  ceiling: { hours: number; applies: string };
  will_not: string[];
};

export const previewSession = (order: SessionOrder) =>
  request<Preview>("/api/owner/sessions/preview", { body: { order } });

export const putInLine = (
  order: SessionOrder,
  digest: string,
  proposed?: { by: string; sentence_sha256: string },
) =>
  request<LineItem>("/api/owner/line", {
    body: { kind: "session", order, digest, ...(proposed ? { proposed } : {}) },
  });

export type Direction = {
  sentence: string;
  order: SessionOrder;
  digest: string | null;
  valid: boolean;
  problems: string[];
  unplaced: string[];
  assumed: string[];
  proposed: { by: string; sentence_sha256: string };
};

export const readSentence = (sentence: string) =>
  request<Direction>("/api/owner/direction", {
    body: { sentence },
    timeout: 150_000,
    fallback: "The local planner did not answer",
  });

export type SavedOrder = {
  id: string;
  name: string;
  order: SessionOrder;
  revision: number;
};

export const readSaved = (signal?: AbortSignal) =>
  request<{ presets: SavedOrder[] }>("/api/owner/sessions/presets", {
    signal,
  }).then((v) => (Array.isArray(v?.presets) ? v.presets : []));

export type Choices = {
  presets: { id: string; name?: string }[];
  pools: { id: string; name: string; files?: number | null }[];
  stations: { id: string; name?: string; place?: string }[];
  inputs?: { id: string; label: string }[];
  providers?: { id: string; name: string }[];
};

/** What the form may name: presets, pools and the stations whose terms allow analysis. */
export async function readChoices(signal?: AbortSignal): Promise<Choices> {
  const [state, pools, circuit, routing, mic] = await Promise.all([
    request<any>("/api/owner/control/state", { signal }).catch(() => ({})),
    request<any>("/api/owner/pools", { signal }).catch(() => ({ pools: [] })),
    request<any>("/api/owner/control/circuit/stations", { signal }).catch(
      () => ({ stations: [] }),
    ),
    request<any>("/api/owner/routing/options", { signal }).catch(() => ({
      providers: [],
    })),
    request<any>("/api/owner/sources/devices", { signal }).catch(() => ({
      devices: [],
    })),
  ]);
  const builtin = new Set(["akouo", "rules", "local_ecology"]);
  return {
    presets: (state?.presets ?? []).map((p: any) => ({
      id: String(p.id),
      name: p.name,
    })),
    pools: (pools?.pools ?? []).map((p: any) => ({
      id: String(p.id),
      name: String(p.name ?? p.id),
      files: typeof p.files === "number" ? p.files : null,
    })),
    stations: (circuit?.stations ?? [])
      .filter((s: any) => s?.analysis)
      .map((s: any) => ({
        id: String(s.id),
        name: s.name ?? s.label,
        place: s.place ?? s.city,
      })),
    inputs: (mic?.devices ?? []).map((d: any) => ({
      id: String(d.id),
      label: String(d.label ?? d.name ?? d.id),
    })),
    providers: (routing?.providers ?? [])
      .filter((p: any) => p?.id && p?.available && !builtin.has(String(p.id)))
      .map((p: any) => ({
        id: String(p.id),
        name: String(p.label ?? p.name ?? p.id),
      })),
  };
}

export function orderSummary(order: SessionOrder): [string, string][] {
  const sources = order.sources ?? {};
  const parts = [
    sources.radio?.stations?.length
      ? `${sources.radio.stations.length} station${sources.radio.stations.length === 1 ? "" : "s"}`
      : "",
    ...(sources.pools ?? []).map((p) => `pool ${p.pool}`),
    sources.inputs?.length ? "the computer's input" : "",
  ].filter(Boolean);
  const timing = order.timing;
  const span =
    timing.form === "open"
      ? "until stopped"
      : timing.form === "pulsed"
        ? `${timing.pulse?.listen_seconds ?? "?"} s every ${timing.pulse?.every_seconds ?? "?"} s${timing.hours ? `, ${timing.hours} h` : ""}`
        : [
            timing.hours ? `${timing.hours} h` : "",
            timing.sounds ? `${timing.sounds} sounds` : "",
          ]
            .filter(Boolean)
            .join(" or ");
  return [
    ["Sources", parts.join(" · ") || "none"],
    ["Timing", `${timing.form}${span ? ` · ${span}` : ""}`],
    [
      "Each file",
      order.hearing?.file?.mode === "whole"
        ? "heard whole"
        : "its first window",
    ],
    [
      "Recursion",
      order.recursion?.enabled
        ? [
            `on · ${order.recursion.decider ?? "akouo"}`,
            order.recursion.decision_harness
              ? roleLabel(
                  order.recursion.decision_harness,
                  order.recursion.decision_effort,
                ) + " · external text · stop on failure"
              : (order.recursion.model_id ?? ""),
            order.recursion.context && order.recursion.context !== "session"
              ? `${order.recursion.context} context`
              : "",
            order.recursion.lease_seconds
              ? `${order.recursion.lease_seconds} s live lease`
              : "",
          ]
            .filter(Boolean)
            .join(" · ")
        : "off",
    ],
    ["Preset", order.listening?.preset ?? ""],
    ["Relay", order.relay === "private" ? "private" : "as its settings say"],
  ];
}

export function bytes(n: number): string {
  if (!Number.isFinite(n)) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) {
    n /= 1000;
    i += 1;
  }
  return `${n >= 10 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
}

export function sourceText(source: string): string {
  if (source.startsWith("radio:")) return `station ${source.slice(6)}`;
  if (source.startsWith("input:")) return "the computer's input";
  if (source.startsWith("arrival:")) return "from the phone";
  return "a pool's file";
}
