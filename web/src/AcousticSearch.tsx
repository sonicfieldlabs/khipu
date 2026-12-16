import { useState } from "react";
import {
  usePrivateAction,
  usePrivateRead,
  usePrivateResult,
} from "./usePrivateRead";
import { scoped } from "./api";
import type { Card } from "./memoryCards";

type Seed = { id: string; title: string };
type Match = {
  id: string;
  title: string;
  record_id: string | null;
  library_key: string | null;
  card?: Card;
  generated: boolean;
  score: number;
  basis: string;
  segment: { start_seconds: number; end_seconds: number };
  parents: string[];
  space: unknown;
  deployment_id: string;
};
const api = scoped("/api/owner/acoustic", "Acoustic retrieval is unavailable");
const embeddings = scoped(
  "/api/owner/analysis/embeddings",
  "Oída embeddings unavailable",
);
export function AcousticSearch({
  scope = "all",
  analysis = false,
  seeds = [],
  onSound,
  onMemory,
}: {
  analysis?: boolean;
  scope?: "all" | "memory" | "library";
  seeds?: Seed[];
  onSound?: (key: string) => void;
  onMemory?: (card: Card) => void;
}) {
  const [model, setModel] = useState("");
  const [method, setMethod] = useState("pca");
  const projection = usePrivateResult<any>();
  const call = (path: string, body?: object, signal?: AbortSignal) => {
    const query =
      model && (!body || path.includes("/cancel"))
        ? "?model_id=" + encodeURIComponent(model)
        : "";
    const route = analysis
      ? path === "/query"
        ? "/search"
        : path === "/backfill"
          ? "/index"
          : path
      : path;
    return (analysis ? embeddings : api)(route + query, {
      body: body && model ? { ...body, model_id: model } : body,
      signal,
      timeout: 330000,
      limit: 2 * 1024 * 1024,
    });
  };
  const [expanded, setExpanded] = useState(false);
  const [queryNotice, setQueryNotice] = useState("");
  const [inspect, setInspect] = useState(false);
  const retained = usePrivateRead<any>({
    key: `acoustic-status:${scope}:${analysis}:${model}`,
    enabled: expanded,
    interval: 5000,
    load: (signal) =>
      analysis
        ? embeddings(
            "/status?catalog_only=true" +
              (model ? "&model_id=" + encodeURIComponent(model) : ""),
            { signal },
          )
        : call("/status", undefined, signal),
  });
  const index = usePrivateRead<any>({
    key: `acoustic-index:${scope}:${model}`,
    enabled: analysis && expanded && inspect,
    interval: 5000,
    load: (signal) => call("/status", undefined, signal),
  });
  const result = usePrivateResult<Match[]>();
  const actionRequest = usePrivateAction();
  const status = retained.value;
  const detail = analysis ? index.value : status;
  const choice = status?.selected;
  const audioOnly = !!choice && !choice.controls.modalities.includes("text");
  const rows = status ? (result.value ?? []) : [];
  const busy = actionRequest.busy;
  const error =
    actionRequest.error ||
    retained.error?.message ||
    index.error?.message ||
    queryNotice;
  const [mode, setMode] = useState("text"),
    [text, setText] = useState(""),
    [asset, setAsset] = useState(""),
    [generated, setGenerated] = useState(false),
    [offset, setOffset] = useState(0);
  const queryMode = audioOnly ? "sound" : mode;
  async function action(path: string, body: object) {
    setQueryNotice("");
    if (path === "/query") result.clear();
    await actionRequest.run(async (signal) => {
      const value = await call(path, body, signal);
      signal.throwIfAborted();
      if (path === "/query") {
        result.retain(value.results);
        if (value.query_receipt?.truncated)
          setQueryNotice(
            "This query exceeded 77 tokens; CLAP used its first 77 tokens. Shorten it for a complete query.",
          );
      } else if (path === "/cluster") projection.retain(value);
      else if (analysis) {
        if (inspect) await index.refresh();
        else setInspect(true);
      } else await retained.refresh();
    });
  }
  const selected = asset || seeds[0]?.id;
  const jobs = (detail?.jobs ?? []).filter(
    (job: any) =>
      !analysis ||
      !choice?.identity.space_id ||
      job.space === choice.identity.space_id,
  );
  const active = jobs.find((j: any) =>
    ["queued", "running", "cancelling"].includes(j.status),
  );
  return (
    <details
      className="acoustic-search"
      onToggle={(e) => {
        setExpanded(e.currentTarget.open);
        if (!e.currentTarget.open) setInspect(false);
      }}
    >
      <summary>Acoustic memory · find related sounds</summary>
      <small>
        Indexed sonic resemblance with a local encoder. Cosine scores depend on
        the selected model. Audio and Auditums stay unchanged.
        {detail?.stored_index &&
          ` ${detail.stored_index.assets} stored sources · ${detail.stored_index.segments} segments.`}
        {status?.space &&
          typeof status.space === "object" &&
          ` Encoder space ${String(choice?.identity.space_id?.slice(0, 12) ?? status.space.model ?? "local")}${
            (status.space as { revision?: string }).revision
              ? ` · revision ${(status.space as { revision?: string }).revision!.slice(0, 12)}`
              : ""
          } · vectors are keyed by this space, so a changed encoder never mixes with an older index.`}
      </small>
      {error && <p role="alert">{error}</p>}
      {analysis && (
        <div className="jukebox-toolbar">
          <label>
            Embedding deployment
            <select
              disabled={busy || !!active}
              value={model}
              onChange={(e) => {
                setInspect(false);
                setOffset(0);
                setModel(e.target.value);
                result.clear();
                projection.clear();
                setQueryNotice("");
              }}
            >
              <option value="">Owner default</option>
              {(status?.encoder_deployments ?? []).map((row: any) => (
                <option
                  key={row.identity.deployment}
                  value={row.identity.deployment}
                  disabled={!row.state.available}
                >
                  {row.identity.deployment} ·{" "}
                  {row.identity.family ?? "unverified"} ·{" "}
                  {row.identity.space_id?.slice(0, 12) ?? row.state.reason_code}
                  {!row.state.available && " · " + row.state.reason}
                </option>
              ))}
              <option value="mock">Simulated encoder</option>
            </select>
          </label>
          {choice && (
            <details>
              <summary>
                {choice.identity.deployment} ·{" "}
                {choice.controls.modalities.join(" + ")} ·{" "}
                {choice.identity.space?.dimensions} dimensions ·{" "}
                {choice.usage.license ?? "License unknown"}
              </summary>
              <p>
                {choice.usage.restrictions} {choice.state.reason}
              </p>
              <p className="break">
                Space {choice.identity.space_id} · {choice.resources.backend} ·{" "}
                {choice.resources.residency}
              </p>
              <pre>{JSON.stringify(choice.identity.space, null, 2)}</pre>
            </details>
          )}
          {analysis &&
            !inspect &&
            (status?.available || choice?.state.reason_code === "busy") && (
              <button type="button" onClick={() => setInspect(true)}>
                Inspect index and jobs
              </button>
            )}
          <label>
            Projection
            <select value={method} onChange={(e) => setMethod(e.target.value)}>
              <option value="pca">PCA</option>
              <option value="umap">UMAP</option>
            </select>
          </label>
          <button
            type="button"
            disabled={busy || !!active || !status?.available}
            onClick={() =>
              void action("/cluster", {
                scope,
                method,
                include_generated: generated,
              })
            }
          >
            Cluster indexed sounds
          </button>
        </div>
      )}
      {analysis && projection.value && status && (
        <Projection result={projection.value} onSound={onSound} />
      )}
      {status && !status.available && !active ? (
        <p>{status.reason}</p>
      ) : (
        <>
          <div className="jukebox-toolbar">
            <label>
              Query by
              <select
                value={queryMode}
                onChange={(e) => setMode(e.target.value)}
              >
                <option value="text" disabled={audioOnly}>
                  Description
                </option>
                <option value="sound">Existing sound</option>
              </select>
            </label>
            {queryMode === "text" ? (
              <label>
                Acoustic description
                <input
                  maxLength={500}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder="For example, brittle metallic rattles"
                />
              </label>
            ) : (
              <label>
                Query sound
                <select
                  value={selected || ""}
                  onChange={(e) => setAsset(e.target.value)}
                >
                  {!seeds.length && (
                    <option value="">No sound available</option>
                  )}
                  {seeds.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="source-check">
              <input
                type="checkbox"
                checked={generated}
                onChange={(e) => setGenerated(e.target.checked)}
              />
              Include generated sounds
            </label>
            <button
              type="button"
              disabled={
                !status?.available ||
                busy ||
                active ||
                (queryMode === "text" ? !text.trim() : !selected)
              }
              onClick={() =>
                void action("/query", {
                  scope,
                  include_generated: generated,
                  ...(queryMode === "text" ? { text } : { asset_id: selected }),
                })
              }
            >
              {busy ? "Working…" : "Find related sounds"}
            </button>
          </div>
          <details>
            <summary>Indexing controls</summary>
            <small>
              Explicit batches: up to 16 sources, 10-second segments, 120
              seconds per source, 15-minute job limit. Longer audio is skipped
              with a reason; existing embeddings are reused.
            </small>
            <div className="jukebox-toolbar">
              <label>
                Inventory offset
                <input
                  type="number"
                  min={0}
                  max={10000}
                  value={offset}
                  onChange={(e) =>
                    setOffset(
                      Math.max(0, Math.min(10000, Number(e.target.value))),
                    )
                  }
                />
              </label>
              <button
                type="button"
                disabled={!status?.available || busy || !!active}
                onClick={() => void action("/backfill", { offset, limit: 16 })}
              >
                Index next 16 sources
              </button>
              {selected && (
                <button
                  type="button"
                  disabled={!status?.available || busy || !!active}
                  onClick={() =>
                    void action("/backfill", { asset_ids: [selected] })
                  }
                >
                  Index query sound
                </button>
              )}
              {active && (
                <button
                  type="button"
                  onClick={() =>
                    void action("/jobs/" + active.id + "/cancel", {})
                  }
                >
                  Cancel indexing
                </button>
              )}
            </div>
            {jobs.slice(0, 3).map((job: any) => (
              <div key={job.id}>
                <p>
                  {job.status} · {job.completed}/{job.total ?? "?"} sources ·{" "}
                  {job.new_segments} new / {job.reused_segments} reused segments
                  {job.reason ? " · " + job.reason : ""}
                </p>
                {job.next_offset != null && (
                  <button
                    type="button"
                    onClick={() => setOffset(job.next_offset)}
                  >
                    Use next offset {job.next_offset}
                  </button>
                )}
                {!!job.errors?.length && (
                  <details>
                    <summary>{job.errors.length} source errors</summary>
                    <pre>{JSON.stringify(job.errors, null, 2)}</pre>
                  </details>
                )}
              </div>
            ))}
          </details>
          {rows.length > 0 && (
            <div className="jukebox-scroll">
              <table>
                <caption>
                  {rows.length} acoustic matches · one best segment per source
                </caption>
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>Segment</th>
                    <th>Resemblance</th>
                    <th>Use / inspect</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <td>
                        {row.title}
                        {row.generated && (
                          <small> · generated descendant</small>
                        )}
                      </td>
                      <td>
                        {row.segment.start_seconds.toFixed(1)}–
                        {row.segment.end_seconds.toFixed(1)} s
                      </td>
                      <td>{row.score.toFixed(3)}</td>
                      <td>
                        {row.library_key && onSound && (
                          <button
                            type="button"
                            onClick={() => onSound(row.library_key!)}
                          >
                            Use sound
                          </button>
                        )}
                        {row.card && onMemory && (
                          <button
                            type="button"
                            onClick={() => onMemory(row.card!)}
                          >
                            Inspect memory
                          </button>
                        )}
                        <details>
                          <summary>Evidence and lineage</summary>
                          <p>{row.basis}</p>
                          <pre>{JSON.stringify(row, null, 2)}</pre>
                        </details>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </details>
  );
}

function Projection({
  result,
  onSound,
}: {
  result: {
    method: string;
    points: { asset_id: string; coordinates: number[] }[];
  };
  onSound?: (key: string) => void;
}) {
  const pts = result.points;
  if (!pts.length) return <p>No eligible indexed segments.</p>;
  const scale = (axis: number) => {
    const values = pts.map((p) => p.coordinates[axis]);
    const min = Math.min(...values),
      max = Math.max(...values);
    return (n: number) => (min === max ? 0.5 : (n - min) / (max - min));
  };
  const x = scale(0),
    y = scale(1);
  return (
    <figure>
      <figcaption>
        {result.method.toUpperCase()} · {pts.length} segments · proximity is a
        model estimate
      </figcaption>
      <svg
        role="img"
        aria-label="Indexed sound projection"
        viewBox="0 0 480 208"
        style={{ maxWidth: "34rem", width: "100%" }}
      >
        {pts.map((p, i) => (
          <circle
            key={i}
            cx={8 + x(p.coordinates[0]) * 464}
            cy={200 - y(p.coordinates[1]) * 192}
            r={4}
            fill="currentColor"
          >
            <title>{p.asset_id}</title>
          </circle>
        ))}
      </svg>
      <details>
        <summary>Inspect segment coordinates</summary>
        {pts.map((p, i) => (
          <p className="break" key={i}>
            {p.asset_id} · {p.coordinates.map((n) => n.toFixed(3)).join(", ")}
            {p.asset_id.startsWith("library:") && onSound && (
              <button
                type="button"
                onClick={() => onSound(p.asset_id.slice(8))}
              >
                Select
              </button>
            )}
          </p>
        ))}
      </details>
    </figure>
  );
}
