import { useEffect, useState } from "react";
import { runtime } from "./runtime";

/** Unknown/failed ingress stays unavailable, just like the server policy. */
export function useLocalControls(connected = true): boolean {
  const [local, setLocal] = useState(false);
  useEffect(() => {
    if (!connected) return;
    let current = true;
    void runtime().then(
      (value) => {
        if (current) setLocal(value.ingress === "loopback");
      },
      () => {
        if (current) setLocal(false);
      },
    );
    return () => {
      current = false;
    };
  }, [connected]);
  return connected && local;
}
