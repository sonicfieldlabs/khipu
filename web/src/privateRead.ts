import { backoffDelay, readError } from "./readLifecycle";
/** A private payload is retained only while its last successful access check has a lease. */
export const PRIVATE_LEASE_MS = 30000;
export type PrivateReadState<T> = {
  value: T | null;
  error: Error | null;
  loading: boolean;
  expiresAt: number;
};
type Options<T> = {
  load: (signal: AbortSignal, previous: T | null) => Promise<T>;
  change: (state: PrivateReadState<T>) => void;
  interval?: number | ((value: T | null) => number);
  lease?: number;
  now?: () => number;
  schedule?: (run: () => void, ms: number) => ReturnType<typeof setTimeout>;
  cancel?: (timer: ReturnType<typeof setTimeout> | undefined) => void;
};

export class PrivateRead<T> {
  state: PrivateReadState<T> = {
    value: null,
    error: null,
    loading: false,
    expiresAt: 0,
  };
  private stopped = false;
  private suspended = false;
  private polling = true;
  private failures = 0;
  private invalidated = false;
  private controller: AbortController | null = null;
  private pending: Promise<T> | null = null;
  private timer?: ReturnType<typeof setTimeout>;
  private expiry?: ReturnType<typeof setTimeout>;
  private now: () => number;
  private schedule: NonNullable<Options<T>["schedule"]>;
  private cancel: NonNullable<Options<T>["cancel"]>;

  constructor(private options: Options<T>) {
    this.now = options.now ?? Date.now;
    // Browser timers require their global receiver; do not invoke them as reader methods.
    this.schedule = options.schedule ?? ((run, ms) => setTimeout(run, ms));
    this.cancel = options.cancel ?? ((timer) => clearTimeout(timer));
  }
  private emit() {
    this.options.change({ ...this.state });
  }
  private abort() {
    this.invalidated = false;
    this.controller?.abort();
    this.controller = null;
    this.pending = null;
  }
  private next() {
    this.cancel(this.timer);
    if (this.stopped || this.suspended || !this.polling || this.pending) return;
    const interval = this.options.interval ?? 10000;
    const ms =
      typeof interval === "function" ? interval(this.state.value) : interval;
    this.timer = this.schedule(
      () => {
        void this.refresh().catch(() => {});
      },
      backoffDelay(ms, this.failures),
    );
  }
  private clear(error: Error | null = null) {
    this.cancel(this.expiry);
    this.state = { value: null, error, loading: !!this.pending, expiresAt: 0 };
    this.emit();
  }
  // Mutation and revision hints need a read started *after* the change.
  // Join a single trailing read without publishing the superseded snapshot.
  revalidate() {
    if (!this.pending) return this.refresh();
    this.invalidated = true;
    return this.pending.catch(() => undefined).then(() => this.refresh());
  }
  refresh(): Promise<T> {
    if (this.stopped || this.suspended)
      return Promise.reject(
        new DOMException("Private read cancelled", "AbortError"),
      );
    if (this.pending) return this.pending;
    this.cancel(this.timer);
    const controller = new AbortController();
    this.controller = controller;
    this.state = { ...this.state, loading: true };
    this.emit();
    // Start in a microtask so pending is set before synchronous failures/finalizers run.
    const pending = Promise.resolve()
      .then(() =>
        this.options.load(
          controller.signal,
          this.state.expiresAt > this.now() ? this.state.value : null,
        ),
      )
      .then((value) => {
        controller.signal.throwIfAborted();
        if (this.controller !== controller)
          throw new DOMException("Private read cancelled", "AbortError");
        if (this.invalidated) return value;
        this.failures = 0;
        this.cancel(this.expiry);
        this.state = {
          value,
          error: null,
          loading: false,
          expiresAt: this.now() + (this.options.lease ?? PRIVATE_LEASE_MS),
        };
        this.expiry = this.schedule(() => {
          // Expire the retained copy independently of a fresh access check in flight.
          this.clear(
            new Error(
              "Private evidence expired. Refresh or reopen this view to check current access.",
            ),
          );
          this.next();
        }, this.options.lease ?? PRIVATE_LEASE_MS);
        this.emit();
        return value;
      })
      .catch((error) => {
        if (this.controller === controller && !controller.signal.aborted) {
          this.failures = Math.min(this.failures + 1, 3);
          this.clear(readError(error, "Private evidence unavailable"));
        }
        throw error;
      })
      .finally(() => {
        if (this.controller !== controller) return;
        this.controller = null;
        this.pending = null;
        this.invalidated = false;
        this.state = { ...this.state, loading: false };
        this.emit();
        this.next();
      });
    this.pending = pending;
    return pending;
  }
  setPolling(polling: boolean) {
    if (this.polling === polling) return;
    this.polling = polling;
    this.cancel(this.timer);
    if (polling && !this.stopped && !this.suspended)
      void this.refresh().catch(() => {});
  }
  suspend() {
    this.suspended = true;
    this.cancel(this.timer);
    this.abort();
    this.clear();
  }
  resume() {
    if (this.stopped) return;
    this.suspended = false;
    void this.refresh().catch(() => {});
  }
  stop(notify = true) {
    this.stopped = true;
    this.cancel(this.timer);
    this.cancel(this.expiry);
    this.abort();
    if (notify) this.clear();
    else
      this.state = { value: null, error: null, loading: false, expiresAt: 0 };
  }
}
