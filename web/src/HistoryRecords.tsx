import { useState } from "react";
import { scoped } from "./api";
import { harnessName } from "./ListeningAccounts";
import { memoryCards } from "./memoryCards";
import { usePrivateRead } from "./usePrivateRead";
import { EvidenceInspector } from "./EvidenceInspector";
import { Inspected, Inspector, SelectRow } from "./Inspector";

const read = scoped("/api/owner/memory", "Record history unavailable");

export function HistoryRecords({
  selected,
  onSelect,
}: {
  selected: string;
  onSelect: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [listener, setListener] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [page, setPage] = useState(0);
  const listing = usePrivateRead({
    key: `records:${JSON.stringify([query, source, listener, since, until, page])}`,
    delay: query ? 250 : 0,
    load: async (signal) => {
      if (since && until && since > until)
        throw new Error("The From date must be on or before the To date.");
      const params = new URLSearchParams({
        text: query.trim(),
        limit: "25",
        offset: String(page * 25),
      });
      if (source) params.set("source_type", source);
      if (listener) params.set("listener_type", listener);
      if (since)
        params.set("since", new Date(`${since}T00:00:00`).toISOString());
      if (until)
        params.set("until", new Date(`${until}T23:59:59`).toISOString());
      const value = await read("?" + params, { signal });
      return { records: memoryCards(value.records), hasMore: value.has_more };
    },
  });
  const records = listing.value?.records ?? [];
  const hasMore = listing.value?.hasMore ?? false;
  const loading = listing.loading || (!listing.value && !listing.error);
  const error = listing.error?.message;
  const chosen = records.find((record) => record.akousma_id === selected);
  return (
    <Inspected
      inspector={
        selected ? (
          <Inspector
            selection={selected}
            title={
              chosen
                ? `${chosen.source_type || "Record"} · ${new Date(chosen.created_at).toLocaleDateString()}`
                : "Record"
            }
            meta={selected}
            onClose={() => onSelect("")}
          >
            <EvidenceInspector recordId={selected} inInspector />
          </Inspector>
        ) : null
      }
    >
      <section className="history-stage" aria-labelledby="records-title">
        <h2 id="records-title">Listening records</h2>
        <div className="history-toolbar history-record-filters">
          <label>
            Search records
            <input
              type="search"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <label>
            Source
            <input
              value={source}
              placeholder="All source types"
              onChange={(event) => {
                setSource(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <label>
            Listener
            <input
              value={listener}
              placeholder="All listener types"
              onChange={(event) => {
                setListener(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <label>
            From
            <input
              type="date"
              value={since}
              onChange={(event) => {
                setSince(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <label>
            To
            <input
              type="date"
              value={until}
              onChange={(event) => {
                setUntil(event.target.value);
                setPage(0);
              }}
            />
          </label>
        </div>
        {error && <p role="alert">{error}</p>}
        <div
          className="table-wrap history-record-table"
          aria-busy={loading}
          role="region"
          aria-label="Saved listening records"
        >
          <table>
            <thead>
              <tr>
                <th>Recorded</th>
                <th title="Account/Auditum: Retained attributable result; may not equal one model call.">
                  Account
                </th>
                <th title="Source/asset: Identified source or retained bytes, with segment identity stated.">
                  Source
                </th>
                <th title="Listener/actor: Attributed actor identity; not number of model weights.">
                  Listeners
                </th>
              </tr>
            </thead>
            <tbody>
              {records.map((record) => (
                <tr
                  key={record.akousma_id}
                  data-selected={record.akousma_id === selected}
                >
                  <td>{new Date(record.created_at).toLocaleString()}</td>
                  <td>
                    <SelectRow
                      selected={record.akousma_id === selected}
                      onSelect={() =>
                        onSelect(
                          record.akousma_id === selected
                            ? ""
                            : record.akousma_id,
                        )
                      }
                    >
                      {record.summary || record.akousma_id}
                    </SelectRow>
                    <small className="mono break">{record.akousma_id}</small>
                  </td>
                  <td data-field="Source">
                    {record.source_type}
                    <small>{record.origin}</small>
                  </td>
                  <td data-field="Listener">
                    {record.listener_types.join(" / ") || "unattributed"}
                    {record.harness_id && (
                      <small>{harnessName(record.harness_id)}</small>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!records.length && (
            <p>
              {loading ? "Reading records…" : "No records match these filters."}
            </p>
          )}
        </div>
        <div className="control-actions">
          <button
            disabled={loading || page === 0}
            onClick={() => setPage((value) => value - 1)}
          >
            Previous
          </button>
          <span>Page {page + 1}</span>
          <button
            disabled={loading || !hasMore}
            onClick={() => setPage((value) => value + 1)}
          >
            Next
          </button>
        </div>
      </section>
    </Inspected>
  );
}
