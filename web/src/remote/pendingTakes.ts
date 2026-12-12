import type { DeclaredSheet } from "../arrivals";
import type { TakeStart } from "./recorder";

/**
 * Takes recorded on this phone and not yet received by Khipu. Each keeps the key it was first
 * sent with, so sending it again after a cut answers with the first receipt; it is deleted when
 * Khipu confirms the receipt or when the operator discards it. Nothing else of Khipu is kept on
 * the phone.
 *
 * A take is in one of three states:
 * - `unsent`: recorded and kept, never sent. It waits for the operator to choose it, write its
 *   note and send it. Nothing sends it by itself.
 * - `sent`: the operator sent it and Khipu's answer did not arrive. Opening the page or showing
 *   it again sends it once more with the same key, which never receives it twice.
 * - `refused`: Khipu answered that it will not take it (not audio, too large, a sheet it
 *   refuses). It is never sent again; the page says why and offers to discard it.
 */
export type TakeState = "unsent" | "sent" | "refused";

export type PendingTake = {
  key: string;
  blob: Blob;
  sheet: DeclaredSheet;
  sha256: string | null;
  seconds: number;
  created_at: string;
  /** Absent on takes kept before states existed: those are read as `unsent`. */
  state?: TakeState;
  /** Only a retry to this same workspace may run automatically. */
  destination?: string | null;
  /** Why Khipu refused it, in its own words. */
  error?: string;
  /** Rebuilt from its parts after the page was closed while it was recorded. */
  recovered?: boolean;
};

export const stateOf = (take: PendingTake): TakeState => take.state ?? "unsent";

const DATABASE = "khipu-remote";
const STORE = "pending-takes";
// A take being recorded: what began it, and its parts as they are written.
const RECORDING = "recording";
const PARTS = "take-parts";

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("This browser keeps no takes"));
      return;
    }
    const request = indexedDB.open(DATABASE, 2);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE))
        db.createObjectStore(STORE, { keyPath: "key" });
      if (!db.objectStoreNames.contains(RECORDING))
        db.createObjectStore(RECORDING, { keyPath: "key" });
      if (!db.objectStoreNames.contains(PARTS))
        db.createObjectStore(PARTS, { keyPath: ["key", "index"] });
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("No take store"));
  });
}

async function within<T>(
  names: string | string[],
  mode: IDBTransactionMode,
  work: (transaction: IDBTransaction) => IDBRequest<T> | void,
): Promise<T | undefined> {
  const db = await open();
  try {
    return await new Promise<T | undefined>((resolve, reject) => {
      const transaction = db.transaction(names, mode);
      const request = work(transaction);
      transaction.oncomplete = () =>
        resolve(request ? request.result : undefined);
      transaction.onerror = () =>
        reject(transaction.error ?? new Error("The take store refused"));
      transaction.onabort = () =>
        reject(transaction.error ?? new Error("The take store refused"));
    });
  } finally {
    db.close();
  }
}

/** Keep a take until Khipu receives it. False when the phone cannot keep it. */
export async function keepTake(take: PendingTake): Promise<boolean> {
  try {
    await within(STORE, "readwrite", (t) => t.objectStore(STORE).put(take));
    return true;
  } catch {
    return false;
  }
}

/** Change what is kept of a take; false when it is no longer kept or cannot be written. */
export async function updateTake(
  key: string,
  changes: Partial<PendingTake>,
): Promise<boolean> {
  try {
    let found = false;
    await within(STORE, "readwrite", (t) => {
      const store = t.objectStore(STORE);
      const request = store.get(key);
      request.onsuccess = () => {
        if (!request.result) return;
        found = true;
        store.put({ ...request.result, ...changes, key });
      };
    });
    return found;
  } catch {
    return false;
  }
}

export async function pendingTakes(): Promise<PendingTake[]> {
  try {
    const all =
      (await within(STORE, "readonly", (t) => t.objectStore(STORE).getAll())) ??
      [];
    return (all as PendingTake[]).sort((a, b) =>
      a.created_at.localeCompare(b.created_at),
    );
  } catch {
    return [];
  }
}

export async function forgetTake(key: string): Promise<void> {
  try {
    await within(STORE, "readwrite", (t) => t.objectStore(STORE).delete(key));
  } catch {
    // Nothing kept, nothing to forget.
  }
}

// -- a take while it is recorded ------------------------------------------------------------------

export type Recording = TakeStart & {
  key: string;
  device: string;
  location?: DeclaredSheet["location"];
};

const partsOf = (key: string) => IDBKeyRange.bound([key, 0], [key, Infinity]);

/** The take begins: what a recovery needs is kept before any part. */
export async function beginRecording(recording: Recording): Promise<boolean> {
  try {
    await within(RECORDING, "readwrite", (t) =>
      t.objectStore(RECORDING).put(recording),
    );
    return true;
  } catch {
    return false;
  }
}

/** One part of the take, in order, with the seconds the take has reached. */
export async function keepPart(
  key: string,
  index: number,
  blob: Blob,
  seconds: number,
): Promise<boolean> {
  try {
    await within(PARTS, "readwrite", (t) =>
      t.objectStore(PARTS).put({ key, index, blob, seconds }),
    );
    return true;
  } catch {
    return false;
  }
}

/** The take ended and is kept whole (or was cancelled): its parts go. */
export async function endRecording(key: string): Promise<void> {
  try {
    await within([RECORDING, PARTS], "readwrite", (t) => {
      t.objectStore(RECORDING).delete(key);
      t.objectStore(PARTS).delete(partsOf(key));
    });
  } catch {
    // Nothing kept, nothing to clear.
  }
}

/**
 * Takes whose page was closed while they were recorded: what began each, and the parts kept
 * until then, in order. A take already kept whole is not among them.
 */
export async function interruptedRecordings(): Promise<
  { recording: Recording; parts: Blob[]; seconds: number }[]
> {
  try {
    const recordings =
      ((await within(RECORDING, "readonly", (t) =>
        t.objectStore(RECORDING).getAll(),
      )) as Recording[] | undefined) ?? [];
    const kept = new Set((await pendingTakes()).map((take) => take.key));
    const out = [];
    for (const recording of recordings) {
      if (kept.has(recording.key)) {
        await endRecording(recording.key);
        continue;
      }
      const rows =
        ((await within(PARTS, "readonly", (t) =>
          t.objectStore(PARTS).getAll(partsOf(recording.key)),
        )) as { index: number; blob: Blob; seconds: number }[] | undefined) ??
        [];
      rows.sort((a, b) => a.index - b.index);
      out.push({
        recording,
        parts: rows.map((row) => row.blob),
        seconds: rows.at(-1)?.seconds ?? 0,
      });
    }
    return out;
  } catch {
    return [];
  }
}
