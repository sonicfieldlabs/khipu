import { useEffect, useId, useRef, useState } from "react";
import { request, requestBytes } from "./api";
import { useModalDialog } from "./dialog";
import { memoryCards } from "./memoryCards";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";

type Row = { akousma_id: string; summary: string };
type AuditumAudience = "editorial" | "public" | "local";
type AuditumProjection = "redacted" | "thin" | "absent" | "full";
type GermImportMode = "prompt" | "sound" | "both";
type GermHandoffResponse = {
  ok: boolean;
  kind: "encounter" | "session_weave";
  mode: GermImportMode;
  target_url: string;
  status_code: number;
  archive_sha256: string;
};

const LOOPBACK_GERM_URL_RE =
  /^http:\/\/(?:\[::1\]|127\.0\.0\.1|localhost):([0-9]{1,5})(\/[^\s?#\\]*)$/;

export function validateLocalGermUrl(
  raw: string,
): { ok: true; url: string } | { ok: false; error: string } {
  const candidate = raw.trim();
  if (!candidate || candidate.length > 300) {
    return {
      ok: false,
      error: "Enter a local GERM URL like http://127.0.0.1:5320/auditum/ingest",
    };
  }
  if (/[\s\u0000-\u001f\u007f@?#\\]/.test(candidate)) {
    return {
      ok: false,
      error:
        "Local GERM URL must not contain credentials, query strings, fragments, or backslashes",
    };
  }
  const match = LOOPBACK_GERM_URL_RE.exec(candidate);
  if (!match) {
    return {
      ok: false,
      error:
        "GERM handoff accepts loopback http:// URLs only (127.0.0.1, localhost, or [::1]) with an explicit port and path",
    };
  }
  const portText = match[1];
  const port = Number(portText);
  if (
    !Number.isInteger(port) ||
    port < 1 ||
    port > 65535 ||
    String(port) !== portText
  ) {
    return {
      ok: false,
      error: "Local GERM URL port must be between 1 and 65535",
    };
  }
  const path = match[2];
  if (
    !path ||
    path === "/" ||
    path.split("/").includes("..") ||
    /%2f|%5c/i.test(path)
  ) {
    return { ok: false, error: "Local GERM URL must include a valid path" };
  }
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return { ok: false, error: "Local GERM URL could not be parsed" };
  }
  if (
    parsed.protocol !== "http:" ||
    !["127.0.0.1", "localhost", "[::1]"].includes(parsed.hostname) ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash
  ) {
    return {
      ok: false,
      error:
        "GERM handoff accepts loopback http:// URLs only (127.0.0.1, localhost, or [::1])",
    };
  }
  return { ok: true, url: candidate };
}

function triggerDownload(bytes: Uint8Array, type: string, filename: string) {
  const url = URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

export function ExportAuditum({ connected }: { connected: boolean }) {
  const fieldId = useId();
  const [open, setOpen] = useState(false),
    [selected, setSelected] = useState<string[]>([]);
  const [page, setPage] = useState(0),
    [query, setQuery] = useState(""),
    [debouncedQuery, setDebouncedQuery] = useState("");
  const [audience, setAudience] = useState<AuditumAudience>("editorial");
  const [projection, setProjection] = useState<AuditumProjection>("redacted");
  const [germUrl, setGermUrl] = useState("");
  const [germMode, setGermMode] = useState<GermImportMode>("prompt");
  const [germToken, setGermToken] = useState("");
  const [localError, setLocalError] = useState("");
  const [notice, setNotice] = useState("");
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
  const error = localError || action.error || listing.error?.message;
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
    setGermToken("");
    dialog.current?.close();
    setOpen(false);
    trigger.current?.focus();
  }
  async function download() {
    setLocalError("");
    setNotice("");
    await action.run(async (signal) => {
      const bytes = await requestBytes("/api/owner/memory/export", {
        method: "POST",
        body: { record_ids: selected },
        signal,
        limit: 33 * 1024 * 1024,
        fallback: "Export failed",
      });
      signal.throwIfAborted();
      triggerDownload(bytes, "application/zip", "auditum-records.zip");
    });
  }
  async function downloadAuditum() {
    if (selected.length !== 1) return;
    const akousmaId = selected[0];
    setLocalError("");
    setNotice("");
    await action.run(async (signal) => {
      const bytes = await requestBytes("/api/owner/station/auditum/export", {
        method: "POST",
        body: {
          akousma_id: akousmaId,
          audience,
          projection,
          format: "binary",
        },
        signal,
        limit: 64 * 1024 * 1024,
        fallback: "Portable .auditum export failed",
      });
      signal.throwIfAborted();
      const safeName =
        akousmaId.replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 96) || "encounter";
      triggerDownload(
        bytes,
        "application/vnd.auditum+zip",
        `${safeName}.auditum`,
      );
      setNotice(`Downloaded ${safeName}.auditum (${audience}/${projection}).`);
    });
  }
  async function downloadSessionWeave() {
    if (!selected.length) return;
    setLocalError("");
    setNotice("");
    await action.run(async (signal) => {
      const bytes = await requestBytes(
        "/api/owner/station/auditum/session-weave",
        {
          method: "POST",
          body: {
            akousma_ids: selected,
            audience,
            projection,
            missing_member_policy: "fail_closed",
            format: "collection",
          },
          signal,
          limit: 16 * 1024 * 1024,
          fallback: "Session weave export failed",
        },
      );
      signal.throwIfAborted();
      triggerDownload(
        bytes,
        "application/json",
        "session-weave.auditum-collection.json",
      );
      setNotice(
        `Downloaded session weave (${selected.length} member${selected.length === 1 ? "" : "s"}, ${audience}/${projection}).`,
      );
    });
  }
  async function sendToGerm() {
    if (!selected.length) return;
    setNotice("");
    const check = validateLocalGermUrl(germUrl);
    if (!check.ok) {
      setLocalError(check.error);
      return;
    }
    setLocalError("");
    const isEncounter = selected.length === 1;
    const effectiveMode: GermImportMode = isEncounter ? germMode : "prompt";
    const trimmedToken = germToken.trim();
    await action.run(async (signal) => {
      const receipt = await request<GermHandoffResponse>(
        "/api/owner/station/auditum/germ-handoff",
        {
          method: "POST",
          body: {
            germ_url: check.url,
            kind: isEncounter ? "encounter" : "session_weave",
            mode: effectiveMode,
            ...(trimmedToken ? { germ_token: trimmedToken } : {}),
            ...(isEncounter
              ? { akousma_id: selected[0] }
              : { akousma_ids: selected }),
            audience,
            projection,
          },
          signal,
          timeout: 15000,
          fallback:
            "Local GERM service is not reachable; start GERM locally or download the .auditum file instead.",
        },
      );
      signal.throwIfAborted();
      const label =
        receipt.kind === "encounter" ? ".auditum encounter" : "session weave";
      setNotice(
        `Sent ${label} to GERM (${receipt.target_url}, mode ${receipt.mode}, HTTP ${receipt.status_code}).`,
      );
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
          setGermToken("");
          setGermMode("prompt");
          setLocalError("");
          setNotice("");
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
            Private ZIP of up to 128 records, or owner-approved portable
            .auditum (v1.0-draft3) and session weave exports. Originals stay
            unchanged; selection is kept while browsing pages. Exporting does
            not publish.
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
          <div className="control-actions">
            <label htmlFor={`${fieldId}-audience`}>
              Audience
              <select
                id={`${fieldId}-audience`}
                value={audience}
                disabled={busy}
                onChange={(e) => setAudience(e.target.value as AuditumAudience)}
              >
                <option value="editorial">editorial</option>
                <option value="public">public</option>
                <option value="local">local</option>
              </select>
            </label>
            <label htmlFor={`${fieldId}-projection`}>
              Projection
              <select
                id={`${fieldId}-projection`}
                value={projection}
                disabled={busy}
                onChange={(e) =>
                  setProjection(e.target.value as AuditumProjection)
                }
              >
                <option value="redacted">redacted</option>
                <option value="thin">thin</option>
                <option value="absent">absent</option>
                <option value="full">full</option>
              </select>
            </label>
          </div>
          {error && <p role="alert">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          <div className="control-actions">
            <button
              disabled={busy || loading || !listing.value || !selected.length}
              onClick={() => void download()}
            >
              {busy ? "Preparing archive…" : "Download selected records"}
            </button>
            <button
              disabled={
                busy || loading || !listing.value || selected.length !== 1
              }
              title={
                selected.length === 1
                  ? undefined
                  : "Select one record to download a single .auditum archive"
              }
              onClick={() => void downloadAuditum()}
            >
              Download .auditum
            </button>
            <button
              disabled={busy || loading || !listing.value || !selected.length}
              onClick={() => void downloadSessionWeave()}
            >
              Download session weave
            </button>
          </div>
          <label htmlFor={`${fieldId}-germ-url`}>
            Local GERM URL (http://127.0.0.1:port/akousma/auditum/import)
            <input
              id={`${fieldId}-germ-url`}
              type="url"
              value={germUrl}
              disabled={busy}
              spellCheck={false}
              placeholder="http://127.0.0.1:5320/akousma/auditum/import"
              onChange={(e) => {
                setGermUrl(e.target.value);
                if (localError) setLocalError("");
              }}
            />
          </label>
          <div className="control-actions">
            <label htmlFor={`${fieldId}-germ-mode`}>
              GERM import mode
              <select
                id={`${fieldId}-germ-mode`}
                value={selected.length === 1 ? germMode : "prompt"}
                disabled={busy || selected.length !== 1}
                onChange={(e) => setGermMode(e.target.value as GermImportMode)}
              >
                <option value="prompt">prompt</option>
                <option value="sound">sound</option>
                <option value="both">both</option>
              </select>
            </label>
            <label htmlFor={`${fieldId}-germ-token`}>
              GERM bearer token (optional, memory only)
              <input
                id={`${fieldId}-germ-token`}
                type="password"
                value={germToken}
                disabled={busy}
                autoComplete="off"
                spellCheck={false}
                placeholder="Never stored"
                onChange={(e) => setGermToken(e.target.value)}
              />
            </label>
          </div>
          <button
            disabled={
              busy ||
              loading ||
              !listing.value ||
              !selected.length ||
              !germUrl.trim()
            }
            onClick={() => void sendToGerm()}
          >
            Send to GERM
          </button>
        </dialog>
      )}
    </>
  );
}
