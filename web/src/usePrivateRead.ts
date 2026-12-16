import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import {
  PrivateRead,
  PRIVATE_LEASE_MS,
  type PrivateReadState,
} from "./privateRead";
import { usePanelActive } from "./PanelActivity";
import { workspaceContext } from "./workspaceContext";
import { isStackPath } from "./stackSections";

const subscribeWorkspace = (change: () => void) => {
  window.addEventListener("khipu-workspace-change", change);
  return () => window.removeEventListener("khipu-workspace-change", change);
};
const workspaceIdentity = () => {
  const workspace = workspaceContext();
  return workspace ? `${workspace.id}:${workspace.generation}` : "legacy";
};

// Tab-local only. Keys identify the complete request (filters, revisions and workspace).
// No grants or payloads are retained after the last active subscriber leaves.
type SubscriberOptions = {
  load: (signal: AbortSignal, previous: unknown) => Promise<unknown>;
  interval: number | ((value: unknown) => number);
  poll: boolean;
};
type SharedRead = {
  reader: PrivateRead<unknown>;
  listeners: Map<
    (state: PrivateReadState<unknown>) => void,
    { current: SubscriberOptions }
  >;
};
const sharedReads = new Map<string, SharedRead>();

export function usePrivateRead<T>({
  key,
  load,
  enabled = true,
  poll = true,
  interval = 10000,
  delay = 0,
  revision,
}: {
  key: string;
  load: (signal: AbortSignal, previous: T | null) => Promise<T>;
  enabled?: boolean;
  poll?: boolean;
  interval?: number | ((value: T | null) => number);
  delay?: number;
  revision?: string | number;
}) {
  const panelActive = usePanelActive();
  enabled = enabled && panelActive;
  const workspace = useSyncExternalStore(
    subscribeWorkspace,
    workspaceIdentity,
    workspaceIdentity,
  );
  const scope = `${workspace}:${key}`;
  const options = useRef({ load, interval, poll });
  options.current = { load, interval, poll };
  const reader = useRef<PrivateRead<T> | null>(null);
  const updatePolling = useRef<(() => void) | null>(null);
  const [state, setState] = useState<PrivateReadState<T> & { scope: string }>({
    scope,
    value: null,
    error: null,
    loading: false,
    expiresAt: 0,
  });
  useEffect(() => {
    const path = window.location.pathname;
    const active = () =>
      enabled &&
      document.visibilityState !== "hidden" &&
      (isStackPath(path)
        ? isStackPath(window.location.pathname)
        : window.location.pathname === path);
    const sharedKey = `${isStackPath(path) ? "stack" : path}:${scope}`;
    let entry: SharedRead | undefined;
    let switched = false;
    const change = (value: PrivateReadState<unknown>) =>
      setState({ ...(value as PrivateReadState<T>), scope });
    const detach = () => {
      if (!entry) return;
      entry.listeners.delete(change);
      if (!entry.listeners.size) {
        entry.reader.stop(false);
        sharedReads.delete(sharedKey);
      } else
        entry.reader.setPolling(
          [...entry.listeners.values()].some((opt) => opt.current.poll),
        );
      entry = undefined;
      reader.current = null;
      updatePolling.current = null;
      change({ value: null, error: null, loading: false, expiresAt: 0 });
    };
    const visibility = (event?: Event) => {
      if (!active() || switched) {
        detach();
        return;
      }
      if (entry) {
        if (event?.type === "visibilitychange" && options.current.poll)
          void entry.reader.refresh().catch(() => {});
        return;
      }
      entry = sharedReads.get(sharedKey);
      const created = !entry;
      if (!entry) {
        const listeners = new Map<
          (state: PrivateReadState<unknown>) => void,
          { current: SubscriberOptions }
        >();
        const activeOptions = () => {
          const first = listeners.values().next().value;
          return first ? first.current : options.current;
        };
        const current = new PrivateRead<unknown>({
          load: (signal, previous) =>
            activeOptions().load(signal, previous as T | null),
          interval: (value) => {
            const i = activeOptions().interval;
            return typeof i === "function"
              ? (i as (v: unknown) => number)(value)
              : i;
          },
          change: (value) => {
            for (const listener of listeners.keys()) listener(value);
          },
        });
        entry = { reader: current, listeners };
        current.suspend();
        sharedReads.set(sharedKey, entry);
      }
      const optRef = options as { current: SubscriberOptions };
      updatePolling.current = () => {
        if (!entry) return;
        entry.listeners.set(change, optRef);
        entry.reader.setPolling(
          [...entry.listeners.values()].some((opt) => opt.current.poll),
        );
      };
      entry.listeners.set(change, optRef);
      reader.current = entry.reader as PrivateRead<T>;
      change(entry.reader.state);
      entry.reader.setPolling(
        [...entry.listeners.values()].some((opt) => opt.current.poll),
      );
      if (created) entry.reader.resume();
    };
    const resume = () => {
      if (!entry) visibility();
      else if (active() && options.current.poll)
        void entry.reader.refresh().catch(() => {});
    };
    const workspaceChanged = () => {
      switched = true;
      detach();
      setState({
        scope,
        value: null,
        error: new Error("The workspace changed; reopen the current view."),
        loading: false,
        expiresAt: 0,
      });
    };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("popstate", visibility);
    window.addEventListener("online", resume);
    window.addEventListener("pagehide", detach);
    window.addEventListener("pageshow", visibility);
    window.addEventListener("khipu-workspace-change", workspaceChanged);
    const timer = delay ? setTimeout(() => visibility(), delay) : undefined;
    if (!delay) visibility();
    return () => {
      clearTimeout(timer);
      detach();
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("popstate", visibility);
      window.removeEventListener("online", resume);
      window.removeEventListener("pagehide", detach);
      window.removeEventListener("pageshow", visibility);
      window.removeEventListener("khipu-workspace-change", workspaceChanged);
    };
  }, [scope, enabled, delay]);
  useEffect(() => updatePolling.current?.(), [poll]);
  const refresh = useCallback(
    () =>
      reader.current?.refresh() ??
      Promise.reject(
        new DOMException("Private view unavailable", "AbortError"),
      ),
    [],
  );
  const revalidate = useCallback(
    () => reader.current?.revalidate().catch(() => undefined),
    [],
  );
  const observed = useRef({ scope, revision });
  useEffect(() => {
    const previous = observed.current;
    observed.current = { scope, revision };
    if (
      previous.scope === scope &&
      previous.revision !== revision &&
      revision !== undefined
    )
      void revalidate();
  }, [scope, revision, revalidate]);
  const value =
    state.scope === scope && enabled && state.expiresAt > Date.now()
      ? state.value
      : null;
  return {
    value,
    error: state.scope === scope && enabled ? state.error : null,
    loading: state.scope === scope && enabled && state.loading,
    refresh,
    revalidate,
  };
}

/** Short actions cannot update private UI after hiding, leaving the page or changing workspace. */
export function usePrivateAction() {
  const panelActive = usePanelActive();
  const controller = useRef<AbortController | null>(null);
  const alive = useRef(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const cancel = useCallback(() => {
    controller.current?.abort();
    setBusy(false);
    setError("");
  }, []);
  useEffect(() => {
    alive.current = true;
    if (!panelActive) cancel();
    const path = window.location.pathname;
    const visibility = () => {
      if (
        document.visibilityState === "hidden" ||
        !(isStackPath(path)
          ? isStackPath(window.location.pathname)
          : window.location.pathname === path)
      )
        cancel();
    };
    window.addEventListener("khipu-workspace-change", cancel);
    window.addEventListener("popstate", visibility);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      alive.current = false;
      controller.current?.abort();
      window.removeEventListener("khipu-workspace-change", cancel);
      window.removeEventListener("popstate", visibility);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [cancel, panelActive]);
  const run = useCallback(
    async (work: (signal: AbortSignal) => Promise<void>) => {
      if (
        !alive.current ||
        !panelActive ||
        document.visibilityState === "hidden"
      )
        return;
      controller.current?.abort();
      const current = new AbortController();
      controller.current = current;
      setBusy(true);
      setError("");
      try {
        await work(current.signal);
      } catch (error) {
        if (!current.signal.aborted && alive.current)
          setError(
            error instanceof Error ? error.message : "Request unavailable",
          );
      } finally {
        if (!current.signal.aborted && alive.current) setBusy(false);
      }
    },
    [panelActive],
  );
  return { run, busy, error, cancel };
}

/** Explicit searches may invoke an encoder. Expire their copies without resubmitting work. */
export function usePrivateResult<T>() {
  const panelActive = usePanelActive();
  const workspace = useSyncExternalStore(
    subscribeWorkspace,
    workspaceIdentity,
    workspaceIdentity,
  );
  const [result, setResult] = useState<{
    value: T;
    workspace: string;
    expiresAt: number;
  } | null>(null);
  const clear = useCallback(() => setResult(null), []);
  useEffect(() => {
    if (!panelActive) clear();
    const path = window.location.pathname;
    const visibility = () => {
      if (
        document.visibilityState === "hidden" ||
        !(isStackPath(path)
          ? isStackPath(window.location.pathname)
          : window.location.pathname === path)
      )
        clear();
    };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("popstate", visibility);
    window.addEventListener("khipu-workspace-change", clear);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("popstate", visibility);
      window.removeEventListener("khipu-workspace-change", clear);
    };
  }, [clear, panelActive]);
  useEffect(() => {
    if (!result) return;
    const timer = setTimeout(clear, Math.max(0, result.expiresAt - Date.now()));
    return () => clearTimeout(timer);
  }, [result, clear]);
  const retain = useCallback(
    (value: T) =>
      setResult({
        value,
        workspace: workspaceIdentity(),
        expiresAt: Date.now() + PRIVATE_LEASE_MS,
      }),
    [],
  );
  return {
    value:
      result?.workspace === workspace && result.expiresAt > Date.now()
        ? result.value
        : null,
    retain,
    clear,
  };
}
