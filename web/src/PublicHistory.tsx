import { useEffect, useState } from "react";
import { ApiError, request } from "./api";
import { CachedPage } from "./CachedPage";
import { publicSnapshot, type PublicSnapshot } from "./publicHistoryData";

export function PublicHistory() {
  const [page, setPage] = useState<PublicSnapshot | null>(null);
  const [cursor, setCursor] = useState("");
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [demo, setDemo] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let pending = false;
    async function read() {
      if (pending || document.visibilityState === "hidden") return;
      pending = true;
      setBusy(true);
      setPage(null);
      setError("");
      try {
        const value = await request("/api/public/snapshot?limit=25" + cursor, {
          signal: controller.signal,
          limit: 512 * 1024,
          timeout: 10000,
        });
        if (!controller.signal.aborted && !document.hidden)
          setPage(publicSnapshot(value));
      } catch (failure) {
        if (!controller.signal.aborted) {
          setPage(null);
          if (failure instanceof ApiError && failure.status === 409 && cursor)
            setCursor("");
          else
            setError(
              failure instanceof Error
                ? failure.message
                : "Public History unavailable",
            );
        }
      } finally {
        pending = false;
        if (!controller.signal.aborted) {
          setBusy(false);
          clearTimeout(timer);
          timer = setTimeout(() => void read(), 15000);
        }
      }
    }
    const visibility = () => {
      clearTimeout(timer);
      if (document.visibilityState === "hidden") setPage(null);
      else void read();
    };
    void read();
    document.addEventListener("visibilitychange", visibility);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [cursor, revision]);
  return (
    <main id="main" className="history-page">
      <h1>Public History</h1>
      <p>
        Only the store’s approved public projections appear here. Private
        executions and records remain unavailable. Approval is rechecked every
        15 seconds while this page is visible.
      </p>
      <section aria-label="Approved public records">
        <h2>Approved records</h2>
        <button
          disabled={busy}
          onClick={() => setRevision((value) => value + 1)}
        >
          Refresh approved records
        </button>
        {busy && <p role="status">Checking public History…</p>}
        {error && (
          <p role="alert">
            {error}. The synthetic demonstration remains available below.
          </p>
        )}
        {page && !page.records.length && (
          <p>No records are currently approved for public reading.</p>
        )}
        {page?.records.map((record) => (
          <article key={record.akousma_id}>
            <h3>{record.subject ?? "Approved listening record"}</h3>
            {record.summary && <p>{record.summary}</p>}
            <small>
              {record.akousma_id} ·{" "}
              <time dateTime={record.created_at}>
                {new Date(record.created_at).toLocaleString()}
              </time>
            </small>
          </article>
        ))}
        {cursor && (
          <button disabled={busy} onClick={() => setCursor("")}>
            First page
          </button>
        )}
        {page?.has_more && (
          <button
            disabled={busy}
            onClick={() =>
              setCursor(
                "&" +
                  new URLSearchParams({
                    epoch: page.epoch,
                    after: String(page.offset),
                    at: String(page.high_water_offset),
                  }),
              )
            }
          >
            Next page
          </button>
        )}
      </section>
      <section aria-label="Synthetic example">
        <h2>Synthetic demonstration</h2>
        <p>
          A cached synthetic pulse, not a live observation or a private
          listening record.
        </p>
        <button aria-expanded={demo} onClick={() => setDemo(!demo)}>
          {demo ? "Hide synthetic example" : "Open synthetic example"}
        </button>
        {demo && <CachedPage />}
      </section>
    </main>
  );
}
