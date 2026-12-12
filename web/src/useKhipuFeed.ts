import { backoffDelay, errorMessage } from "./readLifecycle";
import { useSyncExternalStore } from "react";
import { request as read } from "./api";
import { PRIVATE_LEASE_MS } from "./privateRead";
import { usePanelActive } from "./PanelActivity";
import { visibleRoute } from "./visibility";
import {
  CHANGE_CONTRACT,
  monitoringEvents,
  StreamUnavailableError,
} from "./monitoringEvents";
export const stackVisible = () =>
  visibleRoute(location.pathname, document.visibilityState, "feed");
let snapshot: { data: any; error: string; expiresAt: number } = {
  data: null,
  error: "",
  expiresAt: 0,
};
const subscribers = new Set<() => void>();
let refreshPending = false;
let expiry: ReturnType<typeof setTimeout> | undefined;
let timer: ReturnType<typeof setTimeout> | undefined,
  request: AbortController | null = null;
let events: AbortController | null = null;
let eventTimer: ReturnType<typeof setTimeout> | undefined;
let hintTimer: ReturnType<typeof setTimeout> | undefined;
let cursor: string | null = null;
let eventFailures = 0;
let readFailures = 0;
let lastHintRead = -Infinity;
function stopEvents() {
  clearTimeout(eventTimer);
  eventTimer = undefined;
  clearTimeout(hintTimer);
  hintTimer = undefined;
  events?.abort();
  events = null;
  cursor = null;
  eventFailures = 0;
  readFailures = 0;
  lastHintRead = -Infinity;
}
function invalidateTelemetry() {
  clearTimeout(expiry);
  request?.abort();
  request = null;
  refreshPending = false;
  snapshot = { data: null, error: "", expiresAt: 0 };
  notify();
}
function hintedRefresh() {
  // Collapse bursts into at most one fresh snapshot per second. A hint never
  // renews private access; only a successful monitoring/state response can.
  if (hintTimer !== undefined || readFailures) return;
  hintTimer = setTimeout(
    () => {
      hintTimer = undefined;
      lastHintRead = Date.now();
      void refresh();
    },
    Math.max(0, 1000 - (Date.now() - lastHintRead)),
  );
}
async function startEvents() {
  clearTimeout(eventTimer);
  eventTimer = undefined;
  if (events || eventFailures >= 3 || !subscribers.size || !stackVisible())
    return;
  const controller = new AbortController();
  events = controller;
  try {
    await monitoringEvents(cursor, controller.signal, (hint) => {
      if (events !== controller || controller.signal.aborted || !stackVisible())
        return;
      cursor = hint.cursor;
      if (hint.kind === "heartbeat") return;
      if (hint.kind === "gap" || hint.kind === "fallback")
        invalidateTelemetry();
      hintedRefresh();
    });
    eventFailures = 0;
  } catch (err) {
    if (events !== controller || controller.signal.aborted) return;
    cursor = null;
    if (err instanceof StreamUnavailableError) {
      eventFailures = err.permanent ? 3 : eventFailures + 1;
      return;
    }
    eventFailures += 1;
    invalidateTelemetry();
    hintedRefresh();
  } finally {
    if (events !== controller) return;
    events = null;
    if (subscribers.size && stackVisible() && eventFailures < 3)
      eventTimer = setTimeout(startEvents, 1000 * 2 ** eventFailures);
  }
}
function notify() {
  for (const listener of subscribers) listener();
}
async function refresh() {
  clearTimeout(timer);
  if (!subscribers.size || !stackVisible()) return;
  if (request) {
    refreshPending = true;
    return;
  }
  refreshPending = false;
  const controller = new AbortController();
  request = controller;
  try {
    const value = await read("/api/owner/monitoring/state", {
      signal: controller.signal,
      timeout: 30000,
      fallback: "Khipu status unavailable",
    });
    if (!controller.signal.aborted) {
      readFailures = 0;
      snapshot = {
        data: value,
        error: "",
        expiresAt: Date.now() + PRIVATE_LEASE_MS,
      };
      clearTimeout(expiry);
      expiry = setTimeout(() => {
        request?.abort();
        request = null;
        snapshot = {
          data: null,
          error: "Private telemetry expired. Checking current access again.",
          expiresAt: 0,
        };
        notify();
        void refresh();
      }, PRIVATE_LEASE_MS);
      notify();
      if (value.change_stream?.contract === CHANGE_CONTRACT && !eventTimer)
        void startEvents();
    }
  } catch (e) {
    if (!controller.signal.aborted) {
      readFailures = Math.min(5, readFailures + 1);
      // A failed permission recheck must remove retained private telemetry.
      clearTimeout(expiry);
      snapshot = {
        data: null,
        error: errorMessage(e, "Khipu status unavailable"),
        expiresAt: 0,
      };
      notify();
    }
  } finally {
    // An aborted old generation must not clear a newer request or its timer.
    if (request !== controller) return;
    request = null;
    if (subscribers.size && stackVisible()) {
      const active =
        snapshot.data?.transport?.queue?.queued > 0 ||
        snapshot.data?.transport?.queue?.dispatching > 0 ||
        snapshot.data?.transport?.active > 0 ||
        snapshot.data?.transport?.requests > 0 ||
        (snapshot.data?.runs || []).some((r: any) =>
          ["running", "stopping"].includes(r.status),
        ) ||
        (snapshot.data?.programs || []).some((p: any) =>
          ["running", "paused", "pausing", "stopping"].includes(p.status),
        ) ||
        (snapshot.data?.paths || []).some((p: any) =>
          ["running", "paused", "stopping"].includes(p.status),
        ) ||
        (snapshot.data?.swarms || []).some((s: any) =>
          ["running", "paused", "stopping"].includes(s.status),
        ) ||
        (snapshot.data?.transport?.actions || []).some((a: any) =>
          ["running", "capturing", "cancelling"].includes(a.status),
        );
      timer = setTimeout(
        refresh,
        readFailures
          ? backoffDelay(1000, readFailures, 30000)
          : refreshPending
            ? 0
            : active
              ? 2000
              : 10000,
      );
    }
  }
}
function visibility(event?: Event) {
  if (event?.type === "pageshow" && !(event as PageTransitionEvent).persisted)
    return;
  if (event?.type === "pagehide" || !stackVisible()) {
    stopEvents();
    clearTimeout(timer);
    clearTimeout(expiry);
    request?.abort();
    request = null;
    snapshot = { data: null, error: "", expiresAt: 0 };
    notify();
  } else if (!request && (event?.type !== "popstate" || !snapshot.data))
    void refresh();
}
function workspaceChanged() {
  stopEvents();
  clearTimeout(timer);
  clearTimeout(expiry);
  request?.abort();
  request = null;
  snapshot = { data: null, error: "", expiresAt: 0 };
  notify();
  void refresh();
}
function subscribe(listener: () => void) {
  subscribers.add(listener);
  if (subscribers.size === 1) {
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("popstate", visibility);
    window.addEventListener("pagehide", visibility);
    window.addEventListener("pageshow", visibility);
    window.addEventListener("online", visibility);
    window.addEventListener("khipu-workspace-change", workspaceChanged);
    void refresh();
  }
  return () => {
    subscribers.delete(listener);
    if (!subscribers.size) {
      stopEvents();
      clearTimeout(timer);
      clearTimeout(expiry);
      request?.abort();
      request = null;
      snapshot = { data: null, error: "", expiresAt: 0 };
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("popstate", visibility);
      window.removeEventListener("pagehide", visibility);
      window.removeEventListener("pageshow", visibility);
      window.removeEventListener("online", visibility);
      window.removeEventListener("khipu-workspace-change", workspaceChanged);
    }
  };
}
export const refreshKhipuFeed = () => void refresh();
const idle = { data: null, error: "", expiresAt: 0 };
const inactive = () => () => {};
export function useKhipuFeed() {
  const active = usePanelActive();
  return useSyncExternalStore(active ? subscribe : inactive, () =>
    active ? snapshot : idle,
  );
}

const subscribeVisibility = (listener: () => void) => {
  document.addEventListener("visibilitychange", listener);
  window.addEventListener("popstate", listener);
  return () => {
    document.removeEventListener("visibilitychange", listener);
    window.removeEventListener("popstate", listener);
  };
};
export function useStackVisible() {
  const panelActive = usePanelActive();
  const visible = useSyncExternalStore(subscribeVisibility, () =>
    visibleRoute(location.pathname, document.visibilityState, "stack"),
  );
  return panelActive && visible;
}
export function usePageVisible() {
  return useSyncExternalStore(
    subscribeVisibility,
    () => document.visibilityState !== "hidden",
  );
}
