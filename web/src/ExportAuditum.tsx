import { useEffect, useRef, useState } from "react";
import { request, requestBytes } from "./api";
import { useModalDialog } from "./dialog";
import { memoryCards } from "./memoryCards";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";
type Row = { akousma_id: string; summary: string };
export function ExportAuditum({ connected }: { connected: boolean }) {
  const [open, setOpen] = useState(false),
    [selected, setSelected] = useState<string[]>([]);
  const [page, setPage] = useState(0),
    [query, setQuery] = useState(""),
    [debouncedQuery, setDebouncedQuery] = useState("");
  useEffect(() => {
    if (!query) {
      setDebouncedQuery("");
      return;
    }
    const timer = setTimeout(() => setDebouncedQuery(query), 250);
    return () => clearTimeout(timer);
  }, [query]);
  const action = usePrivateAction();
  const listing = usePrivateRead<{ records: Row[]; has_more: boolean }>({
    key: `export:${page}:${debouncedQuery}`,
    enabled: open,
    load: async (signal) => {
      const value = await request(
        "/api/owner/memory?" +
          new URLSearchParams({
            limit: "25",
            offset: String(page * 25),
            text: debouncedQuery,
          }),
        { signal, limit: 2 * 1024 * 1024, fallback: "Memory is unavailable" },
      );
      return { records: memoryCards(value.records), has_more: value.has_more };
    },
  });
  const rows = listing.value?.records ?? [];
  const hasMore = listing.value?.has_more ?? false;
  const { busy } = action;
  const loading = listing.loading;
  const error = action.error || listing.error?.message;
  const dialog = useRef<HTMLDialogElement>(null),
    trigger = useRef<HTMLButtonElement>(null),
    initialized = useRef(false);
  useModalDialog(dialog, open);
  useEffect(() => {
    if (!listing.value || initialized.current) return;
    initialized.current = true;
    setSelected(listing.value.records.map((r) => r.akousma_id));
  }, [listing.value]);
  function close() {
    action.cancel();
    dialog.current?.close();
    setOpen(false);
    trigger.current?.focus();
  }
  async function download() {
    await action.run(async (signal) => {
      const bytes = await requestBytes("/api/owner/memory/export", {
        method: "POST",
        body: { record_ids: selected },
        signal,
        limit: 33 * 1024 * 1024,
        fallback: "Export failed",
      });
      signal.throwIfAborted();
      const url = URL.createObjectURL(
        new Blob([new Uint8Array(bytes)], { type: "application/zip" }),
      );
      const a = document.createElement("a");
      a.href = url;
      a.download = "auditum-records.zip";
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    });
  }
  const pageSelected =
    rows.length > 0 && rows.every((r) => selected.includes(r.akousma_id));
  return (
    <>
      <button
        ref={trigger}
        disabled={!connected}
        title={connected ? undefined : "Connect Akousmata to export records"}
        onClick={() => {
          initialized.current = false;
          setPage(0);
          setQuery("");
          setSelected([]);
          setOpen(true);
        }}
      >
        Export Auditum records
      </button>
      {open && (
        <dialog
          ref={dialog}
          className="auditum-modal export-auditum"
          aria-labelledby="export-auditum-title"
          onCancel={(e) => {
            e.preventDefault();
            e.stopPropagation();
            close();
          }}
        >
          <div className="section-heading">
            <h2 id="export-auditum-title">Export Auditum records</h2>
            <button onClick={close} aria-label="Close export">
              Close
            </button>
          </div>
          <small>
            Private ZIP of up to 128 records. Originals stay unchanged;
            selection is kept while browsing pages. Exporting does not publish.
          </small>
          <label>
            Find records to export
            <input
              type="search"
              value={query}
              disabled={busy}
              onChange={(e) => {
                setQuery(e.target.value);
                setPage(0);
              }}
            />
          </label>
          <p>
            {selected.length} / 128 selected · page {page + 1}
          </p>
          <div className="control-actions">
            <button
              disabled={busy || loading || !rows.length}
              onClick={() =>
                setSelected((ids) =>
                  pageSelected
                    ? ids.filter((id) => !rows.some((r) => r.akousma_id === id))
                    : Array.from(
                        new Set([...ids, ...rows.map((r) => r.akousma_id)]),
                      ).slice(0, 128),
                )
              }
            >
              {pageSelected ? "Deselect page" : "Select page"}
            </button>
            <button
              disabled={busy || !selected.length}
              onClick={() => setSelected([])}
            >
              Clear selection
            </button>
          </div>
          {loading ? (
            <p role="status">Reading memory…</p>
          ) : (
            <div className="export-record-list">
              {rows.map((row) => (
                <label key={row.akousma_id}>
                  <input
                    type="checkbox"
                    checked={selected.includes(row.akousma_id)}
                    disabled={
                      busy ||
                      (!selected.includes(row.akousma_id) &&
                        selected.length >= 128)
                    }
                    onChange={(e) =>
                      setSelected((ids) =>
                        e.target.checked
                          ? [...ids, row.akousma_id]
                          : ids.filter((id) => id !== row.akousma_id),
                      )
                    }
                  />
                  <span>
                    {(row.summary || row.akousma_id).slice(0, 180)}
                    <small>{row.akousma_id}</small>
                  </span>
                </label>
              ))}
              {!rows.length && <p>No matching records.</p>}
            </div>
          )}
          <div className="control-actions">
            <button
              disabled={busy || loading || !page}
              onClick={() => setPage((p) => p - 1)}
            >
              Previous records
            </button>
            <button
              disabled={busy || loading || !hasMore}
              onClick={() => setPage((p) => p + 1)}
            >
              Next records
            </button>
          </div>
          {error && <p role="alert">{error}</p>}
          <button
            disabled={busy || loading || !listing.value || !selected.length}
            onClick={() => void download()}
          >
            {busy ? "Preparing archive…" : "Download selected records"}
          </button>
        </dialog>
      )}
    </>
  );
}
