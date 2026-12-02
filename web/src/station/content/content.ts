/**
 * Text arrives separately from events, and only when asked for: a summary, a
 * tag list, a source label, a decision's reason, a sound's title. Khipu decides
 * each one at the time of asking, under current visibility and the operator's
 * settings, and says which state it is in. Live answers have a short disclosure lease;
 * expiry or a session change erases them, including late in-flight responses.
 */
import { useEffect, useSyncExternalStore } from "react";
import { khipuJson, type Fetch } from "../sources/khipu.ts";
import { readContentAnswer, referenceKey } from "../contracts/content.ts";

export type ContentRef = Record<string, string | number>;

export interface ContentItem {
  state:
    | "shared"
    | "withheld"
    | "not_shared"
    | "missing"
    | "unavailable"
    | "invalid"
    | "pending";
  text?: string;
  tags?: string[];
  reason?: string;
}

export const refKey = referenceKey;

const BATCH = 50;

export class ContentStore {
  private items = new Map<string, ContentItem>();
  private queue = new Map<string, ContentRef>();
  private listeners = new Set<() => void>();
  private timer: ReturnType<typeof setTimeout> | undefined;
  private generation = 0;
  private controllers = new Set<AbortController>();
  private leases = new Map<string, number>();
  private active = new Map<string, { ref: ContentRef; count: number }>();
  private suspended = false;
  private expiryTimer: ReturnType<typeof setTimeout> | undefined;
  version = 0;

  invalidate(suspended = false) {
    if (this.offline) return;
    this.generation += 1;
    this.suspended = suspended;
    for (const controller of this.controllers) controller.abort();
    this.controllers.clear();
    clearTimeout(this.timer);
    clearTimeout(this.expiryTimer);
    this.timer = undefined;
    this.items.clear();
    this.leases.clear();
    this.queue.clear();
    this.changed();
    if (!suspended) this.refresh();
  }

  refresh() {
    if (this.offline || this.suspended || this.controllers.size) return;
    for (const [key, { ref }] of this.active) this.queue.set(key, ref);
    if (this.queue.size && !this.timer)
      this.timer = setTimeout(() => void this.flush(), 0);
  }

  watch(refs: ContentRef[]) {
    for (const ref of refs) {
      const key = refKey(ref);
      const row = this.active.get(key);
      this.active.set(key, { ref, count: (row?.count || 0) + 1 });
    }
    this.want(refs);
    return () => {
      for (const ref of refs) {
        const key = refKey(ref),
          row = this.active.get(key);
        if (row && --row.count === 0) this.active.delete(key);
      }
    };
  }

  private expire() {
    clearTimeout(this.expiryTimer);
    for (const [key, until] of this.leases)
      if (until <= Date.now()) {
        this.leases.delete(key);
        this.items.delete(key);
      }
    this.changed();
    if (this.leases.size)
      this.expiryTimer = setTimeout(
        () => this.expire(),
        Math.max(0, Math.min(...this.leases.values()) - Date.now()),
      );
  }

  /**
   * With `offline`, the store asks nobody: what was primed is all it knows, and any other
   * ref is unavailable for the reason given (a package holds only what it was written with).
   */
  constructor(
    private readonly fetchImpl?: Fetch,
    private readonly offline?: string,
  ) {}

  /** Set an answer directly: for server rendering and tests, never from a guess. */
  prime(ref: ContentRef, item: ContentItem) {
    this.items.set(refKey(ref), item);
    this.changed();
  }

  get(ref: ContentRef | undefined): ContentItem | undefined {
    if (!ref) return undefined;
    const key = refKey(ref),
      until = this.leases.get(key);
    return until !== undefined && until <= Date.now()
      ? undefined
      : this.items.get(key);
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private changed() {
    this.version += 1;
    for (const listener of this.listeners) listener();
  }

  /** Ask for any refs not yet known. Requests are batched and deduplicated. */
  want(refs: ContentRef[]) {
    if (this.suspended) return;
    let added = false;
    if (this.offline) {
      for (const ref of refs)
        if (!this.items.has(refKey(ref))) {
          this.items.set(refKey(ref), {
            state: "unavailable",
            reason: this.offline,
          });
          added = true;
        }
      if (added) this.changed();
      return;
    }
    for (const ref of refs) {
      const key = refKey(ref);
      if (
        (!this.get(ref) || this.get(ref)?.state === "unavailable") &&
        !this.queue.has(key)
      ) {
        this.queue.set(key, ref);
        added = true;
      }
    }
    if (added && !this.timer)
      this.timer = setTimeout(() => void this.flush(), 60);
  }

  async flush() {
    clearTimeout(this.timer);
    this.timer = undefined;
    if (this.suspended || this.controllers.size) return;
    const generation = this.generation;
    const controller = new AbortController();
    const signal = AbortSignal.any([
      controller.signal,
      AbortSignal.timeout(5000),
    ]);
    const started = Date.now();
    const batch = [...this.queue.entries()].slice(0, BATCH);
    if (!batch.length) return;
    this.controllers.add(controller);
    for (const [key] of batch) {
      this.queue.delete(key);
      if (!this.items.has(key)) this.items.set(key, { state: "pending" });
    }
    const query = batch
      .map(([, ref]) => "ref=" + encodeURIComponent(JSON.stringify(ref)))
      .join("&");
    try {
      const answers = contentAnswers(
        await khipuJson<unknown>(`content?${query}`, this.fetchImpl, signal),
        batch.map(([key]) => key),
      );
      if (generation !== this.generation || signal.aborted) return;
      for (const [key] of batch) {
        this.items.set(
          key,
          answers.get(key) ?? {
            state: "unavailable",
            reason: "Khipu returned no answer for this reference; retry",
          },
        );
        this.leases.set(key, started + 5000);
      }
    } catch (error) {
      if (generation !== this.generation) return;
      for (const [key] of batch)
        this.items.set(key, {
          state: "unavailable",
          reason: error instanceof Error ? error.message : "unavailable",
        });
    } finally {
      this.controllers.delete(controller);
    }
    this.expire();
    if (this.queue.size) this.timer = setTimeout(() => void this.flush(), 0);
  }
}

/**
 * A live content response, checked before anything in it is shown. Every answer must name one
 * of the references asked for, once; a malformed envelope or answer, an unexpected or repeated
 * reference refuses the whole response, and its references become unavailable and are asked
 * again. Text and tags on an answer that is not `shared` are dropped.
 */
export function contentAnswers(
  value: unknown,
  requested: string[],
): Map<string, ContentItem> {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    throw new Error("Malformed content response");
  const envelope = value as Record<string, unknown>;
  if (
    envelope.contract !== "telar/station-content/v1" ||
    envelope.audience !== "local" ||
    !Array.isArray(envelope.items) ||
    envelope.items.length > requested.length
  )
    throw new Error("Malformed content response");
  const wanted = new Set(requested);
  const answers = new Map<string, ContentItem>();
  for (const raw of envelope.items) {
    const answer = readContentAnswer(raw, "clear");
    if (!answer.ok) throw new Error("Malformed content answer");
    const key = refKey(answer.ref);
    if (!wanted.has(key))
      throw new Error("Content answer for a reference that was not asked for");
    if (answers.has(key)) throw new Error("Duplicate content answer");
    answers.set(key, answer.item);
  }
  return answers;
}

const noopSubscribe = () => () => {};

/** Subscribe a component to a store and request the refs it shows. */
export function useContent(
  store: ContentStore | null,
  refs: ContentRef[],
): ContentStore | null {
  useSyncExternalStore(
    store?.subscribe ?? noopSubscribe,
    () => store?.version ?? 0,
    () => 0,
  );
  const key = refs.map(refKey).join("|");
  useEffect(() => {
    return store?.watch(refs);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store, key]);
  return store;
}

/** What to show for a ref's state when there is no text. */
export function absence(item: ContentItem | undefined, noun = "Text"): string {
  if (!item || item.state === "pending") return `${noun} loading…`;
  switch (item.state) {
    case "withheld":
      return `${noun} withheld under current policy`;
    case "not_shared":
      return `${noun} not shared by Khipu`;
    case "missing":
      return `No ${noun.toLowerCase()} recorded`;
    default:
      return `${noun} unavailable`;
  }
}
