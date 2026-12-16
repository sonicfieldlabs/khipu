import { usePrivateRead } from "./usePrivateRead";
import { useEffect, useState } from "react";
import { scoped } from "./api";
import { StatusChip } from "./ui";
import { Inspected, Inspector, SelectRow } from "./Inspector";
import { ExecutionReader } from "./ExecutionReader";
import type { ExecutionRow } from "./ownerContracts";
import {
  executionStatus,
  isLiveExecution as live,
  shouldPollExecution,
  validExecutionDetail,
} from "./historyState";
const api = scoped("/api/owner/history/", "Execution history unavailable");
export function SessionHistory({
  onOpenRecord,
  chosen,
  onChoose,
}: {
  onOpenRecord: (id: string) => void;
  chosen: string;
  onChoose: (id: string) => void;
}) {
  const [childOffset, setChildOffset] = useState(0);
  const [collection, setCollection] = useState("");
  const [graphRevision, setGraphRevision] = useState("");
  const [kind, setKind] = useState("all");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [indexRevision, setIndexRevision] = useState("");
  const listing = usePrivateRead<any>({
    delay: query ? 220 : 0,
    key: `executions:${JSON.stringify([page, kind, query, page ? indexRevision : ""])}`,
    load: (signal) =>
      api(
        "executions?" +
          new URLSearchParams({
            limit: "50",
            offset: String(page * 50),
            ...(page && indexRevision ? { revision: indexRevision } : {}),
            text: query,
            kind,
          }),
        { signal, limit: 24 * 1024 * 1024 },
      ),
  });
  const rows: ExecutionRow[] = listing.value?.executions ?? [];
  const hasMore = listing.value?.has_more ?? false;
  const partial: any[] = listing.value?.partial ?? [];
  const loading = listing.loading || (!listing.value && !listing.error);
  const error = listing.error?.message;
  // Nothing is selected until a row is chosen; the choice lives in the URL (K-12, U6).
  const selected = !chosen
    ? null
    : rows.find((r) => r.kind + ":" + r.id === chosen) ||
      (/^(run|loop|chain|swarm|attention|discovery|schedule):[^\s/?#]+$/.test(
        chosen,
      )
        ? {
            kind: chosen.slice(0, chosen.indexOf(":")),
            id: chosen.slice(chosen.indexOf(":") + 1),
            status: "Selected",
            title: chosen,
          }
        : null);
  const [reading, setReading] = useState(false);
  const key = selected
    ? encodeURIComponent(selected.kind) + "/" + encodeURIComponent(selected.id)
    : "";
  useEffect(() => {
    setChildOffset(0);
    setCollection("");
    setGraphRevision("");
    setReading(false);
  }, [key]);

  const detail = usePrivateRead<any>({
    key: `execution:${key}:${collection}:${childOffset}:${graphRevision}`,
    enabled: !!key,
    interval: (value) =>
      shouldPollExecution(value, selected?.status) ? 5000 : 10000,
    load: async (signal) => {
      if (!selected)
        throw new DOMException("No execution selected", "AbortError");
      const params = new URLSearchParams();
      if (selected.kind !== "schedule") {
        params.set("child_limit", "20");
        params.set("child_offset", String(childOffset));
        if (collection) params.set("collection", collection);
        if (graphRevision) params.set("revision", graphRevision);
      }
      const qs = params.size ? "?" + params : "";
      const value = await api("executions/" + key + qs, {
        signal,
        limit: 24 * 1024 * 1024,
      });
      if (!validExecutionDetail(selected.kind, value))
        throw new Error("The saved execution returned malformed detail.");
      return value;
    },
  });
  const data = detail.value;
  const detailError = detail.error?.message;
  useEffect(() => {
    if (detail.error) setReading(false);
  }, [detail.error]);
  const record = (id: string) => (
    <button className="link-button mono break" onClick={() => onOpenRecord(id)}>
      {id}
    </button>
  );
  const inspector = selected ? (
    <Inspector
      selection={key}
      title={selected.title || selected.id}
      meta={`${selected.kind}:${selected.id}`}
      onClose={() => onChoose("")}
    >
      <p>
        <StatusChip active={live(executionStatus(data, selected.status))}>
          {data
            ? executionStatus(data, selected.status)
            : String(selected.status || "unknown").replaceAll("_", " ")}
        </StatusChip>{" "}
        {selected.kind === "schedule" ? "schedule receipt" : selected.kind}
      </p>
      {detailError && (
        <p role="alert" className="failure-band">
          {detailError} Private detail is withheld until access can be checked
          again.
          {(childOffset > 0 || graphRevision) && (
            <button
              onClick={() => {
                setChildOffset(0);
                setCollection("");
                setGraphRevision("");
              }}
            >
              Return to first page
            </button>
          )}
        </p>
      )}
      {!data && !detailError && (
        <p role="status">Reading the saved execution…</p>
      )}
      <dl>
        {selected.created_at && (
          <>
            <dt>When</dt>
            <dd>{new Date(selected.created_at).toLocaleString()}</dd>
          </>
        )}
        {selected.count != null && (
          <>
            <dt>Count</dt>
            <dd>{selected.count}</dd>
          </>
        )}
        {data?.swarm && (
          <>
            <dt>Agents</dt>
            <dd>
              {data.swarm.agents.length} · {data.swarm.status}
            </dd>
          </>
        )}
        {data?.program && (
          <>
            <dt>Progress</dt>
            <dd>
              {data.program.stopping_reason ||
                `Cycle ${data.program.cycle}, step ${data.program.step}`}
            </dd>
          </>
        )}
        {data?.occurrence && (
          <>
            <dt>Scheduled</dt>
            <dd>
              {new Date(data.occurrence.scheduled_utc * 1000).toLocaleString()}{" "}
              · {data.occurrence.target}
            </dd>
          </>
        )}
      </dl>
      {data?.program?.swarm_id && (
        <a href={`/history?execution=swarm:${data.program.swarm_id}`}>
          Part of this Swarm ↗
        </a>
      )}
      {!!data?.runs?.length && (
        <section aria-label="Runs in this execution">
          <h3>Runs</h3>
          <ol className="inspector-runs">
            {data.runs.slice(0, 12).map((r: any) => (
              <li key={r.id}>
                <span>{r.options?.source?.label || r.id}</span>{" "}
                <StatusChip active={live(r.status)}>{r.status}</StatusChip>
                {r.results?.record_id && record(r.results.record_id)}
              </li>
            ))}
          </ol>
          {(data.run_count_total ?? data.child_count ?? data.runs.length) >
            12 && (
            <small className="source-detail">
              12 of{" "}
              {data.run_count_total ?? data.child_count ?? data.runs.length};
              the execution pages has the rest.
            </small>
          )}
        </section>
      )}
      <div className="control-actions">
        <button disabled={!data} onClick={() => setReading(true)}>
          Read the whole execution
        </button>
        <a
          href={"/api/owner/history/executions/" + key}
          target="_blank"
          rel="noreferrer"
        >
          Execution page (JSON) ↗
        </a>
      </div>
    </Inspector>
  ) : null;
  return (
    <>
      <Inspected inspector={inspector}>
        <section
          className="history-stage execution-history"
          aria-labelledby="executions-title"
        >
          <div className="section-heading">
            <h2 id="executions-title">Saved executions</h2>
          </div>
          <div className="history-toolbar">
            <label>
              Find an execution
              <input
                type="search"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setPage(0);
                  onChoose("");
                }}
                placeholder="Source, name, ID…"
              />
            </label>
            <label>
              Execution type
              <select
                value={kind}
                onChange={(e) => {
                  setKind(e.target.value);
                  setPage(0);
                  onChoose("");
                }}
              >
                <option value="all">All execution types</option>
                <option value="run">Listening runs</option>
                <option value="chain">Chains</option>
                <option value="loop">Loops</option>
                <option value="swarm">Swarms</option>
                <option value="discovery">Discovery explorations</option>
                <option value="attention">Attention paths / agents</option>
                <option value="schedule">Scheduled occurrence receipts</option>
              </select>
            </label>
          </div>
          <div
            className="table-wrap history-execution-table"
            role="region"
            aria-label="Saved execution index"
            aria-busy={loading}
          >
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Kind</th>
                  <th>Saved execution</th>
                  <th>Status</th>
                  <th>Count</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const identity = row.key || `${row.kind}:${row.id}`;
                  return (
                    <tr key={identity} data-selected={identity === chosen}>
                      <td>{new Date(row.created_at ?? "").toLocaleString()}</td>
                      <td>
                        {row.kind === "schedule"
                          ? "schedule receipt"
                          : row.kind}
                      </td>
                      <td>
                        <SelectRow
                          selected={identity === chosen}
                          onSelect={() =>
                            onChoose(identity === chosen ? "" : identity)
                          }
                        >
                          {row.title || row.id}
                        </SelectRow>
                        <small className="mono break">{identity}</small>
                      </td>
                      <td data-field="Status">
                        {String(row.status || "unknown").replaceAll("_", " ")}
                      </td>
                      <td data-field="Count">
                        {row.kind === "schedule"
                          ? "receipt"
                          : (row.count ?? "—")}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {!rows.length && (
              <p>
                {loading ? "Reading executions…" : "No matching executions."}
              </p>
            )}
          </div>
          <div className="control-actions">
            <button
              disabled={loading || !page}
              onClick={() => {
                setPage((p) => (error ? 0 : p - 1));
                onChoose("");
              }}
            >
              {error && page ? "Refresh executions" : "Previous executions"}
            </button>
            <span>Page {page + 1}</span>
            <button
              disabled={loading || !hasMore}
              onClick={() => {
                setIndexRevision(listing.value?.revision ?? "");
                setPage((p) => p + 1);
                onChoose("");
              }}
            >
              Next executions
            </button>
          </div>
          {error && <p role="alert">{error}</p>}
          {partial.length > 0 && (
            <p role="status">
              Partial index: {partial.map((part) => part.source).join(", ")}{" "}
              could not be read. Available rows remain visible.
            </p>
          )}
        </section>
      </Inspected>
      {reading && data && selected && (
        <ExecutionReader
          selected={selected}
          data={data}
          executionKey={key}
          childOffset={childOffset}
          collection={collection}
          graphRevision={graphRevision}
          detailLoading={detail.loading}
          refresh={detail.refresh}
          setChildOffset={setChildOffset}
          setCollection={setCollection}
          setGraphRevision={setGraphRevision}
          onClose={() => setReading(false)}
          onOpenRecord={onOpenRecord}
        />
      )}
    </>
  );
}
