/**
 * Live: follow Khipu's journal with a cursor.
 *
 * Start by reading the whole journal in pages, then poll for what comes after
 * the cursor. A 409 means Khipu reset its journal: forget everything and start
 * again. Errors back off, a hidden tab pauses, and nothing is ever written.
 */
import type { StationEvent } from "../contracts/types.ts";
import {
  loadFeedPage,
  loadHello,
  KhipuError,
  type Fetch,
  type Hello,
} from "./khipu.ts";

export interface LiveState {
  connection: "connecting" | "following" | "offline" | "refused";
  detail: string;
  hello: Hello | null;
  events: StationEvent[];
  epoch: string | null;
  offset: number;
  checkedAt?: string;
}

export interface LiveOptions {
  fetchImpl?: Fetch;
  intervalMs?: number;
  now?: () => number;
  visible?: () => boolean;
  schedule?: (work: () => void, ms: number) => unknown;
  cancel?: (handle: unknown) => void;
}

export class LiveFeed {
  state: LiveState = {
    connection: "connecting",
    detail: "Connecting to Khipu",
    hello: null,
    events: [],
    epoch: null,
    offset: 0,
  };
  private listeners = new Set<(state: LiveState) => void>();
  private timer: unknown;
  private controller: AbortController | null = null;
  private stopped = false;
  private failures = 0;
  private reconciledAt = -Infinity;
  private revision = "";
  private onVisibility = () => {
    if (!this.stopped && this.options.visible()) void this.poll();
  };
  private readonly options: Required<Omit<LiveOptions, "fetchImpl">> & {
    fetchImpl?: Fetch;
  };

  constructor(options: LiveOptions = {}) {
    this.options = {
      intervalMs: 2000,
      now: () => Date.now(),
      visible: () =>
        typeof document === "undefined" ||
        document.visibilityState !== "hidden",
      schedule: (work, ms) => setTimeout(work, ms),
      cancel: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
      ...options,
    };
  }

  subscribe(listener: (state: LiveState) => void) {
    this.listeners.add(listener);
    listener(this.state);
    return () => this.listeners.delete(listener);
  }

  private publish(patch: Partial<LiveState>) {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener(this.state);
  }

  start() {
    this.stopped = false;
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", this.onVisibility);
    void this.poll();
  }

  stop() {
    this.stopped = true;
    if (typeof document !== "undefined")
      document.removeEventListener("visibilitychange", this.onVisibility);
    this.options.cancel(this.timer);
    this.controller?.abort();
  }

  /** One poll: hello, then every page after the cursor. Exposed for tests. */
  async poll(): Promise<void> {
    if (this.stopped) return;
    if (!this.options.visible()) {
      if (this.state.hello !== null) this.publish({ hello: null });
      if (typeof document === "undefined")
        return this.next(this.options.intervalMs);
      return;
    }
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    const signal = AbortSignal.any([
      controller.signal,
      AbortSignal.timeout(30_000),
    ]);
    try {
      const hello = await loadHello(this.options.fetchImpl, signal);
      let { epoch, offset, events } = this.state;
      const revision = JSON.stringify([
        hello.epoch,
        hello.settings_revision,
        hello.sharing,
      ]);
      // Rebuild the disclosed view periodically: permissions can change without
      // adding a journal event. The immutable journal and its ordinals stay intact.
      const reconcile =
        revision !== this.revision ||
        this.options.now() - this.reconciledAt >= 5000;
      if (reconcile) ({ offset, events } = { offset: 0, events: [] });
      if (epoch && hello.epoch !== epoch)
        ({ epoch, offset, events } = { epoch: null, offset: 0, events: [] });
      const previous = new Map(
        this.state.events.map((event) => [event.id, event]),
      );
      const projected = new Map(events.map((event) => [event.id, event]));
      let complete = false;
      for (let pages = 0; pages < 200; pages += 1) {
        let page;
        try {
          page = await loadFeedPage(
            epoch ?? hello.epoch,
            offset,
            this.options.fetchImpl,
            signal,
          );
        } catch (error) {
          if (error instanceof KhipuError && error.status === 409) {
            // Khipu reset its journal between two reads: start again from nothing.
            if (controller.signal.aborted || this.stopped) return;
            this.publish({ hello: null, epoch: null, offset: 0, events: [] });
            return this.next(0);
          }
          throw error;
        }
        if (
          page.epoch !== hello.epoch ||
          (page.settings_revision !== undefined &&
            page.settings_revision !== hello.settings_revision)
        )
          throw new KhipuError(
            "Sharing changed during replay; reconnecting",
            409,
          );
        epoch = page.epoch;
        offset = page.offset;
        for (const event of page.events) {
          const old = previous.get(event.id);
          projected.set(
            event.id,
            old && JSON.stringify(old) === JSON.stringify(event) ? old : event,
          );
        }
        if (!page.has_more) {
          complete = true;
          break;
        }
        if (page.offset <= page.after)
          throw new KhipuError("Feed cursor did not advance", 502);
      }
      if (controller.signal.aborted || this.stopped) return;
      if (!complete)
        throw new KhipuError(
          "Journal exceeds the 100000-event replay limit; use History for a session",
          413,
        );
      this.failures = 0;
      this.revision = revision;
      if (reconcile) this.reconciledAt = this.options.now();
      const ordered = [...projected.values()].sort((a, b) => {
        const left = [
          a.order_at ?? "",
          a.evidence.store,
          a.evidence.locator,
          a.id,
        ];
        const right = [
          b.order_at ?? "",
          b.evidence.store,
          b.evidence.locator,
          b.id,
        ];
        for (let i = 0; i < left.length; i++)
          if (left[i] !== right[i]) return left[i] < right[i] ? -1 : 1;
        return 0;
      });
      const stable =
        ordered.length === this.state.events.length &&
        ordered.every((event, i) => event === this.state.events[i]);
      this.publish({
        connection: "following",
        detail: "",
        hello,
        epoch,
        offset,
        events: stable ? this.state.events : ordered,
        checkedAt: new Date(this.options.now()).toISOString(),
      });
      this.next(this.options.intervalMs);
    } catch (error) {
      if (controller.signal.aborted || this.stopped) return;
      this.failures += 1;
      const status = error instanceof KhipuError ? error.status : 0;
      this.publish({
        hello: null,
        events: [],
        epoch: null,
        offset: 0,
        connection: status === 401 || status === 403 ? "refused" : "offline",
        detail:
          error instanceof Error ? error.message : "Khipu is not reachable.",
      });
      this.next(Math.min(this.options.intervalMs * 2 ** this.failures, 30_000));
    }
  }

  private next(ms: number) {
    if (this.stopped) return;
    this.options.cancel(this.timer);
    this.timer = this.options.schedule(() => void this.poll(), ms);
  }
}
