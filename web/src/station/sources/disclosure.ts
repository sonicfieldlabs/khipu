/** Short-lived disclosure for connected views, separate from immutable offline packages. */
import { useEffect, useMemo, useSyncExternalStore } from "react";
import { player } from "../audio/player.ts";
import type { ContentStore } from "../content/content.ts";
import { loadHello, type Hello, type Fetch } from "./khipu.ts";

export class DisclosureSession {
  hello: Hello | null = null;
  revision = 0;
  private identity = "";
  private listeners = new Set<() => void>();
  private controller?: AbortController;
  private timer?: ReturnType<typeof setTimeout>;
  private lease?: ReturnType<typeof setTimeout>;
  private stopped = true;
  constructor(
    private content: ContentStore,
    private fetchImpl?: Fetch,
  ) {}
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  private emit() {
    this.revision += 1;
    for (const listener of this.listeners) listener();
  }
  invalidate = () => {
    this.controller?.abort();
    clearTimeout(this.lease);
    this.hello = null;
    this.content.invalidate(true);
    player.invalidateLive();
    this.emit();
  };
  start() {
    this.stopped = false;
    this.invalidate();
    void this.poll();
  }
  resume() {
    if (this.stopped) return;
    clearTimeout(this.timer);
    void this.poll();
  }
  stop() {
    this.stopped = true;
    clearTimeout(this.timer);
    this.invalidate();
  }
  private async poll() {
    if (this.stopped) return;
    if (
      typeof document !== "undefined" &&
      document.visibilityState === "hidden"
    ) {
      this.invalidate();
      return;
    }
    const controller = new AbortController();
    this.controller = controller;
    const started = Date.now();
    try {
      const hello = await loadHello(
        this.fetchImpl,
        AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
      );
      if (
        controller.signal.aborted ||
        this.stopped ||
        this.controller !== controller
      )
        return;
      const identity = JSON.stringify([
        hello.workspace,
        hello.epoch,
        hello.settings_revision,
        hello.sharing,
      ]);
      if (!this.hello || this.identity !== identity) {
        this.content.invalidate();
        player.invalidateLive();
      }
      this.identity = identity;
      this.hello = hello;
      this.content.refresh();
      clearTimeout(this.lease);
      this.lease = setTimeout(
        this.invalidate,
        Math.max(0, started + 5000 - Date.now()),
      );
      this.emit();
    } catch {
      if (!this.stopped && this.controller === controller) this.invalidate();
    } finally {
      if (!this.stopped && this.controller === controller)
        this.timer = setTimeout(() => void this.poll(), 2000);
    }
  }
}

export function useDisclosure(
  content: ContentStore,
  active: boolean,
): Hello | null {
  // This hook's store is stable for the page; mode changes revoke all connected disclosures.
  const session = useMemo(() => new DisclosureSession(content), [content]);
  useSyncExternalStore(
    session.subscribe,
    () => session.revision,
    () => 0,
  );
  useEffect(() => {
    if (!active) return;
    const onVisibility = () => {
      if (document.visibilityState === "hidden") session.invalidate();
      else session.resume();
    };
    document.addEventListener("visibilitychange", onVisibility);
    session.start();
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      session.stop();
    };
  }, [session, active]);
  return active ? session.hello : null;
}
