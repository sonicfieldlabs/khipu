import { useCallback, useEffect, useState } from "react";
import { readSessions, type SessionView } from "./listen";
import { SessionDecisions } from "./SessionDecisions";
import { SessionOrderForm } from "./SessionOrderForm";
import { PageHead } from "./ui";

const stateText = (s: SessionView) =>
  s.state === "ended"
    ? `ended · ${s.end_reason ?? s.end ?? ""}`
    : s.state === "listening"
      ? "listening"
      : s.state;

/** Sessions (DESIGN.md §13.4): the form, the direction line, the saved ones, and the recent. */
export default function SessionsPage({
  workspace,
}: {
  workspace?: string | null;
}) {
  const [sessions, setSessions] = useState<SessionView[] | null>(null);
  const [error, setError] = useState("");
  const refresh = useCallback(() => {
    readSessions()
      .then((value) => {
        setSessions(value);
        setError("");
      })
      .catch((e) => setError((e as Error).message));
  }, []);
  useEffect(refresh, [refresh]);
  return (
    <main id="main" className="sessions-page">
      <PageHead
        title="Sessions"
        sub="stations · pools · the computer's input, for a time, so many sounds, or until stopped"
      />
      <section className="now-band" aria-labelledby="sessions-order">
        <h2 id="sessions-order" className="micro-label">
          Order a session
        </h2>
        <SessionOrderForm workspace={workspace} onPlaced={refresh} />
      </section>
      <section className="now-band" aria-labelledby="sessions-recent">
        <h2 id="sessions-recent" className="micro-label">
          Recent sessions
        </h2>
        {error && <p role="alert">{error}</p>}
        {sessions && sessions.length === 0 && (
          <p className="meta">No session yet.</p>
        )}
        {sessions && sessions.length > 0 && (
          <ul className="session-list">
            {sessions.map((s) => (
              <li key={s.id}>
                <span className="line-label">{s.title}</span>
                <span className="meta">
                  {stateText(s)} · {s.sounds} sounds · {s.windows} windows
                  {s.failed ? ` · ${s.failed} failed` : ""}
                  {s.origin?.agent
                    ? ` · ordered by ${s.origin.agent.replace(/^agent:/, "")}`
                    : ""}
                  {s.order.relay === "private" ? " · private" : ""}
                  {s.report ? " · reported" : ""}
                </span>
                <span className="mono meta">{s.id.slice(0, 12)}</span>
                {s.order.recursion?.enabled && (
                  <details className="session-decisions-toggle">
                    <summary>Decisions</summary>
                    <SessionDecisions session={s.id} />
                  </details>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
