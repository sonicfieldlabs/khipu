import { request } from "./api";

/** An item of `khipu/listening-queue/v1`, as the owner routes answer it. */
export type QueueItem = {
  id: string;
  request_id: string;
  status:
    | "queued"
    | "dispatching"
    | "dispatched"
    | "refused"
    | "needs_review"
    | "cancelled"
    | "expired";
  kind: "run" | "program";
  preset: string | null;
  queued_at: string;
  expires_at: string;
  error?: string;
  deferred?: string;
  execution_id?: string;
  summary: {
    preset_name?: string;
    label?: string;
    window?: "first" | "at" | "whole";
    start_seconds?: number;
    seconds?: number;
    passes?: number | null;
    outside?: string[];
  };
  origin: { ingress: string; device_label?: string; arrival_id?: string };
};

export type QueuePreset = { id: string; name: string; kind: "run" | "program" };

export type QueueListing = {
  limit: number;
  transport: string;
  items: QueueItem[];
  settled: QueueItem[];
  presets: QueuePreset[];
};

/** An order launches an existing preset. What it may change is the source, the window and the question. */
export type QueueOrder = {
  preset: string;
  request_id?: string;
  arrival_id?: string;
  window?: {
    mode: "first" | "at" | "whole";
    start_seconds?: number;
    seconds?: number;
  };
  question?: string;
  device_label?: string;
  confirm_outside?: boolean;
  dry_run?: boolean;
};

/** What an order would queue: how many passes, and what it does beyond the local envelope. */
export type QueuePreview = {
  status: "prepared_not_queued";
  kind: "run" | "program";
  label: string;
  preset_name: string;
  passes: number | null;
  seconds?: number;
  outside: string[];
};

const base = "/api/owner/queue";

/** The queue as it is now. An answer in another form is an error, never an empty queue. */
export async function readQueue(signal?: AbortSignal): Promise<QueueListing> {
  const value = await request<Partial<QueueListing>>(base, { signal });
  if (!Array.isArray(value?.items) || !Array.isArray(value.settled))
    throw new Error("The listening queue answered in an unknown form");
  return {
    limit: typeof value.limit === "number" ? value.limit : 32,
    transport:
      typeof value.transport === "string" ? value.transport : "unknown",
    items: value.items,
    settled: value.settled,
    presets: Array.isArray(value.presets) ? value.presets : [],
  };
}

export const previewOrder = (order: QueueOrder) =>
  request<QueuePreview>(base, { body: { ...order, dry_run: true } });

export const placeOrder = (order: QueueOrder) =>
  request<QueueItem>(base, { body: order });

export const decideItem = (id: string, action: "cancel" | "first") =>
  request<QueueItem>(`${base}/${id}/${action}`, { method: "POST" });

export const queueStatusText: Record<QueueItem["status"], string> = {
  queued: "Queued",
  dispatching: "Starting",
  dispatched: "Started",
  refused: "Refused",
  needs_review: "Needs review",
  cancelled: "Cancelled",
  expired: "Expired unheard",
};

/** One line that says what an item will do, as it was prepared. */
export function describeItem(item: QueueItem): string {
  const summary = item.summary ?? {};
  const passes = summary.passes ?? null;
  return [
    summary.label || (item.kind === "program" ? "Program" : "Listening"),
    summary.preset_name || item.preset || "",
    passes && passes > 1
      ? `${passes} windows of ${summary.seconds} s`
      : summary.seconds
        ? `${summary.seconds} s from ${summary.start_seconds ?? 0} s`
        : "",
    queueStatusText[item.status],
    item.origin.ingress === "tailnet" ? "ordered through the tailnet" : "",
    item.origin.device_label ? `from ${item.origin.device_label}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** The line shown before an order is placed: its passes, and what it asks to confirm. */
export function describePreview(preview: QueuePreview): string {
  const passes = preview.passes ?? null;
  const span =
    passes && passes > 1
      ? `${passes} listenings, one per window of ${preview.seconds} s`
      : "one listening";
  return preview.outside.length
    ? `${span}. Outside the local envelope: ${preview.outside.join("; ")}.`
    : `${span}, inside the local envelope.`;
}
