import type { Dispatch, SetStateAction } from "react";
import { PublicationReadinessBadge } from "./PublicationReadiness";
import { ReasoningPath } from "./ReasoningHistory";
import { BudgetSummary, defaultBoundaries } from "./AttentionControls";
import { DetailDialog } from "./DetailDialog";
import { StatusChip } from "./ui";
import { executionStatus, isLiveExecution as live } from "./historyState";
import type { ExecutionRow } from "./ownerContracts";

/** The recorded `modulation` event for one run: values, changes and refusals. */
function ModulationReceipt({ event }: { event: any }) {
  return (
    <details className="history-modulation">
      <summary>Modulation receipt</summary>
      <ul className="mod-receipt-list">
        {(event.samples ?? []).map((sample: any) => (
          <li key={sample.source_id}>
            <strong>{sample.source_id}</strong> ·{" "}
            {sample.value == null ? "—" : sample.value.toFixed(2)}
            {sample.stale ? " · stale" : ""}
            <small> · {sample.basis}</small>
          </li>
        ))}
      </ul>
      {(event.applied ?? []).length > 0 && (
        <ul className="mod-receipt-list">
          {(event.applied ?? []).map((change: any, index: number) => (
            <li key={index}>
              {change.destination}: {JSON.stringify(change.from)} →{" "}
              {JSON.stringify(change.to)}
            </li>
          ))}
        </ul>
      )}
      {(event.skipped ?? []).length > 0 && (
        <ul className="mod-receipt-list">
          {(event.skipped ?? []).map((skip: any, index: number) => (
            <li key={index}>
              skipped · {skip.destination}: {skip.reason}
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}
/**
 * Counts for the selected Swarm, taken from its own runs.
 *
 * In the paper's units: a step is an orchestration unit, an executed analysis
 * did its own work, a reuse consumed someone else's and names the producer, and
 * an account is a retained attributable result. A cache hit is not an analysis.
 */
function SwarmCounts({ runs, agents }: { runs?: any[]; agents?: any[] }) {
  if (!runs?.length) return null;
  const reuses = runs.filter((r) => r.results?.analysis_receipt?.reused);
  const analyses = runs.filter((r) => !r.results?.analysis_receipt?.reused);
  const accounts = new Set(
    runs.map((r) => r.results?.record_id).filter(Boolean),
  );
  const renders = runs.flatMap((r) => r.results?.sounds ?? []);
  const producers = new Set(
    reuses
      .map((r) => r.results?.analysis_receipt?.producer_run_id)
      .filter(Boolean),
  );
  return (
    <div className="swarm-counts">
      <p>
        <strong>Counted from this Swarm's receipts:</strong>{" "}
        <span title="Orchestration unit; can reuse work or include several owner operations">
          {runs.length} steps
        </span>{" "}
        ·{" "}
        <span title="Executed source analysis; a cache hit does not increment independent analysis">
          {analyses.length} executed analyses
        </span>{" "}
        ·{" "}
        <span title="Receipt that existing work was consumed; names the producer">
          {reuses.length} reuses
        </span>{" "}
        ·{" "}
        <span title="Retained attributable result; may not equal one model call">
          {accounts.size} accounts
        </span>{" "}
        ·{" "}
        <span title="Attributed actor identity; not number of model weights">
          {agents?.length ?? 0} trajectories
        </span>{" "}
        ·{" "}
        <span title="New sound object, whose subsequent review is a new subject">
          {renders.length} renders
        </span>
      </p>
      {producers.size > 0 && (
        <p className="source-detail">
          Reused work was produced by{" "}
          {[...producers].map((id) => String(id)).join(", ")}. Reuse names its
          producer and declines independent corroboration.
        </p>
      )}
    </div>
  );
}

export function ExecutionReader({
  selected,
  data,
  executionKey,
  childOffset,
  collection,
  graphRevision,
  detailLoading,
  refresh,
  setChildOffset,
  setCollection,
  setGraphRevision,
  onClose,
  onOpenRecord,
}: {
  selected: ExecutionRow;
  data: any;
  executionKey: string;
  childOffset: number;
  collection: string;
  graphRevision: string;
  detailLoading: boolean;
  refresh: () => Promise<unknown>;
  setChildOffset: Dispatch<SetStateAction<number>>;
  setCollection: Dispatch<SetStateAction<string>>;
  setGraphRevision: Dispatch<SetStateAction<string>>;
  onClose: () => void;
  onOpenRecord: (id: string) => void;
}) {
  const record = (id: string) => (
    <button className="link-button mono break" onClick={() => onOpenRecord(id)}>
      {id}
    </button>
  );
  return (
    <DetailDialog
      title={`${selected.title || selected.id} · execution evidence`}
      onClose={onClose}
    >
      <>
        <div className="control-actions">
          <StatusChip active={live(executionStatus(data, selected?.status))}>
            {executionStatus(data, selected?.status)} · {selected?.kind}
          </StatusChip>
          <a
            href={"/api/owner/history/executions/" + executionKey}
            target="_blank"
            rel="noreferrer"
          >
            Execution page (JSON) ↗
          </a>
        </div>
        {data.occurrence && (
          <section className="history-stage">
            <h3>Scheduled occurrence receipt</h3>
            <p>
              {new Date(data.occurrence.scheduled_utc * 1000).toLocaleString()}{" "}
              · {data.occurrence.target} ·{" "}
              {data.occurrence.status.replaceAll("_", " ")}
            </p>
            {data.occurrence.execution_id && (
              <p>
                Dispatched execution:{" "}
                <a
                  href={`/history?execution=${encodeURIComponent(
                    `${data.occurrence.target === "quick" ? "run" : data.occurrence.target}:${data.occurrence.execution_id}`,
                  )}`}
                >
                  {data.occurrence.execution_id}
                </a>
              </p>
            )}
            <small className="source-detail">
              This row is an agenda receipt and does not count as another
              listening.
            </small>
            <details>
              <summary>Frozen agenda entry and receipt</summary>
              <pre>
                {JSON.stringify(
                  {
                    occurrence: data.occurrence,
                    agenda_entry: data.agenda_entry,
                  },
                  null,
                  2,
                )}
              </pre>
            </details>
          </section>
        )}
        {data.swarm && (
          <section>
            <h3>Swarm trajectories</h3>
            <p>Counts below describe the current page only.</p>
            <SwarmCounts runs={data.runs} agents={data.swarm.agents} />
            <p>
              {data.swarm.agent_count ?? data.swarm.agents.length} agents ·{" "}
              {data.swarm.status}
            </p>
            <div className="swarm-grid">
              {data.swarm.agents.map((a: any) => (
                <article className="swarm-agent" key={a.id}>
                  <h4>
                    <a href={`/history?execution=loop:${a.id}`}>
                      {a.plan.name}
                    </a>
                  </h4>
                  <p>
                    {a.status} · {a.stopping_reason}
                  </p>
                  <BudgetSummary
                    limits={a.plan.limits}
                    cycles={a.plan.cycles}
                    generate={a.plan.allow_generation}
                  />
                  <p>
                    {a.run_count ?? a.run_ids.length} listening runs ·{" "}
                    {a.discovery_count ?? a.discoveries?.length ?? 0}{" "}
                    explorations
                  </p>
                </article>
              ))}
            </div>
            <small className="source-detail">
              Sibling agents share a Swarm parent. This does not imply agreement
              or influence; those connections require cited attention events.
            </small>
          </section>
        )}
        {data.program?.swarm_id && (
          <p>
            Part of{" "}
            <a href={`/history?execution=swarm:${data.program.swarm_id}`}>
              this Swarm ↗
            </a>
          </p>
        )}
        {data.paths?.map((path: any) => (
          <ReasoningPath
            key={path.id}
            chain={path}
            onOpenRecord={onOpenRecord}
          />
        ))}
        {data.discoveries?.map((d: any) => (
          <details key={d.id}>
            <summary>
              Discovery · {d.status} · {d.completed} listenings
            </summary>
            <p>{d.options?.direction || "Open exploration"}</p>
            <a href={`/history?execution=discovery:${d.id}`}>
              Open discovery and candidate pages ↗
            </a>
            {d.candidate_count != null && (
              <p>
                {d.candidate_count} candidates; open the discovery to inspect
                them.
              </p>
            )}
            <ol>
              {d.candidates.map((c: any) => (
                <li key={c.id}>
                  {c.title} · {c.state}
                  {c.library_key && (
                    <audio
                      controls
                      preload="none"
                      src={`/api/owner/generation/audio/${c.library_key}`}
                    />
                  )}
                  {c.reasoning_chain_id && (
                    <a
                      href={`/history?execution=attention:${c.reasoning_chain_id}`}
                    >
                      Inspect attention ↗
                    </a>
                  )}
                </li>
              ))}
            </ol>
            <pre>{JSON.stringify(d, null, 2)}</pre>
          </details>
        ))}
        {data.program && (
          <>
            <BudgetSummary
              limits={data.program.plan.limits || defaultBoundaries}
              cycles={data.program.plan.cycles}
              generate={data.program.plan.allow_generation}
            />
            <p>
              {data.program.stopping_reason ||
                `Cycle ${data.program.cycle}, step ${data.program.step}`}
            </p>
            {data.program.plan.parent_id && (
              <p className="mono break">
                Forked from {data.program.plan.parent_id}
              </p>
            )}
            <details>
              <summary>Operator interventions and execution log</summary>
              <pre>
                {JSON.stringify(
                  {
                    interventions: data.program.interventions,
                    events: data.program.events,
                    budget: data.program.budget,
                  },
                  null,
                  2,
                )}
              </pre>
            </details>
          </>
        )}
        {data.path && (
          <ReasoningPath
            key={data.path.id}
            chain={data.path}
            onOpenRecord={onOpenRecord}
          />
        )}
        {data.collections && Object.keys(data.collections).length > 0 && (
          <section aria-label="Execution collection pages">
            <label>
              Evidence collection
              <select
                value={data.collection}
                onChange={(event) => {
                  setCollection(event.target.value);
                  setChildOffset(0);
                  setGraphRevision(data.revision);
                }}
              >
                {Object.entries(data.collections).map(
                  ([name, info]: [string, any]) => (
                    <option key={name} value={name}>
                      {name === "children"
                        ? "Child operations"
                        : name.replaceAll("/", " › ")}{" "}
                      ({info.count})
                    </option>
                  ),
                )}
              </select>
            </label>
            <div className="control-actions child-pagination">
              <button
                disabled={detailLoading || childOffset === 0}
                onClick={() => {
                  setGraphRevision(data.revision);
                  setChildOffset(Math.max(0, childOffset - 20));
                }}
              >
                Previous collection page
              </button>
              <span>
                {data.page.count ? childOffset + 1 : 0}–
                {Math.min(childOffset + 20, data.page.count)} of{" "}
                {data.page.count}
              </span>
              <button
                disabled={detailLoading || !data.page.has_more}
                onClick={() => {
                  setGraphRevision(data.revision);
                  setChildOffset(data.page.next_offset);
                }}
              >
                Next collection page
              </button>
              <button
                onClick={() => {
                  setChildOffset(0);
                  setCollection("");
                  setGraphRevision("");
                  if (!collection && !graphRevision && childOffset === 0)
                    void refresh();
                }}
              >
                Refresh execution
              </button>
            </div>
            {data.child_count_complete === false && (
              <p role="status">
                Some agent records are unavailable; counts include known
                children only.
              </p>
            )}
            <small>
              Only this collection page is expanded. Open a child execution for
              its nested evidence.
            </small>
            {data.collection_items && (
              <details>
                <summary>Selected collection evidence</summary>
                <pre>{JSON.stringify(data.collection_items, null, 2)}</pre>
              </details>
            )}
          </section>
        )}
        {data.unavailable_children?.map((child: any) => (
          <p key={child.id} role="status">
            Child {child.id} is unavailable.
          </p>
        ))}
        <ol className="execution-runs">
          {data.runs?.map((r: any, index: number) => (
            <li key={r.id}>
              <div className="section-heading">
                <h3>
                  {index + 1}. {r.options.source.label}
                  {selected.kind !== "run" && (
                    <a href={`/history?execution=run:${r.id}`}>
                      Open run evidence ↗
                    </a>
                  )}
                </h3>
                <StatusChip active={live(r.status)}>{r.status}</StatusChip>
              </div>
              <ol
                className="history-chain run-centered-progression"
                aria-label="Run-centered reading progression"
              >
                <li className={r.options?.source ? "stage-active" : ""}>
                  1. Source
                </li>
                <li
                  className={
                    r.results?.listening_operation_id || r.status === "complete"
                      ? "stage-active"
                      : ""
                  }
                >
                  2. Pass
                </li>
                <li className={r.results?.record_id ? "stage-active" : ""}>
                  3. Account
                </li>
                <li
                  className={r.results?.reasoning_chain ? "stage-active" : ""}
                >
                  4. Context / Decision
                </li>
                <li
                  className={
                    r.options?.action_authority || r.results?.decision_receipt
                      ? "stage-active"
                      : ""
                  }
                >
                  5. Configured Action
                </li>
                <li className={r.results?.sounds?.length ? "stage-active" : ""}>
                  6. Render
                </li>
                <li
                  className={r.results?.generation_review ? "stage-active" : ""}
                >
                  7. Subsequent Pass
                </li>
              </ol>
              <div className="run-progression-details">
                <div className="progression-step-card">
                  <strong>1. Source:</strong> {r.options.source.kind} ·{" "}
                  {r.options.source.label}
                  {r.options.source.start_seconds != null && (
                    <span>
                      {" "}
                      · Window: {r.options.source.start_seconds}s–
                      {r.options.source.end_seconds ?? "end"}s
                    </span>
                  )}
                </div>
                <div className="progression-step-card">
                  <strong>2. Pass:</strong>{" "}
                  {r.options.source.model_id || "Observation contract"} · Route:{" "}
                  {r.options.source.route_preset}{" "}
                  {r.options.source.listening_mode || ""}
                  {r.results.listening_operation_id && (
                    <small className="mono break">
                      {" "}
                      · Op: {r.results.listening_operation_id}
                    </small>
                  )}
                  {r.results.analysis_receipt?.reused ? (
                    <p className="source-detail progression-line">
                      <em>Reuse receipt:</em> Shared analysis from{" "}
                      {r.results.analysis_receipt.producer_run_id}.
                    </p>
                  ) : (
                    <p className="source-detail progression-line">
                      <em>Analysis:</em> Executed source analysis on admitted
                      input.
                    </p>
                  )}
                </div>
                <div className="progression-step-card">
                  <strong>3. Account / Auditum:</strong>{" "}
                  {r.results.record_id
                    ? record(r.results.record_id)
                    : "Not yet retained"}
                  {r.results.record_sha256 && (
                    <small className="mono break">
                      {" "}
                      · Digest: {r.results.record_sha256}
                    </small>
                  )}
                </div>
                <div className="progression-step-card">
                  <strong>4. Context / Decision:</strong>{" "}
                  {r.results.reasoning_chain ? (
                    <span>
                      Attention chain with{" "}
                      {r.results.reasoning_chain.decisions?.length || 0}{" "}
                      decisions
                    </span>
                  ) : (
                    <span className="source-detail">
                      No situated reasoning chain recorded
                    </span>
                  )}
                </div>
                <div className="progression-step-card">
                  <strong>5. Configured / Admitted Action:</strong>{" "}
                  {r.results?.action_authority ? (
                    <>
                      Initiator:{" "}
                      <code>
                        {String(r.results.action_authority.initiator_class)}
                      </code>
                      {r.results.action_authority.independent_branch
                        ? " · independent branch"
                        : ""}
                    </>
                  ) : (
                    <span className="source-detail">
                      No action authority recorded for this run
                    </span>
                  )}{" "}
                  · Retention:{" "}
                  <code>
                    {r.results?.effective_retention?.effective_mode ||
                      r.options?.retention_mode ||
                      "not recorded"}
                  </code>
                  {r.results?.retention_receipt && (
                    <span className="source-detail">
                      {" "}
                      · custody: {String(r.results.retention_receipt.status)}
                    </span>
                  )}
                </div>
                {r.results.sounds?.length > 0 && (
                  <div className="progression-step-card" data-boundary>
                    <strong>6. Render (New Subject Boundary):</strong>
                    <p className="source-detail progression-line">
                      New sound object, whose subsequent review is a new
                      subject.
                    </p>
                    <ul className="progression-list">
                      {r.results.sounds.map((s: any) => (
                        <li key={s.sound_id || s.key}>
                          {s.title || s.sound_id}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {r.results.generation_review && (
                  <div className="progression-step-card">
                    <strong>7. Subsequent Pass:</strong> Generated descendant
                    review: {record(r.results.generation_review.record_id)}. It
                    does not corroborate the original source.
                  </div>
                )}
              </div>
              <PublicationReadinessBadge runId={r.id} />
              {r.results.analysis_receipt?.reused && (
                <small>
                  Shared listening from{" "}
                  {r.results.analysis_receipt.producer_run_id}: one observation
                  reused across attention paths.
                </small>
              )}
              {(() => {
                const events = data.program?.events ?? [];
                const runEvent = events.find(
                  (e: any) => e.type === "run" && e.run_id === r.id,
                );
                const receipt = runEvent
                  ? events.find(
                      (e: any) =>
                        e.type === "modulation" &&
                        e.cycle === runEvent.cycle &&
                        e.step === runEvent.step,
                    )
                  : null;
                return receipt ? <ModulationReceipt event={receipt} /> : null;
              })()}
              {r.results.generation_review && (
                <p>
                  Generated descendant review:{" "}
                  {record(r.results.generation_review.record_id)}. It does not
                  corroborate the original source.
                </p>
              )}
              {r.error && <p role="alert">{r.error}</p>}
              <details>
                <summary>Listening evidence and accountable record</summary>
                <p>{r.results.summary || "No summary retained"}</p>
                <pre>
                  {JSON.stringify(
                    {
                      source: r.options.source,
                      operation_id: r.results.listening_operation_id,
                      steps: r.steps,
                      shared_analysis: r.results.analysis_receipt,
                      acoustic_retrieval: r.results.acoustic_retrieval,
                      generated_review: r.results.generation_review,
                    },
                    null,
                    2,
                  )}
                </pre>
              </details>
              {r.results.reasoning_chain ? (
                <ReasoningPath
                  key={r.results.reasoning_chain.id}
                  chain={r.results.reasoning_chain}
                  onOpenRecord={onOpenRecord}
                />
              ) : (
                <small className="source-detail">
                  No situated attention path retained for this run.
                </small>
              )}
              {r.results.sounds?.map((s: any) => (
                <article className="history-sound" key={s.key}>
                  <h4>{s.title}</h4>
                  <audio
                    controls
                    preload="none"
                    aria-label={"Play " + s.title}
                    src={"/api/owner/generation/audio/" + s.key}
                  />
                  <p>
                    {s.model} · {s.parents?.length || 0} audio parents ·{" "}
                    {s.memory_influences?.length || 0} memory influences
                  </p>
                  {Array.isArray(r.results.independent_branches) &&
                    r.results.independent_branches.length > 0 && (
                      <p className="note progression-branch">
                        Independent branch:{" "}
                        {String(
                          (
                            r.results.independent_branches[0] as Record<
                              string,
                              unknown
                            >
                          ).initiator_class || "operator",
                        )}{" "}
                        configured (situated action:{" "}
                        {String(
                          (
                            r.results.independent_branches[0] as Record<
                              string,
                              unknown
                            >
                          ).reasoning_action || "stop",
                        )}
                        )
                      </p>
                    )}
                  <details>
                    <summary>Generation lineage and action authority</summary>
                    <pre>
                      {JSON.stringify(
                        {
                          action_authority:
                            (s as Record<string, unknown>).action_authority ||
                            r.results.action_authority ||
                            r.results.generation_authority,
                          context_reference: {
                            reasoning_decision_id:
                              r.results.reasoning_decision_id,
                            linkage:
                              (
                                (r.results.action_authority || {}) as Record<
                                  string,
                                  unknown
                                >
                              ).context_linkage ||
                              (r.results.reasoning_decision_id
                                ? "delivered_context"
                                : "unlinked"),
                          },
                          sound: s,
                        },
                        null,
                        2,
                      )}
                    </pre>
                  </details>
                </article>
              ))}
            </li>
          ))}
        </ol>
      </>
    </DetailDialog>
  );
}
