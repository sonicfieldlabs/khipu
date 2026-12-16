import { request } from "../api";
import { declaredHeader, type Arrival, type DeclaredSheet } from "../arrivals";
import {
  assertResponseWorkspace,
  workspaceMutationHeaders,
  workspaceRequestSignal,
} from "../workspaceContext";

/** A run or a program as the brief names it: states, stages, labels and ids only. */
export type BriefRun = {
  kind: "run";
  id: string;
  status: string;
  stage: string | null;
  waiting_for: string | null;
  started_at: string | null;
  updated_at: string | null;
  label: string | null;
  source_kind: string | null;
  program_id: string | null;
  ingress: string | null;
  queue_item: string | null;
  has_error: boolean;
};

export type BriefProgram = {
  id: string;
  status: string;
  kind: string | null;
  name: string | null;
  cycle: number | null;
  step: number | null;
  steps: number | null;
  cycles: number | null;
  started_at: string | null;
  updated_at: string | null;
  waiting_for: string | null;
};

/** `khipu/monitoring-brief/v1`: what Khipu is doing now, in a few kilobytes. */
export type Brief = {
  contract: "khipu/monitoring-brief/v1";
  at: string;
  transport: {
    mode: string;
    admission: string;
    active: boolean | unknown[];
    needs_review: boolean;
    scheduler: string;
    scheduler_error: boolean;
  };
  running: BriefRun[];
  program: BriefProgram | null;
  /** The latest programs, newest first (absent from a Khipu before they were named here). */
  programs?: BriefProgram[];
  queue: {
    revision?: number;
    queued: number;
    dispatching: number;
    needs_review: number;
    next: {
      id: string;
      status: string;
      kind: string;
      label: string | null;
      preset: string | null;
      passes: number | null;
      queued_at: string;
    }[];
  };
  arrivals: {
    available: boolean;
    unheard?: number;
    by_state?: Record<string, number>;
  };
  recent: BriefRun[];
};

/** The brief, refused when it answers in another form: a wrong shape is never "nothing runs". */
export async function readBrief(signal?: AbortSignal): Promise<Brief> {
  const value = await request<Partial<Brief>>("/api/owner/monitoring/brief", {
    signal,
    limit: 256 * 1024,
    timeout: 15000,
  });
  if (
    value?.contract !== "khipu/monitoring-brief/v1" ||
    typeof value.transport?.mode !== "string" ||
    !Array.isArray(value.running) ||
    !Array.isArray(value.recent) ||
    !Array.isArray(value.queue?.next)
  )
    throw new Error("Khipu's brief answered in an unknown form");
  return value as Brief;
}

/** Work is active: the page reads every 2 seconds; at rest every 10 (plan, as the desk does). */
export function briefInterval(brief: Brief | null): number {
  if (!brief) return 10000;
  const busy =
    brief.running.length > 0 ||
    brief.program !== null ||
    brief.queue.dispatching > 0 ||
    (brief.transport.mode === "running" && brief.queue.queued > 0);
  return busy ? 2000 : 10000;
}

export const transportAction = (action: "pause" | "resume" | "stop") =>
  request(`/api/owner/transport/${action}`, { body: {} });

export const stopRun = (id: string) =>
  request("/api/owner/control/stop", { body: { id } });

export const stopProgram = (id: string) =>
  request(`/api/owner/programs/${encodeURIComponent(id)}/intervene`, {
    body: { action: "stop" },
  });

export const readArrivals = (signal?: AbortSignal) =>
  request<{
    arrivals: Arrival[];
    has_more: boolean;
    store: { bytes_used: number; bytes_limit: number; held: number };
  }>("/api/owner/arrivals?limit=50", { signal });

export const readArrival = (id: string, signal?: AbortSignal) =>
  request<Arrival>(`/api/owner/arrivals/${encodeURIComponent(id)}`, { signal });

export const decideArrival = (
  id: string,
  action: "dismiss" | "restore" | "link-note",
) =>
  request<Arrival>(`/api/owner/arrivals/${encodeURIComponent(id)}/${action}`, {
    method: "POST",
    // Linking asks Oída to keep the note as a human account.
    ...(action === "link-note" ? { timeout: 45000 } : {}),
  });

/** Write, correct or (with `null`) withdraw the listener's note of an arrival. Khipu refuses it
 * once a human account carries the note. */
export const writeArrivalNote = (id: string, note: string | null) =>
  request<Arrival>(`/api/owner/arrivals/${encodeURIComponent(id)}/note`, {
    method: "PUT",
    body: { note },
  });

export const readRun = (id: string, signal?: AbortSignal) =>
  request<any>(`/api/owner/control/runs/${encodeURIComponent(id)}`, {
    signal,
    limit: 4 * 1024 * 1024,
  });

export const readStack = (record: string, signal?: AbortSignal) =>
  request<{
    state?: string;
    layers: {
      layer: string;
      ref?: string;
      attributed_to?: string;
      route?: string;
      text?: string;
    }[];
  }>(`/api/owner/memory/${encodeURIComponent(record)}/stack`, {
    signal,
    limit: 2 * 1024 * 1024,
  });

export const readRecord = (record: string, signal?: AbortSignal) =>
  request<{ record: any }>(`/api/owner/memory/${encodeURIComponent(record)}`, {
    signal,
    limit: 16 * 1024 * 1024,
    timeout: 75000,
  });

/** Above this, no digest is computed here: it would hold the whole file in memory once more. */
export const DIGEST_BYTES = 16 * 1024 * 1024;

/**
 * The digest Khipu checks the delivered bytes against, so a damaged upload is refused. Only
 * for a sound small enough to read whole at no cost; for a larger one Khipu's own digest and
 * the delivery key are what hold. A digest that cannot be computed is no digest, never a lost
 * take.
 */
export async function digestOf(file: Blob): Promise<string | null> {
  if (!globalThis.crypto?.subtle || file.size > DIGEST_BYTES) return null;
  try {
    const hash = await crypto.subtle.digest(
      "SHA-256",
      await file.arrayBuffer(),
    );
    return [...new Uint8Array(hash)]
      .map((byte) => byte.toString(16).padStart(2, "0"))
      .join("");
  } catch {
    return null;
  }
}

export class DeliveryError extends Error {
  constructor(
    message: string,
    /** 0 when the request never reached Khipu: the same key may be sent again. */
    readonly status: number,
  ) {
    super(message);
  }
}

/** Khipu is still receiving an earlier, cut delivery under this key: it lets go within 30 s. */
export const stillReceiving = (error: unknown) =>
  error instanceof DeliveryError &&
  error.status === 409 &&
  /still being received/i.test(error.message);

/** Whether a failed delivery is worth sending again with the same key. */
export const retryable = (error: unknown) =>
  error instanceof DeliveryError &&
  (error.status === 0 ||
    error.status === 408 ||
    error.status >= 500 ||
    stillReceiving(error));

/** Khipu answered that it will not take this delivery as it is: never sent again by itself. */
export const refusedForGood = (error: unknown) =>
  error instanceof DeliveryError &&
  error.status >= 400 &&
  error.status < 500 &&
  !retryable(error);

/**
 * Deliver audio with progress. XMLHttpRequest, because fetch reports no upload progress.
 * The same key answers with the first receipt, so a delivery cut by a bad signal is sent
 * again as it is and never duplicated.
 */
// A foreground retry and the automatic receipt check share the same delivery.
const uploads = new WeakMap<AbortSignal, Map<string, Promise<Arrival>>>();
export function sendArrival(
  ...args: Parameters<typeof upload>
): Promise<Arrival> {
  const key = args[2];
  const generation = workspaceRequestSignal();
  const active = uploads.get(generation) ?? new Map<string, Promise<Arrival>>();
  uploads.set(generation, active);
  const inflight = active.get(key);
  if (inflight) return inflight;
  const pending = upload(...args).finally(() => active.delete(key));
  active.set(key, pending);
  return pending;
}
function upload(
  file: Blob,
  sheet: DeclaredSheet,
  key: string,
  {
    sha256,
    onProgress,
    signal,
  }: {
    sha256?: string | null;
    onProgress?: (sent: number, total: number) => void;
    signal?: AbortSignal;
  } = {},
): Promise<Arrival> {
  return new Promise((resolve, reject) => {
    const generation = workspaceRequestSignal();
    if (signal?.aborted || generation.aborted) {
      reject(new DOMException("The delivery was cancelled", "AbortError"));
      return;
    }
    const xhr = new XMLHttpRequest();
    const stop = () => xhr.abort();
    const cleanup = () => {
      signal?.removeEventListener("abort", stop);
      generation.removeEventListener("abort", stop);
    };
    xhr.open("POST", "/api/owner/arrivals");
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("Idempotency-Key", key);
    xhr.setRequestHeader("X-Khipu-Arrival", declaredHeader(sheet));
    if (sha256) xhr.setRequestHeader("X-Khipu-Arrival-Sha256", sha256);
    for (const [name, value] of Object.entries(workspaceMutationHeaders()))
      xhr.setRequestHeader(name, value);
    xhr.responseType = "text";
    xhr.timeout = 0; // Khipu ends a delivery that goes silent; a slow one may take minutes.
    xhr.upload.onprogress = (event) =>
      onProgress?.(
        event.loaded,
        event.lengthComputable ? event.total : file.size,
      );
    xhr.onerror = () => {
      cleanup();
      reject(new DeliveryError("The delivery did not reach Khipu", 0));
    };
    xhr.onabort = () => {
      cleanup();
      reject(new DOMException("The delivery was cancelled", "AbortError"));
    };
    xhr.onload = () => {
      cleanup();
      const headers = new Headers();
      for (const name of ["X-Khipu-Workspace", "X-Khipu-Generation"]) {
        const value = xhr.getResponseHeader(name);
        if (value) headers.set(name, value);
      }
      try {
        assertResponseWorkspace(new Response(null, { headers }));
      } catch (error) {
        reject(error);
        return;
      }
      let value: any = null;
      try {
        value = JSON.parse(xhr.responseText.slice(0, 131072));
      } catch {
        /* The status still says what happened. */
      }
      if (
        xhr.status >= 200 &&
        xhr.status < 300 &&
        typeof value?.id === "string"
      )
        resolve(value as Arrival);
      else
        reject(
          new DeliveryError(
            typeof value?.detail === "string"
              ? value.detail
              : "Khipu did not accept this delivery",
            xhr.status,
          ),
        );
    };
    signal?.addEventListener("abort", stop);
    generation.addEventListener("abort", stop);
    xhr.send(file);
  });
}

/** A queue request id that belongs to one delivery: sending the order again never queues twice. */
export const orderId = (deliveryKey: string) =>
  `remote_${deliveryKey.slice(0, 32)}`;

/** Seconds as the phone shows them: 75 → "1 min 15 s". */
export function elapsed(since: string | null, now = Date.now()): string {
  if (!since) return "";
  const seconds = Math.max(0, Math.round((now - Date.parse(since)) / 1000));
  if (!Number.isFinite(seconds)) return "";
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ${seconds % 60} s`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** What the transport's mode means for an order, in the page's own words. */
export function transportText(brief: Brief): string {
  if (brief.transport.needs_review)
    return "Something needs review: open Monitor on this phone or at the desk";
  if (brief.transport.scheduler_error)
    return "The scheduler stopped on an error; admission is held";
  switch (brief.transport.mode) {
    case "running":
      return brief.running.length || brief.program
        ? "Listening"
        : "Free: an order starts at once";
    case "paused":
      return "Paused: orders wait in the queue";
    case "stopped":
      return "Stopped: orders wait in the queue";
    default:
      return brief.transport.mode;
  }
}

export function bytesText(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

/** "1 arrival", "2 arrivals". */
export const count = (n: number, one: string, many = `${one}s`) =>
  `${n} ${n === 1 ? one : many}`;

/** The four attention switches a loop takes, as the desk names them. */
export const ATTENTION = [
  ["follow_patterns", "Follow patterns"],
  ["seek_contrast", "Seek contrast"],
  ["trace_recurrence", "Trace recurrence"],
  ["widen_field", "Widen the field"],
] as const;
export type Attention = Record<(typeof ATTENTION)[number][0], boolean>;

/** The attention a program listens with now, or null when it names none. */
export function attentionOf(program: any): Attention | null {
  const value = program?.plan?.attention;
  if (!value || typeof value !== "object") return null;
  const out = {} as Attention;
  for (const [key] of ATTENTION) {
    if (typeof value[key] !== "boolean") return null;
    out[key] = value[key];
  }
  return out;
}

export const readProgram = (id: string, signal?: AbortSignal) =>
  request<any>(`/api/owner/programs/${encodeURIComponent(id)}`, {
    signal,
    limit: 4 * 1024 * 1024,
  });

/** Pause, resume or redirect a live program; each is kept among its interventions. */
export const steerProgram = (
  id: string,
  action: "pause" | "resume" | "redirect",
  attention?: Attention,
) =>
  request(`/api/owner/programs/${encodeURIComponent(id)}/intervene`, {
    body: attention ? { action, attention } : { action },
  });

export type AgendaEntry = {
  id: string;
  name: string;
  timezone?: string;
  enabled: boolean;
  next_occurrence?: number | null;
};

/** Read only: what is scheduled, and what has been committed to paid reasoning. */
export async function readAgendaAndCosts(signal?: AbortSignal) {
  const [agenda, budget, costs] = await Promise.all([
    request<{ entries: AgendaEntry[] }>("/api/owner/transport/agenda", {
      signal,
    }),
    request<any>("/api/owner/reasoning/budget", { signal }).catch(() => null),
    request<any>("/api/owner/routing/costs", { signal }).catch(() => null),
  ]);
  return {
    entries: Array.isArray(agenda?.entries) ? agenda.entries : [],
    budget:
      budget && typeof budget.remaining_usd === "number"
        ? {
            enabled: budget.enabled === true,
            ceiling: Number(budget.total_ceiling_usd) || 0,
            committed: Number(budget.committed_usd) || 0,
            remaining: Number(budget.remaining_usd) || 0,
            calls: Number(budget.calls_used) || 0,
            maxCalls: Number(budget.max_calls) || 0,
          }
        : null,
    routed:
      costs && typeof costs.committed_usd === "number"
        ? {
            committed: costs.committed_usd as number,
            unpriced: Number(costs.unpriced_attempts) || 0,
          }
        : null,
  };
}

export const usd = (value: number) => `US$${value.toFixed(2)}`;

/** The arrival's audio, behind the playback session like every other private sound. */
export const arrivalAudio = (id: string) =>
  `/api/owner/arrivals/audio/${encodeURIComponent(id)}`;
