import { useEffect, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import { PrivateEvidence } from "./PrivateEvidence";

type Page = {
  records: unknown[];
  total: number;
  has_more: boolean;
  note: string;
};
export default function Historical({ identifier }: { identifier: string }) {
  const [open, setOpen] = useState(false);
  return (
    <section>
      <button aria-expanded={open} onClick={() => setOpen(!open)}>
        {open
          ? "Close historical records"
          : "Inspect historical responses and scores"}
      </button>
      {open && (
        <PrivateEvidence>
          <Records identifier={identifier} />
        </PrivateEvidence>
      )}
    </section>
  );
}
function Records({ identifier }: { identifier: string }) {
  const [kind, setKind] = useState("responses");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current: AbortController | null = null;
    let lease: ReturnType<typeof setTimeout> | undefined;
    setPage(null);
    const load = async () => {
      current?.abort();
      const c = new AbortController();
      current = c;
      try {
        const value = await benchmarkApi<Page>(
          `/historical/${identifier}/${kind}?offset=${offset}&limit=20`,
          { signal: c.signal, timeout: 10000 },
        );
        if (!c.signal.aborted) {
          setPage(value);
          setError("");
          clearTimeout(lease);
          lease = setTimeout(() => setPage(null), 30000);
        }
      } catch (e) {
        if (!c.signal.aborted) {
          setPage(null);
          setError((e as Error).message);
        }
      }
    };
    void load();
    const timer = setInterval(() => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        void load();
    }, 15000);
    const onVis = () => {
      if (document.visibilityState !== "hidden") void load();
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVis);
    return () => {
      current?.abort();
      clearInterval(timer);
      clearTimeout(lease);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVis);
    };
  }, [identifier, kind, offset]);
  return (
    <section aria-label="Historical records">
      <p>
        Original imported records and judgments. Historical schemas and score
        meanings remain separate from current Eval reviews.
      </p>
      <label>
        Historical record type
        <select
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setOffset(0);
            setPage(null);
          }}
        >
          {["responses", "scores", "trials"].map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
      </label>
      {error && <p role="alert">{error}</p>}
      {page && (
        <>
          <p>
            {page.note} · {page.total} records
          </p>
          <pre>{JSON.stringify(page.records, null, 2)}</pre>
          <div className="benchmark-actions">
            <button
              disabled={offset === 0}
              onClick={() => {
                setPage(null);
                setOffset(Math.max(0, offset - 20));
              }}
            >
              Previous records
            </button>
            <button
              disabled={!page.has_more}
              onClick={() => {
                setPage(null);
                setOffset(offset + 20);
              }}
            >
              Next records
            </button>
          </div>
        </>
      )}
    </section>
  );
}
