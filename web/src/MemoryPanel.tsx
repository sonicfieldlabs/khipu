import { DirectInquiry } from "./DirectInquiry";
import { useHarnesses } from "./HarnessControls";
import { ListeningAccounts, modelNames } from "./ListeningAccounts";
import { AcousticSearch } from "./AcousticSearch";
import { EvidenceInspector } from "./EvidenceInspector";
import { SpecialistEvidence } from "./SpecialistEvidence";
import { usePrivateRead } from "./usePrivateRead";
import { useEffect, useRef, useState } from "react";
import { scoped } from "./api";
import { memoryCards, type Card } from "./memoryCards";
export type { Card } from "./memoryCards";
const read = scoped("/api/owner/memory", "Local memory could not be read");
type StackView = {
  record_id: string;
  state?: string;
  layers: {
    layer: string;
    ref?: string;
    attributed_to?: string;
    route?: string;
    context_policy?: string;
    text?: string;
  }[];
  quantitative: { module?: string; measured?: string[] }[];
  lineage: {
    parents?: string[];
    parent_status?: { id: string; state: string }[];
    references?: { id: string; relation: string; state: string }[];
    operation?: string;
    note?: string;
  };
};

function AuditumStack({ id }: { id: string }) {
  const retained = usePrivateRead<StackView>({
    key: `memory-stack:${id}`,
    load: (signal) => read("/" + encodeURIComponent(id) + "/stack", { signal }),
  });
  const stack = retained.value;
  const error = retained.error?.message;
  if (error) return <p role="status">Stack unavailable: {error}</p>;
  if (!stack) return <p role="status">Reading attributed listening layers…</p>;
  if (stack.state && stack.state !== "available")
    return <p role="status">This Auditum is {stack.state}.</p>;
  return (
    <section aria-label="Auditum listening stack">
      <h4>Listening stack</h4>
      <ol>
        {stack.layers.map((layer, index) => (
          <li key={layer.ref ?? index}>
            <strong>{layer.layer}</strong>
            {layer.attributed_to ? ` · ${layer.attributed_to}` : ""}
            {layer.route ? ` · ${layer.route}` : ""}
            {layer.context_policy ? ` · ${layer.context_policy}` : ""}
            {layer.text && <p>{layer.text}</p>}
          </li>
        ))}
      </ol>
      {stack.quantitative.length > 0 && (
        <details>
          <summary>Measured analysis ({stack.quantitative.length})</summary>
          <ul>
            {stack.quantitative.map((item, index) => (
              <li key={item.module ?? index}>
                {item.module}: {item.measured?.join("; ")}
              </li>
            ))}
          </ul>
        </details>
      )}
      {!!stack.lineage.references?.length && (
        <div>
          <p>Related records. {stack.lineage.note}</p>
          <ul>
            {stack.lineage.references.map((reference) => (
              <li key={reference.id}>
                {reference.id} · {reference.relation} ·{" "}
                {reference.state.replaceAll("_", " ")}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
function AuditumDetail({ id }: { id: string }) {
  const [raw, setRaw] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const retained = usePrivateRead<any>({
    key: `memory-detail:${id}:${attempt}`,
    load: async (signal) =>
      await read("/" + encodeURIComponent(id), {
        signal,
        limit: 16 * 1024 * 1024,
        timeout: 75000,
      }),
  });
  const record = retained.value?.record;
  const error = retained.error?.message;
  if (error)
    return (
      <div role="alert">
        <p>{error}</p>
        <button onClick={() => setAttempt((n) => n + 1)}>Retry record</button>
      </div>
    );
  if (!record) return <p role="status">Reading the stored Auditum…</p>;
  const report = record.listening?.["oida.listen"]?.payload;
  const attributed = modelNames(retained.value?.accounts);
  const models: string[] = attributed.length
    ? attributed
    : (report?.apparatus?.model_ids ?? []);
  const listenings: any[] = record.auditum?.listenings ?? [];
  const absences: any[] = record.auditum?.honest_absences ?? [];
  return (
    <div className="auditum-detail">
      <dl>
        <div>
          <dt>Source</dt>
          <dd>
            {record.provenance?.device ??
              record.provenance?.origin ??
              "Structured observation"}
          </dd>
        </div>
        <div>
          <dt>Model</dt>
          <dd>
            {models.length
              ? models.map((m) => m.split("/").pop()).join(", ")
              : "No audio model attributed"}
          </dd>
        </div>
        <div>
          <dt>Auditum</dt>
          <dd>{record.auditum?.contract ?? "—"}</dd>
        </div>
        <div>
          <dt>Record ID</dt>
          <dd>
            <code>{record.akousma_id}</code>
          </dd>
        </div>
      </dl>
      {!record.summary ? null : (
        <p className="memory-summary">{record.summary}</p>
      )}
      <SpecialistEvidence
        disagreements={report?.disagreements ?? record.auditum?.disagreements}
        lanes={report?.specialist_evidence || []}
        audioKey={
          retained.value?.replay?.state === "retained"
            ? retained.value.replay.key
            : undefined
        }
      />
      <ListeningAccounts accounts={retained.value?.accounts} />
      <AuditumStack id={id} />
      <h4>Attributable listenings</h4>
      <ul>
        {listenings.map((listening, index) => (
          <li key={listening.listening_id ?? index}>
            <strong>{listening.listener_id}</strong> · {listening.listener_type}
            <p>
              {(listening.route ?? []).join(" · ") ||
                listening.report_namespace}
            </p>
          </li>
        ))}
      </ul>
      {absences.length > 0 && (
        <details>
          <summary>Evidence limits and absences ({absences.length})</summary>
          <ul>
            {absences.map((absence, index) => (
              <li key={index}>
                {absence.note ?? absence.reason ?? absence.kind}
              </li>
            ))}
          </ul>
        </details>
      )}
      <details open={raw} onToggle={(e) => setRaw(e.currentTarget.open)}>
        <summary>Inspect complete stored record and provenance</summary>
        {raw && <pre>{JSON.stringify(record, null, 2)}</pre>}
        <p>
          <a
            href={"/api/owner/memory/" + encodeURIComponent(id)}
            target="_blank"
            rel="noreferrer"
          >
            Raw record JSON ↗
          </a>
        </p>
      </details>
    </div>
  );
}

/** Native modal for one Auditum. Only identity is taken from the copied card; current content is read from the owner. */
export function AuditumModal({
  record,
  onClose,
}: {
  record: Partial<Card> & { akousma_id: string };
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current!;
    const overflow = document.body.style.overflow;
    const previousFocus = document.activeElement as HTMLElement | null;
    node.showModal();
    document.body.style.overflow = "hidden";
    return () => {
      node.close();
      document.body.style.overflow = overflow;
      previousFocus?.focus({ preventScroll: true });
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      className="memory-dialog"
      aria-labelledby="auditum-modal-title"
      onCancel={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") event.stopPropagation();
      }}
      onClick={(e) => {
        if (e.target !== e.currentTarget) return;
        const r = e.currentTarget.getBoundingClientRect();
        if (
          e.clientX < r.left ||
          e.clientX > r.right ||
          e.clientY < r.top ||
          e.clientY > r.bottom
        )
          onClose();
      }}
    >
      <div className="dialog-header">
        <h2 id="auditum-modal-title">Auditum record</h2>
        <button onClick={onClose} aria-label="Close Auditum">
          Close ×
        </button>
      </div>
      <AuditumDetail id={record.akousma_id} />
      <EvidenceInspector recordId={record.akousma_id} />
    </dialog>
  );
}

export function MemoryPanel({
  connected,
  version,
  latestRecord,
}: {
  connected: boolean;
  version: number;
  latestRecord: string | null;
}) {
  const [attempt, setAttempt] = useState(0);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("");
  const [source, setSource] = useState("");
  const [listener, setListener] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [oldest, setOldest] = useState(false);
  const [page, setPage] = useState(0);

  const [ids, setIds] = useState<string[]>([]);
  const harnesses = useHarnesses();
  const [openId, setOpenId] = useState<string | null>(null);
  const pageSize = 25;
  useEffect(() => {
    const timer = setTimeout(() => {
      setFilter(query.trim());
      setPage(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [query]);
  useEffect(() => {
    setPage(0);
  }, [version]);
  const listing = usePrivateRead({
    key: `memory:${JSON.stringify([filter, source, listener, since, until, oldest, page, attempt, version])}`,
    enabled: connected,
    interval: 15000,
    load: async (signal) => {
      const params = new URLSearchParams({
        text: filter,
        limit: String(pageSize),
        offset: String(page * pageSize),
        oldest_first: String(oldest),
      });
      if (source) params.set("source_type", source);
      if (listener) params.set("listener_type", listener);
      if (since)
        params.set(
          "since",
          new Date(since + "T00:00:00").toISOString().replace(".000Z", "Z"),
        );
      if (until)
        params.set(
          "until",
          new Date(until + "T23:59:59").toISOString().replace(".000Z", "Z"),
        );
      if (since && until && since > until)
        throw new Error("The From date must be on or before the To date.");
      const value = await read("?" + params, {
        signal,
        limit: 2 * 1024 * 1024,
        timeout: 75000,
      });
      return { records: memoryCards(value.records), hasMore: value.has_more };
    },
  });
  const records = listing.value?.records ?? [];
  const hasMore = listing.value?.hasMore ?? false;
  const loading = listing.loading;
  const loaded = !!listing.value;
  const error = listing.error?.message;
  const open =
    openId && listing.value
      ? (records.find((card) => card.akousma_id === openId) ?? {
          akousma_id: openId,
        })
      : null;
  useEffect(() => {
    if (!open && !listing.loading) setOpenId(null);
  }, [open, listing.loading]);
  function reset() {
    setQuery("");
    setFilter("");
    setSource("");
    setListener("");
    setSince("");
    setUntil("");
    setPage(0);
  }
  const filtered = !!(query || source || listener || since || until);
  return (
    <div className="memory-workspace">
      {!connected ? (
        <p className="unavailable">
          Connect the local Akousmata service to read listening memory.
        </p>
      ) : (
        <>
          <div className="memory-toolbar">
            <label className="memory-search">
              Search records
              <input
                type="search"
                value={query}
                placeholder="Search memory…"
                maxLength={200}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            <label>
              Source
              <select
                value={source}
                onChange={(e) => {
                  setSource(e.target.value);
                  setPage(0);
                }}
              >
                <option value="">All sources</option>
                <option value="recorded">Recorded</option>
                <option value="imported">Imported files</option>
                <option value="cloned">Cloned</option>
                <option value="designed">Designed</option>
                <option value="generated">Generated</option>
                <option value="unknown">Unspecified</option>
              </select>
            </label>
            <label>
              Listener
              <select
                value={listener}
                onChange={(e) => {
                  setListener(e.target.value);
                  setPage(0);
                }}
              >
                <option value="">All listeners</option>
                {[
                  "agent",
                  "human",
                  "hybrid",
                  "sensor",
                  "ensemble",
                  "community",
                  "institution",
                  "other_animal",
                  "habitat",
                  "other",
                ].map((v) => (
                  <option key={v} value={v}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label>
              From
              <input
                type="date"
                value={since}
                onChange={(e) => {
                  setSince(e.target.value);
                  setPage(0);
                }}
              />
            </label>
            <label>
              To
              <input
                type="date"
                value={until}
                onChange={(e) => {
                  setUntil(e.target.value);
                  setPage(0);
                }}
              />
            </label>
            {filtered && <button onClick={reset}>Clear filters</button>}
            <button onClick={() => setAttempt((n) => n + 1)} disabled={loading}>
              Refresh
            </button>
          </div>
          <DirectInquiry ids={ids} change={setIds} />
          <AcousticSearch
            scope="memory"
            seeds={records.map((r) => ({
              id: "record:" + r.akousma_id,
              title: r.summary || r.akousma_id,
            }))}
            onMemory={(card) => setOpenId(card.akousma_id)}
          />
          {error && (
            <p role="alert">
              {error}
              {loaded
                ? " Previously loaded rows are shown; they may not match the current filters."
                : ""}
            </p>
          )}
          <div
            className="memory-table-region"
            role="region"
            aria-label="Auditum records table; scroll horizontally for more columns"
            tabIndex={0}
            aria-busy={loading}
          >
            <table className="memory-table">
              <caption className="sr-only">
                Private Auditum records. Open a record to inspect its full
                account.
              </caption>
              <thead>
                <tr>
                  <th
                    scope="col"
                    aria-sort={oldest ? "ascending" : "descending"}
                  >
                    <button
                      onClick={() => {
                        setOldest((v) => !v);
                        setPage(0);
                      }}
                    >
                      Recorded {oldest ? "↑" : "↓"}
                    </button>
                  </th>
                  <th
                    scope="col"
                    title="Account/Auditum: Retained attributable result; may not equal one model call."
                  >
                    Listening account
                  </th>
                  <th
                    scope="col"
                    title="Source/asset: Identified source or retained bytes, with segment identity stated."
                  >
                    Source
                  </th>
                  <th scope="col">Duration</th>
                  <th
                    scope="col"
                    title="Listener/actor: Attributed actor identity; not number of model weights."
                  >
                    Listeners
                  </th>
                  <th
                    scope="col"
                    title="Pass: A performed listening operation on an admitted input."
                  >
                    Listenings
                  </th>
                  <th scope="col">Path</th>
                </tr>
              </thead>
              <tbody>
                {records.map((record) => (
                  <tr
                    key={record.akousma_id}
                    data-latest={record.akousma_id === latestRecord}
                    onClick={(e) => {
                      e.currentTarget.querySelector("button")?.focus();
                      setOpenId(record.akousma_id);
                    }}
                  >
                    <td>
                      <time dateTime={record.created_at}>
                        {new Date(record.created_at).toLocaleDateString()}
                        <small>
                          {new Date(record.created_at).toLocaleTimeString([], {
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
                        </small>
                      </time>
                    </td>
                    <td>
                      {!!harnesses?.allowances.length && (
                        <label onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            aria-label={"Include account " + record.akousma_id}
                            checked={ids.includes(record.akousma_id)}
                            disabled={
                              !ids.includes(record.akousma_id) &&
                              ids.length >= 9
                            }
                            onChange={(e) =>
                              setIds(
                                e.target.checked
                                  ? [...ids, record.akousma_id]
                                  : ids.filter(
                                      (id) => id !== record.akousma_id,
                                    ),
                              )
                            }
                          />
                          {ids.includes(record.akousma_id)
                            ? " A" + (ids.indexOf(record.akousma_id) + 1)
                            : " Include"}
                        </label>
                      )}
                      <button
                        className="memory-record-link"
                        onClick={(e) => {
                          e.stopPropagation();
                          setOpenId(record.akousma_id);
                        }}
                        aria-label={"Open Auditum " + record.akousma_id}
                      >
                        <span>
                          {record.summary || "Attributed listening record"}
                        </span>
                      </button>
                      <small>
                        {record.akousma_id}
                        {record.akousma_id === latestRecord && " · Just saved"}
                      </small>
                    </td>
                    <td>
                      {record.source_type}
                      <small>{record.origin}</small>
                    </td>
                    <td>
                      {record.duration_seconds == null
                        ? "Observation"
                        : `${record.duration_seconds.toFixed(1)} s`}
                    </td>
                    <td>
                      {record.listener_types.join(" / ") || "Unattributed"}
                      <small>{record.distinct_listener_count} distinct</small>
                    </td>
                    <td>{record.listening_count}</td>
                    <td>
                      <a
                        className="memory-reason"
                        href={
                          "/history?record=" +
                          encodeURIComponent(record.akousma_id) +
                          "#reasoning-paths"
                        }
                        onClick={(e) => e.stopPropagation()}
                        title="View listening path"
                        aria-label={
                          "View path for Auditum " + record.akousma_id
                        }
                      >
                        ↗
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!records.length && (
              <p className="empty">
                {loading
                  ? "Reading memory…"
                  : error
                    ? "Memory could not be read."
                    : filtered
                      ? "No records match these filters."
                      : "No stored records yet. Choose a source and listen to create one."}
              </p>
            )}
          </div>
          <div className="memory-pagination">
            <span role="status">
              {loading
                ? "Refreshing…"
                : records.length
                  ? `${records.length} readable records on this page${filtered ? " matching your filters" : ""}`
                  : "No readable records on this page"}
            </span>
            <div>
              <button
                disabled={loading || page === 0}
                onClick={() => setPage((p) => p - 1)}
              >
                Previous
              </button>
              <span>Page {page + 1}</span>
              <button
                disabled={loading || !!error || !hasMore}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
      {open && <AuditumModal record={open} onClose={() => setOpenId(null)} />}
    </div>
  );
}
