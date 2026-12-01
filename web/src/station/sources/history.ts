/**
 * A connected History timeline under a disclosure lease (V01).
 *
 * A session's timeline is a projection of Khipu's receipts under the sharing settings and owner
 * permissions of the moment it is read. Its execution facts are historical; which of them may be
 * shown is current. So the reader never keeps a timeline past the conditions it was read under:
 *
 * - it loads only while the disclosure session holds a current hello;
 * - a change of workspace, generation, journal epoch, sharing revision or sharing settings
 *   clears the timeline at once and reads it again;
 * - losing disclosure (a hidden page, an unreachable Khipu, a lapsed hello) clears it and pauses;
 * - it is read again every `refreshMs`, because an owner can withdraw permission without any
 *   journal event; a replacement is published only when it has arrived whole;
 * - a timeline not confirmed within `leaseMs` of the start of its last successful read is
 *   cleared, so a stalled refresh cannot keep old permissions on screen;
 * - a response to an earlier request, session or identity is discarded.
 *
 * Offline packages do not use this: they are dated copies, and say so.
 */
import type { Timeline } from "../contracts/types.ts";
import type { Hello } from "./khipu.ts";

export type HistoryStatus =
  "idle" | "paused" | "loading" | "rechecking" | "ready" | "error";

export interface HistoryTimelineState {
  key: string;
  timeline: Timeline | null;
  status: HistoryStatus;
  error: string;
}

export interface HistoryTimelineOptions {
  load: (key: string, signal: AbortSignal) => Promise<Timeline>;
  refreshMs?: number;
  leaseMs?: number;
  now?: () => number;
  schedule?: (
    callback: () => void,
    ms: number,
  ) => ReturnType<typeof setTimeout>;
  cancel?: (timer: ReturnType<typeof setTimeout> | undefined) => void;
}

/** Everything in a hello that decides what a timeline may show. */
export const disclosureIdentity = (hello: Hello | null): string | null =>
  hello
    ? JSON.stringify([
        hello.workspace?.id,
        hello.workspace?.generation,
        hello.epoch,
        hello.settings_revision,
        hello.sharing,
      ])
    : null;

export class HistoryTimeline {
  state: HistoryTimelineState = {
    key: "",
    timeline: null,
    status: "idle",
    error: "",
  };
  readonly refreshMs: number;
  readonly leaseMs: number;
  private identity: string | null = null;
  private generation = 0;
  private controller: AbortController | null = null;
  private refreshTimer: ReturnType<typeof setTimeout> | undefined;
  private leaseTimer: ReturnType<typeof setTimeout> | undefined;
  private listeners = new Set<() => void>();
  private stopped = false;
  private readonly now: () => number;
  private readonly schedule: NonNullable<HistoryTimelineOptions["schedule"]>;
  private readonly cancel: NonNullable<HistoryTimelineOptions["cancel"]>;

  constructor(private readonly options: HistoryTimelineOptions) {
    this.refreshMs = options.refreshMs ?? 10_000;
    this.leaseMs = options.leaseMs ?? 30_000;
    this.now = options.now ?? Date.now;
    this.schedule =
      options.schedule ?? ((callback, ms) => setTimeout(callback, ms));
    this.cancel = options.cancel ?? ((timer) => clearTimeout(timer));
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private set(patch: Partial<HistoryTimelineState>) {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }

  /** Choose a session. An empty key shows nothing. */
  select(key: string) {
    if (key === this.state.key) return;
    this.set({ key, timeline: null, error: "" });
    if (!key) {
      this.halt();
      this.set({ status: "idle" });
      return;
    }
    if (this.identity === null) {
      this.halt();
      this.set({ status: "paused" });
      return;
    }
    void this.read(true);
  }

  /** The disclosure conditions now in force; null while there is no current hello. */
  setIdentity(identity: string | null) {
    const paused = this.state.status === "paused";
    const changed = identity !== this.identity;
    this.identity = identity;
    if (identity === null) {
      if (!paused || this.state.timeline) {
        this.halt();
        this.set({
          timeline: null,
          status: this.state.key ? "paused" : "idle",
        });
      }
      return;
    }
    if (!this.state.key) return;
    if (changed || paused) void this.read(true);
  }

  /** Read the selected session again now, keeping what is shown until the answer arrives. */
  retry() {
    if (this.state.key && this.identity !== null) void this.read(false);
  }

  /** Resume a stopped source; disclosure must be confirmed again by the host. */
  start() {
    this.stopped = false;
  }

  stop() {
    this.stopped = true;
    this.halt();
    this.identity = null;
    this.set({
      timeline: null,
      status: this.state.key ? "paused" : "idle",
      error: "",
    });
  }

  private halt() {
    this.generation += 1;
    this.controller?.abort();
    this.controller = null;
    this.cancel(this.refreshTimer);
    this.cancel(this.leaseTimer);
    this.refreshTimer = this.leaseTimer = undefined;
  }

  private async read(clear: boolean) {
    if (this.stopped) return;
    this.cancel(this.refreshTimer);
    this.refreshTimer = undefined;
    this.generation += 1;
    const generation = this.generation;
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    if (clear) {
      this.cancel(this.leaseTimer);
      this.leaseTimer = undefined;
      this.set({
        timeline: null,
        status: this.state.timeline ? "rechecking" : "loading",
        error: "",
      });
    }
    const started = this.now();
    const key = this.state.key;
    try {
      const timeline = await this.options.load(key, controller.signal);
      if (
        generation !== this.generation ||
        controller.signal.aborted ||
        this.stopped
      )
        return;
      if (timeline.session.key !== key)
        throw new Error("Khipu answered for a different session");
      this.set({ timeline, status: "ready", error: "" });
      this.cancel(this.leaseTimer);
      // Replaced by every confirming read and cancelled by every clear, so when it fires it is
      // the lease of the timeline on screen.
      this.leaseTimer = this.schedule(
        () => this.expire(),
        Math.max(0, started + this.leaseMs - this.now()),
      );
      this.refreshTimer = this.schedule(
        () => void this.read(false),
        this.refreshMs,
      );
    } catch (error) {
      if (generation !== this.generation || this.stopped) return;
      this.cancel(this.leaseTimer);
      this.leaseTimer = undefined;
      this.set({
        timeline: null,
        status: "error",
        error: error instanceof Error ? error.message : "Timeline unavailable",
      });
      // Try again on the same cadence; a withdrawn permission or an outage may be temporary.
      this.refreshTimer = this.schedule(
        () => void this.read(false),
        this.refreshMs,
      );
    } finally {
      if (this.controller === controller) this.controller = null;
    }
  }

  /** A timeline whose lease lapsed without a confirming read. */
  private expire() {
    if (this.stopped || !this.state.timeline) return;
    this.set({ timeline: null, status: "rechecking" });
  }
}
