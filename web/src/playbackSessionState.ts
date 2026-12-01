export type PlaybackState = { enabled: boolean; busy: boolean; error: string };

/** One component lifetime; late responses can never unlock a newer session. */
export class PlaybackSessionState {
  state: PlaybackState = { enabled: false, busy: false, error: "" };
  private disposed = false;
  private controller: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private mutate: (enabled: boolean, signal: AbortSignal) => Promise<void>;
  private publish: (state: PlaybackState) => void;
  private gate: (enabled: boolean) => void;
  private lifetime: number;

  constructor(
    mutate: (enabled: boolean, signal: AbortSignal) => Promise<void>,
    publish: (state: PlaybackState) => void,
    gate: (enabled: boolean) => void,
    lifetime = 900000,
  ) {
    this.mutate = mutate;
    this.publish = publish;
    this.gate = gate;
    this.lifetime = lifetime;
  }

  async change() {
    if (this.disposed || this.state.busy) return;
    const next = !this.state.enabled;
    const controller = new AbortController();
    this.controller = controller;
    this.update({ ...this.state, busy: true, error: "" });
    // Lock locally immediately even if the server is unreachable.
    if (!next) this.lock();
    try {
      await this.mutate(next, controller.signal);
      if (this.disposed || controller.signal.aborted) return;
      this.gate(next);
      clearTimeout(this.timer);
      this.update({ enabled: next, busy: false, error: "" });
      if (next) this.timer = setTimeout(() => this.lock(), this.lifetime);
    } catch (error) {
      if (!this.disposed) {
        this.lock();
        this.update({
          enabled: false,
          busy: false,
          error:
            error instanceof Error
              ? error.message
              : "Playback session could not be changed.",
        });
      }
    } finally {
      if (!this.disposed && this.state.busy)
        this.update({ ...this.state, busy: false });
    }
  }

  private update(state: PlaybackState) {
    this.state = state;
    this.publish(state);
  }

  private lock() {
    clearTimeout(this.timer);
    this.gate(false);
    this.update({ ...this.state, enabled: false });
  }

  dispose() {
    this.disposed = true;
    this.controller?.abort();
    clearTimeout(this.timer);
    this.gate(false);
  }
}
