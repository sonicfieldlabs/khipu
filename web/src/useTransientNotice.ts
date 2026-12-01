import { useCallback, useEffect, useState } from "react";

/** Repeat notices restart their display window, even when their text is identical. */
export function useTransientNotice() {
  const [notice, setNotice] = useState<{ text: string } | null>(null);
  const show = useCallback((text: string) => setNotice({ text }), []);
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(null), 6000);
    return () => clearTimeout(timer);
  }, [notice]);
  return [notice?.text || "", show] as const;
}
