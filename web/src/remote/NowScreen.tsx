import { AgendaAndCosts, SteerProgram } from "./RemoteSteer";
import {
  count,
  stopProgram,
  stopRun,
  transportAction,
  transportText,
  type Brief,
} from "./remoteApi";
import {
  Confirmed,
  keptSaid,
  LiveProgramLine,
  LiveRunLine,
  Notice,
  useAction,
  type KeptCount,
  type Tab,
} from "./remoteShared";

export function NowScreen({
  brief,
  refresh,
  open,
  kept = null,
}: {
  brief: Brief;
  refresh: () => void;
  open: (tab: Tab, run?: string) => void;
  /** Takes this phone kept, and what the resend on opening did with them. */
  kept?: KeptCount | null;
}) {
  const action = useAction();
  const live = brief.running.length > 0 || brief.program !== null;
  const mode = brief.transport.mode;
  const held = mode !== "running";
  const tone =
    brief.transport.needs_review || brief.transport.scheduler_error
      ? "bad"
      : held
        ? "warn"
        : "ok";
  return (
    <section aria-labelledby="remote-now" className="remote-screen">
      <h1 id="remote-now" className="remote-title">
        Now
      </h1>
      <p className="remote-state" data-tone={tone}>
        <span className="remote-dot" aria-hidden="true" />
        {transportText(brief)}
      </p>
      {kept && keptSaid(kept) && (
        <Notice tone={kept.sent || kept.refused ? "bad" : undefined}>
          {keptSaid(kept)}
          {kept.unsent || kept.sent || kept.refused ? " Open Send." : ""}
        </Notice>
      )}
      {brief.transport.needs_review && (
        <a className="remote-button" href="/monitor">
          Review in Monitor
        </a>
      )}
      {brief.running.map((run) => (
        <article key={run.id} className="remote-card">
          <h2 className="remote-card-title">{run.label || run.id}</h2>
          <p className="remote-line">
            <LiveRunLine run={run} live />
          </p>
          {run.queue_item && <p className="remote-meta">From the queue</p>}
          <div className="remote-actions">
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              onClick={() => open("runs", run.id)}
            >
              Open
            </button>
            {!run.program_id && (
              <Confirmed
                label="Stop run"
                confirm="Stop this run"
                tone="bad"
                disabled={action.busy || run.status === "stopping"}
                onConfirm={() =>
                  void action.run(() => stopRun(run.id), refresh)
                }
              />
            )}
          </div>
        </article>
      ))}
      {brief.program && (
        <article key={brief.program.id} className="remote-card">
          <h2 className="remote-card-title">
            {brief.program.name || brief.program.kind || "Program"}
          </h2>
          <p className="remote-line">
            <LiveProgramLine program={brief.program} />
          </p>
          <div className="remote-actions">
            <Confirmed
              label="Stop program"
              confirm="Stop this program"
              tone="bad"
              disabled={action.busy}
              onConfirm={() =>
                void action.run(() => stopProgram(brief.program!.id), refresh)
              }
            />
          </div>
          <SteerProgram
            key={brief.program.id}
            program={brief.program}
            refresh={refresh}
          />
        </article>
      )}
      {!live && <p className="remote-line">Nothing is listening now.</p>}
      <h2 className="remote-subtitle">Transport</h2>
      <div className="remote-actions">
        {mode === "running" ? (
          <button
            type="button"
            className="remote-button"
            disabled={action.busy}
            onClick={() =>
              void action.run(() => transportAction("pause"), refresh)
            }
          >
            Pause
          </button>
        ) : (
          <button
            type="button"
            className="remote-button"
            disabled={action.busy || brief.transport.needs_review}
            onClick={() =>
              void action.run(() => transportAction("resume"), refresh)
            }
          >
            Resume
          </button>
        )}
        {mode !== "stopped" && (
          <Confirmed
            key={JSON.stringify([
              mode,
              brief.transport.needs_review,
              brief.program?.id,
              brief.running.map((r) => r.id),
              brief.queue.revision,
            ])}
            label="Stop transport"
            confirm="Stop admission"
            tone="bad"
            disabled={action.busy}
            onConfirm={() =>
              void action.run(() => transportAction("stop"), refresh)
            }
          />
        )}
      </div>
      {action.error && <Notice tone="bad">{action.error}</Notice>}
      <h2 className="remote-subtitle">Waiting</h2>
      <p className="remote-line">
        {brief.queue.queued
          ? `${brief.queue.queued} in the queue${held ? ", held by the transport" : ""}`
          : "The queue is empty"}
        {brief.queue.needs_review
          ? ` · ${brief.queue.needs_review} to review`
          : ""}
        {brief.arrivals.available && brief.arrivals.unheard
          ? ` · ${count(brief.arrivals.unheard, "arrival")} not heard`
          : ""}
      </p>
      {brief.queue.next.length > 0 && (
        <ol className="remote-list">
          {brief.queue.next.map((item) => (
            <li key={item.id}>
              {item.label || item.preset || item.kind}
              {item.passes && item.passes > 1
                ? ` · ${item.passes} windows`
                : ""}
            </li>
          ))}
        </ol>
      )}
      <div className="remote-actions">
        <button
          type="button"
          className="remote-button"
          data-kind="quiet"
          onClick={() => open("line")}
        >
          Queue and arrivals
        </button>
      </div>
      <AgendaAndCosts />
    </section>
  );
}
