import type { Timeline } from "../contracts/types.ts";
import { compose } from "./composition.ts";

const List = ({
  rows,
  empty = "none recorded",
}: {
  rows: [string, number][];
  empty?: string;
}) =>
  rows.length ? (
    <>{rows.map(([name, count]) => `${name} ×${count}`).join(" · ")}</>
  ) : (
    <span className="muted">{empty}</span>
  );

export function CompositionPanel({
  timeline,
  open = true,
  summary = "What this trace was made of",
}: {
  timeline: Timeline;
  /** Whether the drawer starts open. An embedding may start it closed. */
  open?: boolean;
  /** The drawer's title. An embedding may name it for its own readers. */
  summary?: string;
}) {
  const value = compose(timeline.events);
  const c = value.counts;
  return (
    <details className="composition" open={open}>
      <summary>{summary}</summary>
      <dl>
        <dt>Session</dt>
        <dd>
          {timeline.session.kind} ·{" "}
          {timeline.session.status ?? "status not stated"} ·{" "}
          {timeline.lanes.length} lane{timeline.lanes.length === 1 ? "" : "s"}
        </dd>
        <dt>Sources</dt>
        <dd>
          <List rows={value.sources} />
        </dd>
        <dt>Routes</dt>
        <dd>
          <List rows={value.routes} />
        </dd>
        <dt>Listening modes</dt>
        <dd>
          <List rows={value.modes} />
        </dd>
        <dt>Retention</dt>
        <dd>
          <List rows={value.retention} />
        </dd>
        <dt>Deployments that acted</dt>
        <dd>
          {value.deployments.length ? (
            <ul>
              {value.deployments.map((d) => (
                <li key={`${d.role}|${d.provider}|${d.model}`}>
                  {d.role}:{" "}
                  {[d.provider, d.model].filter(Boolean).join(" / ") ||
                    "not named"}{" "}
                  ×{d.count}
                </li>
              ))}
            </ul>
          ) : (
            <span className="muted">no deployment named by these receipts</span>
          )}
        </dd>
        {value.programs.length > 0 && (
          <>
            <dt>Programs</dt>
            <dd>
              <ul>
                {value.programs.map((p, index) => (
                  <li key={index}>
                    {[
                      p.kind,
                      p.role && `role ${p.role}`,
                      p.cycles !== undefined && `${p.cycles} cycles planned`,
                      p.steps !== undefined && `${p.steps} steps`,
                      p.generation !== undefined &&
                        (p.generation ? "generation allowed" : "no generation"),
                      p.modulated && "modulated",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </li>
                ))}
              </ul>
            </dd>
          </>
        )}
        {value.modulation.length > 0 && (
          <>
            <dt>Modulated options</dt>
            <dd>
              <List rows={value.modulation} />
            </dd>
          </>
        )}
        <dt>Counts</dt>
        <dd>
          {c.runs} runs · {c.passes} model passes · {c.accounts} accounts ·{" "}
          {c.reuses} reused analyses · {c.relistens} re-listens · {c.decisions}{" "}
          decisions · {c.routed} routing receipts · {c.renders} renders ·{" "}
          {c.records} memories · {c.failures} failures · {c.stopped} stopped
        </dd>
      </dl>
      <p className="note">
        Counted from this timeline's events. A count is of events, not findings;
        a reused analysis is one analysis, not independent corroboration.
      </p>
    </details>
  );
}
