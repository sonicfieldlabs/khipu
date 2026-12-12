import { backoffDelay } from "./readLifecycle";
import { useCallback, useEffect, useRef, useState } from "react";
import { request } from "./api";
import { refreshRuntime, RuntimeError, type Runtime } from "./runtime";

export function useRuntimeConnection() {
  const [state, setState] = useState<{
    value: Runtime | null;
    lastValue: Runtime | null;
    error: RuntimeError | null;
    checking: boolean;
    lastSuccess: number | null;
  }>({
    value: null,
    lastValue: null,
    error: null,
    checking: true,
    lastSuccess: null,
  });
  const retry = useRef<() => void>(() => {});
  const verify = useRef<() => void>(() => {});
  useEffect(() => {
    let alive = true,
      pending = false,
      failures = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = (full = false) => {
      if (!alive || pending || document.visibilityState === "hidden") return;
      clearTimeout(timer);
      pending = true;
      setState((previous) => ({ ...previous, checking: true }));
      const read = full
        ? request("/build-status.json", { limit: 4096, timeout: 25000 }).then(
            () => refreshRuntime(),
          )
        : refreshRuntime();
      void read
        .then((value) => {
          if (!alive) return;
          failures = 0;
          setState({
            value,
            lastValue: value,
            error: null,
            checking: false,
            lastSuccess: Date.now(),
          });
        })
        .catch((error) => {
          if (!alive) return;
          failures++;
          setState((previous) => ({
            ...previous,
            value: null,
            lastValue: error?.kind === "connection" ? previous.lastValue : null,
            checking: false,
            error,
          }));
        })
        .finally(() => {
          pending = false;
          if (alive)
            timer = setTimeout(
              () => check(),
              failures
                ? backoffDelay(1000, Math.min(failures - 1, 5), 30000)
                : 10000,
            );
        });
    };
    retry.current = () => check();
    verify.current = () => check(true);
    const foreground = () => check();
    check();
    window.addEventListener("online", foreground);
    window.addEventListener("focus", foreground);
    document.addEventListener("visibilitychange", foreground);
    return () => {
      alive = false;
      clearTimeout(timer);
      window.removeEventListener("online", foreground);
      window.removeEventListener("focus", foreground);
      document.removeEventListener("visibilitychange", foreground);
    };
  }, []);
  return {
    ...state,
    retry: useCallback(() => retry.current(), []),
    verifyBuild: useCallback(() => verify.current(), []),
  };
}
