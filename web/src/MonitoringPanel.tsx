import { HarnessHistory } from "./HarnessHistory";
import { QueuePanel } from "./QueuePanel";
import { useEffect, useState } from "react";
import { PRIVATE_LEASE_MS } from "./privateRead";
import { usePrivateRead } from "./usePrivateRead";
import {
  MonitorDisclosure,
  monitorSnapshot,
  sectionsWithheld,
} from "./MonitorDisclosure";
import { harnessName } from "./ListeningAccounts";
import { MonitoringEvidence } from "./MonitoringEvidence";
import { SwarmMonitor } from "./SwarmMonitor";
import { scoped } from "./api";
import { ReviewResolution } from "./TransportToolbar";
import { Help, StatusChip } from "./ui";
import { Inspected, Inspector, SelectRow } from "./Inspector";
import { refreshKhipuFeed, useKhipuFeed } from "./useKhipuFeed";

const read = scoped("/api/owner/monitoring/", "Monitoring unavailable");
const transport = scoped(
  "/api/owner/transport/",
  "Khipu transport unavailable",
);
const live = (status: string) =>
  ["running", "pausing", "paused", "stopping"].includes(status);
const tone = (status: string) =>
  status === "failed" || status === "needs_review"
    ? ("alert" as const)
    : ["stopped", "paused", "pausing", "stopping", "unsettled"].includes(status)
      ? ("caution" as const)
      : undefined;
const seconds = (ms?: number | null) =>
  ms == null ? "not recorded" : `${(ms / 1000).toFixed(1)} s`;

/** A run's recorded stages, in the order it recorded them. */
function RecordedStages({ run }: { run: any }) {
  if (!run.steps?.length)
    return <p className="source-detail">No stage is recorded yet.</p>;
  return (
    <ol className="recorded-stages">
      {run.steps.map((step: any, index: number) => (
        <li
          key={`${step.stage}:${index}`}
          aria-current={
            live(run.status) && index === run.steps.length - 1
              ? "step"
              : undefined
          }
        >
          <strong>{step.stage}</strong> · {seconds(step.latency_ms)}
          {step.detail && <small>{step.detail}</small>}
        </li>
      ))}
    </ol>
  );
}

/** The selected run, beside the Monitor (DESIGN.md §7): its stages and receipts. */
function RunInspector({
  id,
  run,
  onClose,
}: {
  id: string;
  run: any;
  onClose: () => void;
}) {
  if (!run)
    return (
      <Inspector selection={id} title="Run" meta={id} onClose={onClose}>
        <p>This run has left the monitoring window. History keeps it.</p>
        <a href={`/history?execution=run:${encodeURIComponent(id)}`}>
          Open in History ↗
        </a>
      </Inspector>
    );
  const source = run.source ?? {};
  return (
    <Inspector
      selection={id}
      title={source.label || run.id}
      meta={run.id}
      onClose={onClose}
    >
      <p>
        <StatusChip active={live(run.status)} tone={tone(run.status)}>
          {run.waiting_for ? `queued · ${run.waiting_for}` : run.status}
        </StatusChip>{" "}
        at {run.stage || "—"}
      </p>
      {run.error && (
        <p
          className={
            tone(run.status) === "alert" ? "failure-band" : "caution-band"
          }
        >
          {run.error}
        </p>
      )}
      <dl>
        <dt>Source</dt>
        <dd>{source.kind || "—"}</dd>
        <dt>Listening</dt>
        <dd>
          {source.audio_model?.deployment_id || source.model_id || "—"} ·{" "}
          {source.route_preset || "no route"}
        </dd>
        <dt>Window</dt>
        <dd>
          {source.start_seconds ?? 0} s
          {source.seconds != null && ` + ${source.seconds} s`}
        </dd>
        <dt>Retention</dt>
        <dd>{source.retention_mode || "—"}</dd>
        <dt>Record</dt>
        <dd>
          {run.record_id ? (
            <a
              className="mono"
              href={`/history?record=${encodeURIComponent(run.record_id)}`}
            >
              {run.record_id}
            </a>
          ) : (
            "none retained"
          )}
        </dd>
        <dt>Updated</dt>
        <dd>
          {run.updated_at ? new Date(run.updated_at).toLocaleString() : "—"}
        </dd>
      </dl>
      <section aria-label="Recorded stages">
        <h3>Recorded stages</h3>
        <RecordedStages run={run} />
      </section>
      <a href={`/history?execution=run:${encodeURIComponent(run.id)}`}>
        Open in History ↗
      </a>
      <details>
        <summary>Inspect the run's receipt</summary>
        <pre tabIndex={0}>{JSON.stringify(run, null, 2)}</pre>
      </details>
    </Inspector>
  );
}

type Resident = {
  owner: string;
  model: string;
  active: number;
  unloading: number;
  reserved_mib: number;
};
export function Reservations({
  value,
}: {
  value?: { models: Resident[]; budget_mib: number };
}) {
  if (!value || !Array.isArray(value.models) || !(value.budget_mib > 0))
    return <p className="meta">Model reservations unavailable.</p>;
  const used = value.models.reduce((n, m) => n + m.reserved_mib, 0);
  return (
    <div className="reservation-summary">
      <span>
        Managed models · {used.toLocaleString()} of{" "}
        {value.budget_mib.toLocaleString()} MiB reserved
      </span>
      <meter
        aria-label="Managed memory reserved"
        min={0}
        max={value.budget_mib}
        value={used}
      />
      {value.models.length > 0 && (
        <details>
          <summary>Resident models ({value.models.length})</summary>
          {value.models.map((m) => (
            <p key={m.owner + ":" + m.model}>
              {m.owner} · {m.model} ·{" "}
              {m.unloading ? "unloading" : m.active ? "active" : "idle"} ·{" "}
              {m.reserved_mib.toLocaleString()} MiB
            </p>
          ))}
          <small>
            Reservations cover managed deployments. Actual device use can
            differ.
          </small>
        </details>
      )}
    </div>
  );
}

export function MonitoringPanel() {
  const feed = useKhipuFeed();
  const [cachedData, setData] = useState<any>(null),
    [error, setError] = useState("");
  const [filter, setFilter] = useState("all"),
    [query, setQuery] = useState("");
  const [diagnoseOpen, setDiagnoseOpen] = useState(false);
  const diagnosticsRead = usePrivateRead<any>({
    key: "monitor-diagnostics",
    enabled: diagnoseOpen,
    poll: false,
    load: async (signal) => {
      const [diagnostics, capabilities] = await Promise.all([
        read("diagnostics", { signal, limit: 12 * 1024 * 1024 }),
        read("capabilities", { signal, limit: 12 * 1024 * 1024 }),
      ]);
      return { diagnostics, capabilities };
    },
  });
  const diagnostics = diagnosticsRead.value?.diagnostics;
  const capabilities = diagnosticsRead.value?.capabilities;
  const [selectedRun, setSelectedRun] = useState("");
  const checking = diagnosticsRead.loading;
  const [paused, setPaused] = useState(false),
    [transportBusy, setTransportBusy] = useState(false);
  const data = feed.data ? (paused ? cachedData : feed.data) : null;
  useEffect(() => {
    setData((previous: any) =>
      monitorSnapshot(previous, feed.data, paused, feed.error),
    );
    if (!paused || feed.error || feed.data?.disclosure?.state === "partial") {
      setError(feed.error);
    }
  }, [feed, paused]);
  useEffect(() => {
    if (!paused) return;
    const timer = setTimeout(
      () => {
        setData(null);
        setError(
          "The held private view expired. Resume to check current access.",
        );
      },
      Math.max(0, Math.min(PRIVATE_LEASE_MS, feed.expiresAt - Date.now())),
    );
    return () => clearTimeout(timer);
  }, [paused]);
  const entries = (data?.operations || []).filter(
    (entry: any) =>
      (filter === "all" || entry.status === filter) &&
      [entry.kind, entry.owner, entry.model, entry.reference, entry.error]
        .join(" ")
        .toLowerCase()
        .includes(query.toLowerCase()),
  );
  // Sections are unavailable only when the Monitor withheld them all or nothing (D-11).
  const partial = sectionsWithheld(data?.disclosure);
  const admission = data?.resource_admission;
  const transportState = data?.transport;

  async function transportAction(
    action: "pause" | "resume" | "stop" | "reconcile",
  ) {
    if (paused || !transportState || transportBusy) return;
    setTransportBusy(true);
    setError("");
    try {
      await transport(action, { body: {} });
      refreshKhipuFeed();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setTransportBusy(false);
    }
  }
  async function diagnose() {
    setDiagnoseOpen(true);
    if (diagnoseOpen) await diagnosticsRead.refresh().catch(() => {});
  }

  const runs: any[] = data?.runs || [];
  const liveRuns = runs.filter((run) => live(run.status));
  return (
    <Inspected
      inspector={
        selectedRun ? (
          <RunInspector
            id={selectedRun}
            run={runs.find((run) => run.id === selectedRun)}
            onClose={() => setSelectedRun("")}
          />
        ) : null
      }
    >
      <div className="monitoring-panel">
        {error && (
          <p role="alert" className="failure-band">
            {error}
          </p>
        )}
        <MonitorDisclosure value={data?.disclosure} />
        {!data && !error && <p role="status">Reading Khipu operations…</p>}
        <div className="monitor-grid">
          <section className="monitor-block" aria-labelledby="transport-title">
            <div className="section-heading band-heading">
              <h3 id="transport-title">Transport</h3>
              <StatusChip
                active={transportState?.admission === "running"}
                tone={
                  !transportState
                    ? "muted"
                    : transportState.admission === "running"
                      ? undefined
                      : "caution"
                }
              >
                {transportState?.mode?.replaceAll("_", " ") || "unavailable"}
              </StatusChip>
              <span className="band-heading-tools">
                <button
                  className="secondary"
                  onClick={() => setPaused((value) => !value)}
                  aria-pressed={paused}
                >
                  {paused ? "Resume live view" : "Freeze live view"}
                </button>
                <a
                  href="/api/owner/monitoring/state"
                  download="station-state.json"
                >
                  Download state JSON
                </a>
              </span>
            </div>
            <p>
              {transportState
                ? `${transportState.active} active · scheduler ${transportState.scheduler}`
                : "Transport state is unavailable."}
            </p>
            {paused && (
              <p role="status">
                Frozen view. Resume live updates to use transport controls.
              </p>
            )}
            {transportState?.queue && (
              <p className="meta">
                {transportState.queue.queued} queued ·{" "}
                {transportState.queue.dispatching} starting ·{" "}
                {transportState.queue.needs_review} need review
                {transportState.actions?.length
                  ? " · " + transportState.actions.length + " owner actions"
                  : ""}
              </p>
            )}
            {transportState?.scheduler_error && (
              <p role="alert">{transportState.scheduler_error}</p>
            )}
            <div className="monitoring-tools">
              <button
                disabled={
                  paused ||
                  transportBusy ||
                  !transportState ||
                  transportState.admission === "paused" ||
                  transportState.admission === "stopped"
                }
                onClick={() => void transportAction("pause")}
              >
                Pause all
              </button>
              <button
                disabled={
                  paused ||
                  transportBusy ||
                  !transportState ||
                  transportState.admission === "running"
                }
                onClick={() => void transportAction("resume")}
              >
                Resume
              </button>
              <button
                disabled={paused || transportBusy || !transportState}
                onClick={() => void transportAction("stop")}
              >
                Stop all
              </button>
              {!!transportState?.actions?.length && (
                <button
                  disabled={paused || transportBusy}
                  onClick={() => void transportAction("reconcile")}
                >
                  Reconcile owner actions
                </button>
              )}
            </div>
            <StatusChip
              active={!!admission && !admission.busy}
              tone={admission ? undefined : "muted"}
            >
              {admission
                ? admission.busy
                  ? `Heavy worker · ${admission.holder?.owner || "worker"} active`
                  : "Heavy worker available"
                : "Worker status unavailable"}
            </StatusChip>
            {admission?.busy && admission.holder?.capability && (
              <span className="meta"> · {admission.holder.capability}</span>
            )}
            <Reservations value={admission?.residency} />
          </section>

          <section
            className="monitor-block"
            id="agenda"
            aria-labelledby="unresolved-title"
          >
            <div className="section-heading">
              <h3 id="unresolved-title">Unresolved work</h3>
              <StatusChip active={false}>
                {(transportState?.unresolved_occurrences?.length || 0) +
                  (transportState?.actions?.length || 0)}
              </StatusChip>
            </div>
            {(transportState?.unresolved_occurrences || []).map(
              (receipt: any) => (
                <div
                  key={`${receipt.entry_id}:${receipt.scheduled_utc}`}
                  className="monitor-receipt"
                >
                  <p>
                    {new Date(receipt.scheduled_utc * 1000).toLocaleString()} ·{" "}
                    {receipt.target} · {receipt.status.replaceAll("_", " ")}
                    {receipt.error && ` · ${receipt.error}`}
                  </p>
                  {receipt.status === "needs_review" && (
                    <ReviewResolution
                      path={`occurrences/${receipt.entry_id}/${receipt.scheduled_utc}/review`}
                      done={refreshKhipuFeed}
                    />
                  )}
                </div>
              ),
            )}
            {(transportState?.actions || []).map((action: any) => (
              <div key={action.id} className="monitor-receipt">
                <p>
                  <span className="mono break">{action.id}</span> ·{" "}
                  {action.owner} · {action.status.replaceAll("_", " ")}
                </p>
                {String(action.path || "").startsWith("queue/") && (
                  <p>
                    A queued listening whose start is not known to have
                    happened. It is never started again. Look for its run in
                    History, then record how you checked; Resume opens admission
                    again.
                  </p>
                )}
                {action.status === "needs_review" && (
                  <ReviewResolution
                    path={`actions/${action.id}/review`}
                    done={refreshKhipuFeed}
                  />
                )}
              </div>
            ))}
            {!transportState?.unresolved_occurrences?.length &&
              !transportState?.actions?.length && (
                <p>
                  No occurrence or owner action requires review in this window.
                </p>
              )}
            <a href="/history">Inspect occurrence history ↗</a>
          </section>

          {transportState && (
            <QueuePanel
              revision={transportState.queue?.revision}
              paused={paused}
            />
          )}

          <section
            className="monitor-block monitor-wide"
            aria-labelledby="runs-title"
          >
            <h3 id="runs-title">Runs</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Source / run</th>
                    <th>Status</th>
                    <th>Stage</th>
                    <th>Record</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.slice(0, 30).map((run: any) => (
                    <tr key={run.id} data-selected={run.id === selectedRun}>
                      <td>
                        <SelectRow
                          selected={run.id === selectedRun}
                          onSelect={() =>
                            setSelectedRun(run.id === selectedRun ? "" : run.id)
                          }
                        >
                          {run.source?.label || run.id}
                        </SelectRow>
                        <small className="mono break">{run.id}</small>
                      </td>
                      <td>
                        <StatusChip
                          active={live(run.status)}
                          tone={tone(run.status)}
                        >
                          {run.waiting_for
                            ? `queued · ${run.waiting_for}`
                            : run.status}
                        </StatusChip>
                      </td>
                      <td className="stage-cell">{run.stage || "—"}</td>
                      <td>
                        {run.record_id ? (
                          <a
                            className="mono break"
                            href={`/history?record=${encodeURIComponent(run.record_id)}`}
                          >
                            {run.record_id}
                          </a>
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!runs.length && <p>No runs in the monitoring window.</p>}
            </div>
            {runs.length > 0 && (
              <small className="source-detail">
                Select a run to read its recorded stages and receipt.
              </small>
            )}
          </section>

          <section
            className="monitor-block monitor-wide"
            aria-labelledby="stage-title"
          >
            <h3 id="stage-title">Run stages</h3>
            {liveRuns.length ? (
              <div className="monitor-stage-list">
                {liveRuns.map((run: any) => (
                  <article key={run.id}>
                    <div className="section-heading">
                      <SelectRow
                        selected={run.id === selectedRun}
                        onSelect={() => setSelectedRun(run.id)}
                      >
                        {run.source?.label || run.id}
                      </SelectRow>
                      <StatusChip active tone={tone(run.status)}>
                        {run.waiting_for
                          ? `queued · ${run.waiting_for}`
                          : run.status}
                      </StatusChip>
                    </div>
                    <RecordedStages run={run} />
                  </article>
                ))}
              </div>
            ) : (
              <p>
                No run is in progress. A finished run's stages are in its
                inspector.
              </p>
            )}
          </section>

          <section
            className="monitor-block monitor-wide"
            aria-labelledby="swarm-operations-title"
          >
            <h3 id="swarm-operations-title" className="monitor-sr-only">
              Swarm operations
            </h3>
            <SwarmMonitor
              swarms={data?.swarms || []}
              onChange={refreshKhipuFeed}
            />
            <h4>Recorded influence</h4>
            {(data?.recorded_influences || []).length ? (
              <ul>
                {data.recorded_influences.map((influence: any) => (
                  <li
                    key={`${influence.swarm_id}:${influence.source_run_id}:${influence.target_run_id}`}
                  >
                    <a
                      href={`/history?execution=run:${encodeURIComponent(influence.source_run_id)}`}
                    >
                      {influence.source_run_id}
                    </a>{" "}
                    →{" "}
                    <a
                      href={`/history?execution=run:${encodeURIComponent(influence.target_run_id)}`}
                    >
                      {influence.target_run_id}
                    </a>{" "}
                    · {influence.reason}
                  </li>
                ))}
              </ul>
            ) : (
              <p>
                {partial
                  ? "Influence evidence is unavailable under current disclosure checks."
                  : "No recorded influence receipt in the monitoring window."}
              </p>
            )}
          </section>

          <section
            className="monitor-block monitor-wide"
            aria-labelledby="modulation-title"
          >
            <h3 id="modulation-title">Modulation</h3>
            {!Object.keys(data?.modulation || {}).length ? (
              <p>
                {partial
                  ? "Modulation evidence is unavailable under current disclosure checks."
                  : "No modulated program is active."}
              </p>
            ) : (
              Object.entries(data.modulation).map(([identifier, raw]) => {
                const engine = raw as any;
                return (
                  <div className="table-wrap" key={identifier}>
                    <table>
                      <thead>
                        <tr>
                          <th>Source</th>
                          <th>Value</th>
                          <th>Basis</th>
                          <th>Last applied</th>
                          <th>Refused</th>
                        </tr>
                      </thead>
                      <tbody>
                        {engine.samples.map((sample: any, index: number) => (
                          <tr key={sample.source_id}>
                            <td>
                              {sample.source_id}
                              {sample.stale ? " · stale" : ""}
                            </td>
                            <td className="mono">{sample.value.toFixed(2)}</td>
                            <td>{sample.basis}</td>
                            {index === 0 && (
                              <>
                                <td rowSpan={engine.samples.length || 1}>
                                  {engine.applied.length
                                    ? engine.applied
                                        .map(
                                          (change: any) =>
                                            `${change.destination}: ${JSON.stringify(change.from)} → ${JSON.stringify(change.to)}`,
                                        )
                                        .join("; ")
                                    : "—"}
                                </td>
                                <td rowSpan={engine.samples.length || 1}>
                                  {engine.skipped.length
                                    ? engine.skipped
                                        .map(
                                          (skip: any) =>
                                            `${skip.destination}: ${skip.reason}`,
                                        )
                                        .join("; ")
                                    : "—"}
                                </td>
                              </>
                            )}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                );
              })
            )}
          </section>

          <section
            className="monitor-block monitor-wide"
            aria-labelledby="log-title"
          >
            <h3 id="log-title">Operational log</h3>
            <div className="history-toolbar">
              <label>
                Log status
                <select
                  value={filter}
                  onChange={(event) => setFilter(event.target.value)}
                >
                  <option value="all">All operations</option>
                  <option value="running">Running</option>
                  <option value="failed">Errors</option>
                  <option value="complete">Completed</option>
                </select>
              </label>
              <label>
                Find an operation
                <input
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Owner, model, reference…"
                />
              </label>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Operation</th>
                    <th>Owner / model</th>
                    <th>Status</th>
                    <th>Latency</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map((entry: any) => (
                    <tr key={entry.id}>
                      <td>
                        {typeof entry.created_at === "string" &&
                        Number.isFinite(Date.parse(entry.created_at))
                          ? new Date(entry.created_at).toLocaleTimeString()
                          : "Unavailable"}
                      </td>
                      <td>
                        {entry.kind}
                        {entry.reference ? (
                          <small> · {entry.reference}</small>
                        ) : null}
                      </td>
                      <td>
                        {entry.owner} {entry.model || ""}
                      </td>
                      <td>{entry.status}</td>
                      <td>
                        {entry.latency_ms == null
                          ? "in progress"
                          : `${(entry.latency_ms / 1000).toFixed(2)}s`}
                      </td>
                      <td>
                        <OperationReceiptDetails entry={entry} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!entries.length && <p>No matching operations recorded.</p>}
            </div>
          </section>

          <section className="monitor-block" aria-labelledby="activity-title">
            <h3 id="activity-title">Model activity</h3>
            {!paused && <HarnessHistory />}
            <div className="monitoring-metrics">
              <div>
                <small>Active runs / paths</small>
                <strong>
                  {partial
                    ? "Unavailable (partial Monitor)"
                    : [...(data?.runs || []), ...(data?.paths || [])].filter(
                        (value: any) => live(value.status),
                      ).length}
                </strong>
              </div>
              <div>
                <small>Recorded errors</small>
                <strong>
                  {
                    (data?.operations || []).filter(
                      (value: any) => value.status === "failed",
                    ).length
                  }
                </strong>
              </div>
              <div>
                <small>Reported input / output tokens</small>
                <strong>
                  {data?.usage?.input_tokens ?? "—"} /{" "}
                  {data?.usage?.output_tokens ?? "—"}
                </strong>
              </div>
              <div>
                <small>Billing cost</small>
                <strong>Not reported</strong>
              </div>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Attention event</th>
                    <th>Provider / model</th>
                    <th>Basis</th>
                    <th>Latency</th>
                    <th>Usage</th>
                  </tr>
                </thead>
                <tbody>
                  {(data?.model_activity || []).map((activity: any) => (
                    <tr key={activity.id}>
                      <td className="mono break">{activity.id}</td>
                      <td>
                        {activity.harness_id && (
                          <small>
                            {harnessName(activity.harness_id)} ·{" "}
                            {activity.status}
                          </small>
                        )}
                        {activity.provider} · {activity.model || "no model"}
                        {activity.harness_id && activity.record_id && (
                          <a
                            href={
                              "/history?record=" +
                              encodeURIComponent(activity.record_id)
                            }
                          >
                            Open record
                          </a>
                        )}
                      </td>
                      <td>{activity.basis}</td>
                      <td>{activity.latency_ms ?? "—"} ms</td>
                      <td>
                        {activity.usage
                          ? JSON.stringify(activity.usage)
                          : "not reported"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!data?.model_activity?.length && (
                <p>
                  {partial
                    ? "Model activity evidence is unavailable under current disclosure checks."
                    : "No model activity in this window."}
                </p>
              )}
            </div>
          </section>

          <section className="monitor-block" aria-labelledby="probes-title">
            <div className="section-heading">
              <h3 id="probes-title">Local service probes</h3>
              <button onClick={() => void diagnose()} disabled={checking}>
                {checking ? "Checking…" : "Check local services"}
              </button>
            </div>
            {diagnosticsRead.error && (
              <p role="alert">{diagnosticsRead.error.message}</p>
            )}
            {!diagnostics && !capabilities && (
              <p>
                Checks run only when requested. They do not load models or
                submit provider work.
              </p>
            )}
            {diagnostics?.probes.map((probe: any) => (
              <p key={probe.owner}>
                <strong>{probe.owner}</strong> · {probe.status} ·{" "}
                {probe.latency_ms} ms
                {probe.error && <span> · {probe.error}</span>}
              </p>
            ))}
            {capabilities?.owners?.map((owner: any) => (
              <p key={owner.owner}>
                <strong>{owner.owner}</strong> ·{" "}
                {owner.status === "available"
                  ? `${owner.catalog.deployments.length} catalog deployments`
                  : `unavailable · ${owner.error || "no validated response"}`}
              </p>
            ))}
          </section>

          <div className="monitor-block monitor-wide">
            <MonitoringEvidence />
          </div>
        </div>
        {data && (
          <Help summary="About Monitor">
            <p>
              Monitor reads operational summaries and retained errors without
              launching model work. Its shared feed refreshes every two seconds
              during active work and every ten seconds while idle, and stops
              while hidden. Service checks and capture status are separate
              bounded reads. {data.usage?.cost_status ?? "Cost unavailable."}{" "}
              {data.retention}
            </p>
          </Help>
        )}
      </div>
    </Inspected>
  );
}

function OperationReceiptDetails({ entry }: { entry: any }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>{entry.error ? "Inspect error" : "Receipt"}</summary>
      {open && <pre>{JSON.stringify(entry, null, 2)}</pre>}
    </details>
  );
}
