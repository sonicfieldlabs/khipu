import { readBounded } from "./bundle";
import {
  assertResponseWorkspace,
  workspaceContext,
  workspaceMutationHeaders,
  workspaceRequestSignal,
} from "./workspaceContext";

/** A receipt of `khipu/arrival/v1`, as the owner routes answer it. */
export type Arrival = {
  id: string;
  state:
    | "received"
    | "queued"
    | "listening"
    | "heard"
    | "failed"
    | "dismissed"
    | "expired";
  name: string;
  sha256: string;
  size_bytes: number;
  received_at: string;
  updated_at?: string;
  /** Until when the bytes are kept, unless the arrival is listened to again or dismissed. */
  retain_until?: string;
  /** Present when the store keeps arrivals until the owner removes them (the default). */
  kept?: "until_removed";
  bytes: "present" | "removed";
  measured: {
    duration_seconds: number;
    /** Where the duration was read: the container's own word, or the span of its packets. */
    duration_basis?: "container" | "packets";
    sample_rate: number;
    channels: number;
    container: string | null;
    codec: string | null;
  };
  /** Who delivered it: `operator` (a person's page) or `agent:<label>`. */
  delivered_by?: string;
  declared: {
    device_label?: string;
    note?: string;
    captured_at?: string;
    file_modified_at?: string;
    original_format?: DeclaredSheet["original_format"];
    microphone?: DeclaredSheet["microphone"];
    location?: DeclaredSheet["location"];
  };
  note_account?: {
    status: "linked" | "failed";
    record_id: string;
    human_akousma_id?: string;
    error?: string;
  };
  /** The listener's note as written or corrected after delivery; `text: null` withdraws it. */
  note?: { text: string | null; written_at: string; by: string };
  restorable_until?: string;
  /** The programs listening to it now: it is held from their first window to their last. */
  programs?: { item: string; workspace_id: string | null; until: string }[];
  /** The queued orders that hold it: whose queue, and until when the hold lasts at most. */
  queued?: {
    item: string;
    workspace_id: string | null;
    workspace_name?: string;
    until: string;
  }[];
  /** `listening`, `heard`, `failed`, `interrupted` (a restart cut it) or `unsettled` (what
   * happened at the owner is not known). */
  listenings: { status: string; record_id?: string; run_id?: string }[];
};

/** What the sending device says of the sound. Khipu keeps it as declared, never as measured. */
export type DeclaredSheet = {
  name?: string;
  device_label?: string;
  /** When the device captured the sound: said of a recorded take, never of a chosen file. */
  captured_at?: string;
  /** When a chosen file says it was last modified. */
  file_modified_at?: string;
  note?: string;
  original_format?: {
    container?: string;
    codec?: string;
    sample_rate?: number;
    channels?: number;
    bit_depth?: number;
  };
  microphone?: {
    requested?: MicrophoneTreatment;
    granted?: MicrophoneTreatment;
  };
  /** Where it was heard: attached to one take with the operator's consent, never exported. */
  location?: {
    lat: number;
    lon: number;
    accuracy_m?: number;
    altitude_m?: number;
    captured_at?: string;
  };
};

/** The microphone treatment a sending device asked for or was granted. */
export type MicrophoneTreatment = {
  echo_cancellation?: boolean;
  noise_suppression?: boolean;
  auto_gain_control?: boolean;
  sample_rate?: number;
  channel_count?: number;
};

export const ARRIVAL_BYTES = 96 * 1024 * 1024;

export const arrivalStateText: Record<Arrival["state"], string> = {
  received: "Received, not listened to",
  queued: "Queued",
  listening: "Listening",
  heard: "Heard",
  failed: "Last listening failed",
  dismissed: "Dismissed",
  expired: "Bytes removed",
};

/** The `X-Khipu-Arrival` header: base64url of the sheet as UTF-8 JSON. */
export function declaredHeader(sheet: DeclaredSheet): string {
  const bytes = new TextEncoder().encode(JSON.stringify(sheet));
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/, "");
}

/** One key per delivery: sending it again with the same key answers with the first receipt. */
export function deliveryKey(): string {
  return crypto.randomUUID().replaceAll("-", "");
}

/** The source of a run that listens to this arrival. Khipu resolves the reference itself. */
export function arrivalSource(arrival: Pick<Arrival, "id" | "name">) {
  return {
    kind: "file" as const,
    ref: `arrival:${arrival.id}`,
    label: arrival.name,
    start_seconds: 0,
  };
}

export function arrivalListenable(arrival: Arrival): boolean {
  return (
    arrival.bytes === "present" &&
    arrival.state !== "dismissed" &&
    arrival.state !== "expired"
  );
}

/** The listener's own note on this arrival, as Khipu reads it: what was written or corrected
 * after delivery, else what a person's page sent with it. What an agent sent as a note is not
 * the listener's words. */
export function arrivalNote(arrival: Arrival): string {
  if (arrival.note) return arrival.note.text ?? "";
  if (arrival.delivered_by?.startsWith("agent:")) return "";
  return arrival.declared.note ?? "";
}

/** Whether an order in the queue of the open workspace holds this arrival. A hold that names
 * no workspace is taken as this one's: it was made before holds said whose they were. */
export function queuedHere(
  arrival: Arrival,
  here = workspaceContext()?.id,
): boolean {
  if (arrival.state !== "queued") return false;
  const holds = arrival.queued ?? [];
  return (
    !holds.length ||
    holds.some((hold) => !hold.workspace_id || hold.workspace_id === here)
  );
}

/** The state in words. A queued arrival says in which other workspace it waits, and a last
 * listening that was cut or never settled is not called a failure. */
export function arrivalStateLine(
  arrival: Arrival,
  here = workspaceContext()?.id,
): string {
  if (arrival.state === "queued") {
    const elsewhere = [
      ...new Set(
        (arrival.queued ?? [])
          .filter((hold) => hold.workspace_id && hold.workspace_id !== here)
          .map((hold) => hold.workspace_name || hold.workspace_id),
      ),
    ];
    if (!elsewhere.length) return arrivalStateText.queued;
    return `${queuedHere(arrival, here) ? "Queued here and in" : "Queued in"} ${elsewhere.join(", ")}`;
  }
  if (arrival.state === "failed") {
    const last = arrival.listenings.at(-1)?.status;
    if (last === "interrupted") return "Last listening was interrupted";
    if (last === "unsettled") return "Last listening did not settle";
  }
  return arrivalStateText[arrival.state];
}

/** Who delivered an arrival, when it was an agent: `arpa` for `agent:arpa`. */
export const deliveringAgent = (arrival: Arrival) =>
  arrival.delivered_by?.startsWith("agent:")
    ? arrival.delivered_by.slice("agent:".length)
    : "";

export function describeArrival(arrival: Arrival): string {
  const measured = arrival.measured;
  const agent = deliveringAgent(arrival);
  return [
    `${measured.duration_seconds.toFixed(1)} s`,
    `${measured.sample_rate} Hz`,
    measured.channels === 1 ? "mono" : `${measured.channels} channels`,
    arrivalStateLine(arrival),
    agent ? `delivered by the agent ${agent}` : "",
    arrival.declared.device_label &&
    arrival.declared.device_label !== arrival.delivered_by
      ? `declared device: ${arrival.declared.device_label}`
      : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/**
 * Deliver audio to Khipu. The body is the file as it is; Khipu accepts it while a run is active
 * or the transport is held, and it starts no listening.
 */
export async function deliverArrival(
  file: Blob,
  sheet: DeclaredSheet,
  key: string,
  signal?: AbortSignal,
): Promise<Arrival> {
  if (!file.size || file.size > ARRIVAL_BYTES)
    throw new Error("Choose a nonempty audio file up to 96 MiB.");
  const generation = workspaceRequestSignal();
  const response = await fetch("/api/owner/arrivals", {
    method: "POST",
    cache: "no-store",
    body: file,
    headers: {
      "Content-Type": "application/octet-stream",
      "Idempotency-Key": key,
      "X-Khipu-Arrival": declaredHeader(sheet),
      ...workspaceMutationHeaders(),
    },
    signal: signal ? AbortSignal.any([signal, generation]) : generation,
  });
  assertResponseWorkspace(response);
  let value: any = null;
  try {
    value = JSON.parse(
      new TextDecoder().decode(
        await readBounded(response, 131072, { allowError: true }),
      ),
    );
  } catch {
    /* The status still says what happened. */
  }
  if (!response.ok || typeof value?.id !== "string")
    throw new Error(
      typeof value?.detail === "string"
        ? value.detail
        : "Khipu did not accept this delivery",
    );
  return value as Arrival;
}
