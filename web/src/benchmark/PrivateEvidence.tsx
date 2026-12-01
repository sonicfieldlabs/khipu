import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

/** Unmount private forms and abort their requests when disclosure context changes. */
export function PrivateEvidence({ children }: { children: ReactNode }) {
  const [visible, setVisible] = useState(document.visibilityState !== "hidden");
  const switched = useRef(false);
  useEffect(() => {
    const visibility = () =>
      setVisible(!switched.current && document.visibilityState !== "hidden");
    const workspace = () => {
      switched.current = true;
      setVisible(false);
    };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("khipu-workspace-change", workspace);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("khipu-workspace-change", workspace);
    };
  }, []);
  return visible ? (
    children
  ) : (
    <p>Private evidence cleared. Reopen this view in the current workspace.</p>
  );
}

export function useEvalAction() {
  const action = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => () => action.current?.abort(), []);
  const run = useCallback(
    async (work: (signal: AbortSignal) => Promise<void>) => {
      if (document.visibilityState === "hidden") return;
      action.current?.abort();
      const c = new AbortController();
      action.current = c;
      setBusy(true);
      setError("");
      try {
        await work(c.signal);
      } catch (e) {
        if (!c.signal.aborted) setError((e as Error).message);
      } finally {
        if (!c.signal.aborted) setBusy(false);
      }
    },
    [],
  );
  const cancel = useCallback(() => {
    action.current?.abort();
    setBusy(false);
  }, []);
  return { run, busy, error, cancel };
}
