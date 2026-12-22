import { HarnessHistory } from "./HarnessHistory";
import { ListeningAccounts, type Account } from "./ListeningAccounts";
import { openStackSection } from "./stackSections";
const ConfigurationHistory = lazy(() =>
  import("./ConfigurationHistory").then((m) => ({
    default: m.ConfigurationHistory,
  })),
);
const ResearchHistory = lazy(() =>
  import("./ResearchPanel").then((m) => ({ default: m.ResearchHistory })),
);
import { lazy, Suspense, useEffect, useState } from "react";
import { CachedPage } from "./CachedPage";
import { SessionHistory } from "./SessionHistory";
const HistoryRecords = lazy(() =>
  import("./HistoryRecords").then((m) => ({ default: m.HistoryRecords })),
);
const InscriptionHistory = lazy(() =>
  import("./InscriptionHistory").then((m) => ({
    default: m.InscriptionHistory,
  })),
);
import { historyUrl, readHistoryRoute, type HistoryView } from "./historyState";
import { scoped } from "./api";
import { download } from "./RecordDialog";
import type { Sound } from "./AudioLibrary";
import { ReasoningPath } from "./ReasoningHistory";
import type { ReasoningChain } from "./ReasoningHistory";
import { runtime } from "./runtime";
const PublicHistory = lazy(() =>
  import("./PublicHistory").then((m) => ({ default: m.PublicHistory })),
);
import { PageHead } from "./ui";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";
type Chain = {
  accounts?: Account[];
  reasoning?: ReasoningChain[];
  card: {
    akousma_id: string;
    summary: string;
    created_at: string;
    source_type: string;
  };
  record: {
    capture: unknown;
    provenance: unknown;
    auditum?: {
      listenings?: {
        listening_id: string;
        listener_id: string;
        route?: string[];
        contract?: string;
      }[];
      route_decisions?: unknown[];
    };
    listening: unknown;
  };
  sha256: string;
  sounds: (Sound & { relationship: string; source: unknown })[];
};
type Snapshot = {
  unavailable_direct_count?: number;
  id: string;
  captured_at: string;
  chains: Chain[];
  has_more_records: boolean;
  audio_policy: string;
  executions?: unknown[];
  discoveries?: unknown[];
  programs?: unknown[];
  swarms?: unknown[];
  runs?: unknown[];
  capture_window?: unknown;
};
const api = scoped("/api/owner/history", "History unavailable");
export function HistoryPage({ route }: { route: string }) {
  const routeState = readHistoryRoute(
    route.includes("?") ? route.slice(route.indexOf("?")) : "",
  );
  const [local, setLocal] = useState<boolean | null>(null);
  const [selected, setSelected] = useState("");
  const [recordId, setRecordId] = useState("");
  const [filter, setFilter] = useState("");
  const [runtimeError, setRuntimeError] = useState("");
  const action = usePrivateAction();
  const [snapshotPage, setSnapshotPage] = useState(0);
  const [snapshotRevision, setSnapshotRevision] = useState("");
  const listing = usePrivateRead<{
    revision?: string;
    has_more?: boolean;
    snapshots: { id: string; captured_at: string; count: number }[];
  }>({
    key: `history-snapshots:${snapshotPage}:${snapshotPage ? snapshotRevision : ""}`,
    enabled: !!local && routeState.view === "snapshots",
    load: (signal) =>
      api(
        snapshotPage
          ? "?" +
              new URLSearchParams({
                offset: String(snapshotPage * 100),
                revision: snapshotRevision,
              })
          : "",
        { signal, limit: 34 * 1024 * 1024 },
      ),
  });
  const retained = usePrivateRead<Snapshot>({
    key: `snapshot:${selected}`,
    enabled:
      !!local &&
      routeState.view === "snapshots" &&
      !!selected &&
      selected !== "fixture",
    load: (signal) =>
      api("/" + encodeURIComponent(selected), {
        signal,
        limit: 34 * 1024 * 1024,
      }),
  });
  const index = listing.value?.snapshots ?? [];
  const snapshot = retained.value;
  const busy = action.busy || retained.loading;
  const error =
    action.error ||
    retained.error?.message ||
    listing.error?.message ||
    runtimeError;
  useEffect(() => {
    if (!selected && listing.value?.snapshots.length)
      setSelected(listing.value.snapshots[0].id);
  }, [selected, listing.value]);
  function navigate(
    view: HistoryView,
    selection?: { record?: string; execution?: string },
  ) {
    history.pushState(null, "", historyUrl(view, selection));
    window.dispatchEvent(new PopStateEvent("popstate"));
  }
  useEffect(() => {
    let active = true;
    runtime()
      .then((v) => {
        if (!active) return;
        setLocal(v.owner_controls);
      })
      .catch((e) => active && setRuntimeError(e.message));
    return () => {
      active = false;
    };
  }, [routeState.view]);
  useEffect(() => {
    setRecordId("");
  }, [selected]);
  async function capture() {
    await action.run(async (signal) => {
      const value: Snapshot = await api("", {
        method: "POST",
        body: {},
        signal,
        limit: 34 * 1024 * 1024,
      });
      if (snapshotPage) setSnapshotPage(0);
      else await listing.refresh();
      signal.throwIfAborted();
      setSelected(value.id);
    });
  }
  async function downloadSnapshot() {
    await action.run(async (signal) => {
      // Export the newly checked payload, never the retained copy from an earlier permission check.
      const current = await retained.refresh();
      signal.throwIfAborted();
      download("listening-swarm-history-" + current.id + ".json", current);
    });
  }
  if (local === null)
    return (
      <main id="main">
        <p role={error ? "alert" : "status"}>{error || "Opening History…"}</p>
      </main>
    );
  if (!local) return <PublicHistory />;
  const chains =
    snapshot?.chains.filter((c) =>
      (c.card.summary + " " + c.card.akousma_id)
        .toLowerCase()
        .includes(filter.toLowerCase()),
    ) || [];
  const chain = chains.find((c) => c.card.akousma_id === recordId) || chains[0];
  return (
    <>
      <main id="main" className="history-page">
        <PageHead
          title="History"
          sub="saved executions · records · inscriptions · snapshots"
        />
        <nav className="view-switch" aria-label="History views">
          {(
            [
              "executions",
              "records",
              "inscriptions",
              "snapshots",
            ] as HistoryView[]
          ).map((view) => (
            <a
              key={view}
              href={historyUrl(view)}
              aria-current={routeState.view === view ? "page" : undefined}
            >
              {view[0].toUpperCase() + view.slice(1)}
            </a>
          ))}
        </nav>
        {routeState.problem && <p role="alert">{routeState.problem}</p>}
        {!local && routeState.view !== "snapshots" && (
          <p className="unavailable">
            Connect the local owner services to inspect private History.
          </p>
        )}
        {local && routeState.view === "executions" && <HarnessHistory />}
        {local && routeState.view === "executions" && (
          <SessionHistory
            chosen={routeState.execution}
            onChoose={(execution) => navigate("executions", { execution })}
            onOpenRecord={(record) => navigate("records", { record })}
          />
        )}
        {local && routeState.view === "records" && (
          <HistoryRecords
            selected={routeState.record}
            onSelect={(record) => navigate("records", { record })}
          />
        )}
        {local && routeState.view === "inscriptions" && (
          <InscriptionHistory
            key={routeState.record}
            selected={routeState.record}
          />
        )}
        {routeState.view === "snapshots" && (
          <>
            <Suspense
              fallback={
                <p role="status">Opening configuration and research history…</p>
              }
            >
              {local && <ConfigurationHistory />}
              {local && <ResearchHistory />}
            </Suspense>
            <section
              className="history-stage"
              aria-labelledby="snapshots-title"
            >
              <div className="section-heading">
                <h2 id="snapshots-title">Cached signal chains</h2>
                {local && (
                  <button disabled={busy} onClick={capture}>
                    {busy ? "Loading…" : "Cache current signal chains"}
                  </button>
                )}
              </div>
              <div className="history-toolbar">
                <label>
                  Snapshot
                  <select
                    value={selected}
                    onChange={(e) => setSelected(e.target.value)}
                  >
                    <option value="">Select a snapshot</option>
                    {index.map((s) => (
                      <option key={s.id} value={s.id}>
                        {new Date(s.captured_at).toLocaleString()} · {s.count}{" "}
                        signals
                      </option>
                    ))}
                    <option value="fixture">
                      Synthetic pulse · public demonstration
                    </option>
                  </select>
                </label>
                {snapshotPage > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      setSelected("");
                      setSnapshotPage(listing.error ? 0 : snapshotPage - 1);
                    }}
                  >
                    {listing.error ? "Refresh snapshots" : "Newer snapshots"}
                  </button>
                )}
                {listing.value?.has_more && (
                  <button
                    type="button"
                    onClick={() => {
                      setSelected("");
                      setSnapshotRevision(listing.value?.revision ?? "");
                      setSnapshotPage(snapshotPage + 1);
                    }}
                  >
                    Older snapshots
                  </button>
                )}
              </div>
              {error && <p role="alert">{error}</p>}
              {!selected && (
                <p className="source-detail">
                  Select the public demonstration or cache the current local
                  signal chains.
                </p>
              )}
              {snapshot && (
                <>
                  <small className="source-detail">
                    Cached {new Date(snapshot.captured_at).toLocaleString()}.{" "}
                    {snapshot.audio_policy}
                    {snapshot.has_more_records &&
                      " Includes the 100 most recent records."}
                  </small>
                  <details>
                    <summary>Frozen execution data at capture time</summary>
                    <p>
                      {snapshot.executions?.length ?? 0} indexed executions ·{" "}
                      {snapshot.runs?.length ?? 0} runs ·{" "}
                      {snapshot.programs?.length ?? 0} programs ·{" "}
                      {snapshot.swarms?.length ?? 0} swarms ·{" "}
                      {snapshot.discoveries?.length ?? 0} discoveries
                    </p>
                    <h3>Capture window</h3>
                    <pre>
                      {JSON.stringify(snapshot.capture_window, null, 2)}
                    </pre>
                    <pre>
                      {JSON.stringify(
                        {
                          executions: snapshot.executions,
                          runs: snapshot.runs,
                          programs: snapshot.programs,
                          swarms: snapshot.swarms,
                          discoveries: snapshot.discoveries,
                        },
                        null,
                        2,
                      )}
                    </pre>
                  </details>
                  <div className="history-toolbar">
                    {!!snapshot.unavailable_direct_count && (
                      <p role="status">
                        {snapshot.unavailable_direct_count} direct listening
                        accounts cannot currently be verified.
                      </p>
                    )}
                    <label>
                      Find a signal
                      <input
                        type="search"
                        value={filter}
                        onChange={(e) => setFilter(e.target.value)}
                        placeholder="Search cached memories"
                      />
                    </label>
                    <label>
                      Signal
                      <select
                        value={chain?.card.akousma_id || ""}
                        onChange={(e) => setRecordId(e.target.value)}
                      >
                        {chains.map((c) => (
                          <option
                            key={c.card.akousma_id}
                            value={c.card.akousma_id}
                          >
                            {c.card.summary.slice(0, 100) || c.card.akousma_id}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  {!chain ? (
                    <p>No cached signals match.</p>
                  ) : (
                    <>
                      <ol
                        className="history-chain"
                        aria-label="Recorded signal chain"
                      >
                        <li>Source</li>
                        <li>Listening routes</li>
                        <li>Memory</li>
                        <li>Reasoning</li>
                        <li>Sound lineage</li>
                      </ol>
                      <section className="history-stage">
                        <h3>Source</h3>
                        <p>
                          {chain.card.source_type} ·{" "}
                          {new Date(chain.card.created_at).toLocaleString()}
                        </p>
                        <details>
                          <summary>Capture and provenance</summary>
                          <pre>
                            {JSON.stringify(
                              {
                                capture: chain.record.capture,
                                provenance: chain.record.provenance,
                              },
                              null,
                              2,
                            )}
                          </pre>
                        </details>
                      </section>
                      <section className="history-stage">
                        <h3>Listening routes</h3>
                        <ListeningAccounts accounts={chain.accounts} />
                        <div className="table-wrap">
                          <table>
                            <thead>
                              <tr>
                                <th>Listener</th>
                                <th>Route</th>
                                <th>Contract</th>
                              </tr>
                            </thead>
                            <tbody>
                              {chain.record.auditum?.listenings?.map((l) => (
                                <tr key={l.listening_id}>
                                  <td>{l.listener_id}</td>
                                  <td>
                                    {l.route?.join(" → ") ||
                                      "No route retained"}
                                  </td>
                                  <td>{l.contract || "Unspecified"}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                        <details>
                          <summary>
                            Route decisions and retained listening
                          </summary>
                          <pre>
                            {JSON.stringify(
                              {
                                decisions:
                                  chain.record.auditum?.route_decisions,
                                listening: chain.record.listening,
                              },
                              null,
                              2,
                            )}
                          </pre>
                        </details>
                      </section>
                      <section className="history-stage">
                        <h3>Memory</h3>
                        <p>{chain.card.summary}</p>
                        <p className="mono break">{chain.card.akousma_id}</p>
                        <button
                          type="button"
                          onClick={() =>
                            openStackSection(
                              "analysis",
                              "?asset=record:" +
                                encodeURIComponent(chain.card.akousma_id),
                            )
                          }
                        >
                          Analyze retained audio
                        </button>
                        <div className="control-actions">
                          <button
                            onClick={() =>
                              navigate("records", {
                                record: chain.card.akousma_id,
                              })
                            }
                          >
                            Open current Auditum
                          </button>
                        </div>
                        <details>
                          <summary>Cached Auditum record</summary>
                          <pre>{JSON.stringify(chain.record, null, 2)}</pre>
                          <p className="mono break">
                            Snapshot record SHA-256: {chain.sha256}
                          </p>
                        </details>
                      </section>
                      <section className="history-stage">
                        <h3>Cached attention paths</h3>
                        {chain.reasoning?.length ? (
                          chain.reasoning.map((r) => (
                            <ReasoningPath key={r.id} chain={r} cached />
                          ))
                        ) : (
                          <p className="source-detail">
                            No situated reasoning was cached for this signal.
                          </p>
                        )}
                      </section>
                      <section className="history-stage">
                        <h3>Sound lineage</h3>
                        <small className="source-detail">
                          Links come from explicit record references and sound
                          parentage. A retained recording is not a generated
                          sound.
                        </small>
                        {!chain.sounds.length && (
                          <p className="source-detail">
                            No sound influence or audio lineage was retained for
                            this record.
                          </p>
                        )}
                        {chain.sounds.map((s) => (
                          <article className="history-sound" key={s.key}>
                            <h4>{s.title}</h4>
                            <button
                              type="button"
                              onClick={() =>
                                openStackSection(
                                  "analysis",
                                  "?asset=library:" + s.key,
                                )
                              }
                            >
                              Analyze sound
                            </button>
                            <p>
                              {s.kind} · {s.relationship} ·{" "}
                              {s.model || s.provider}
                            </p>
                            <p className="break mono">{s.sound_id}</p>
                            <audio
                              controls
                              preload="none"
                              src={"/api/owner/generation/audio/" + s.key}
                              aria-label={"Play " + s.title}
                            />
                            <details>
                              <summary>Parents and memory influence</summary>
                              <pre>
                                {JSON.stringify(
                                  {
                                    parents: s.parents,
                                    memory_ids: s.memory_ids,
                                    memory_influences: s.memory_influences,
                                    source: s.source,
                                  },
                                  null,
                                  2,
                                )}
                              </pre>
                            </details>
                          </article>
                        ))}
                      </section>
                      <button
                        disabled={busy}
                        onClick={() => void downloadSnapshot()}
                      >
                        Download cached snapshot
                      </button>
                    </>
                  )}
                </>
              )}
            </section>
            {selected === "fixture" && (
              <section
                className="history-stage"
                aria-label="Public demonstration snapshot"
              >
                <h2>Public demonstration</h2>
                <CachedPage />
              </section>
            )}
          </>
        )}
      </main>
    </>
  );
}
