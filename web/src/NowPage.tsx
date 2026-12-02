import { useCallback, useEffect, useState } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import { LineList } from "./LineList";
import {
  orderSummary,
  readBrief,
  readLine,
  readSession,
  readSessions,
  skipThisAudio,
  sourceText,
  stopSession,
  type Brief,
  type Line,
  type SessionView,
} from "./listen";
import { PageHead } from "./ui";

/** Reads the line, and the running session with its brief, every few seconds. */
export function useNow(every = 3000) {
  const [line, setLine] = useState<Line | null>(null);
  const [session, setSession] = useState<SessionView | null>(null);
  const [brief, setBrief] = useState<Brief | null>(null);
  const [error, setError] = useState("");
  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const value = await readLine(signal);
      if (signal?.aborted) return;
      setLine(value);
      setError("");
      if (value.current?.kind === "session") {
        const [s, b] = await Promise.all([
          readSession(value.current.id, signal),
          readBrief(value.current.id, signal),
        ]);
        if (signal?.aborted) return;
        setSession(s);
        setBrief(b);
      } else {
        setSession(null);
        setBrief(null);
      }
    } catch (e) {
      if (!signal?.aborted) setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    let closed = false;
    let active: AbortController | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      clearTimeout(timer);
      if (!closed && document.visibilityState !== "hidden")
        timer = setTimeout(read, every);
    };
    const read = () => {
      clearTimeout(timer);
      if (closed || document.visibilityState === "hidden") return;
      active?.abort();
      const controller = new AbortController();
      active = controller;
      void refresh(controller.signal).finally(() => {
        if (active === controller) active = null;
        schedule();
      });
    };
    read();
    document.addEventListener("visibilitychange", read);
    return () => {
      closed = true;
      clearTimeout(timer);
      active?.abort();
      document.removeEventListener("visibilitychange", read);
    };
  }, [refresh, every]);
  return { line, session, brief, error, refresh: () => void refresh() };
}

/** What is heard now, with "Skip this audio" and "Stop session" (DESIGN.md §13.5). */
export function Listening({
  line,
  session,
  onChanged,
  sessionsHref = "/sessions",
}: {
  line: Line;
  session: SessionView | null;
  onChanged: () => void;
  sessionsHref?: string;
}) {
  const [asking, setAsking] = useState<"skip" | "stop" | null>(null);
  const [said, setSaid] = useState("");
  const current = line.current;
  async function act(what: "skip" | "stop") {
    setAsking(null);
    try {
      if (what === "skip") await skipThisAudio();
      else if (session) await stopSession(session.id);
      setSaid(
        what === "skip"
          ? "Skipped: the next sound starts."
          : "The session stops at its next boundary.",
      );
      onChanged();
    } catch (e) {
      setSaid((e as Error).message);
    }
  }
  if (!current)
    return (
      <p className="meta">
        Nothing is heard now. <a href={sessionsHref}>Order a session</a>, or put
        a sound in the line.
      </p>
    );
  const label =
    current.kind === "session"
      ? (current.current?.label ?? current.title)
      : current.kind === "run"
        ? (current.label ?? "A listening")
        : `A program, step ${current.step ?? "?"}`;
  return (
    <div className="now-listening">
      <p className="now-what">{label}</p>
      <p className="meta">
        {current.kind === "session"
          ? [
              current.current?.source ? sourceText(current.current.source) : "",
              current.current?.window
                ? `window ${current.current.window}${current.current.of ? ` of ${current.current.of}` : ""}`
                : "",
              current.background ? "in the background" : "",
              current.yielding ? "giving way at its next boundary" : "",
            ]
              .filter(Boolean)
              .join(" · ") || current.title
          : current.kind === "run"
            ? `a listening · ${current.stage ?? "starting"}`
            : "a program"}
      </p>
      <div className="now-actions">
        {current.kind !== "program" ? (
          <button type="button" onClick={() => setAsking("skip")}>
            Skip this audio
          </button>
        ) : (
          <a href="/monitor">Manage program in Monitor</a>
        )}
        {session && (
          <button type="button" onClick={() => setAsking("stop")}>
            Stop session
          </button>
        )}
      </div>
      {said && <p role="status">{said}</p>}
      {asking && (
        <ConfirmDialog
          title={asking === "skip" ? "Skip this audio?" : "Stop the session?"}
          confirm={asking === "skip" ? "Skip" : "Stop"}
          onCancel={() => setAsking(null)}
          onConfirm={() => void act(asking)}
        >
          <p>
            {asking === "skip"
              ? current.kind === "session"
                ? "The window being heard ends now; the session goes on with the next sound."
                : "The listening ends now; the line moves on."
              : "It stops at its next boundary, never inside a window, and says so."}
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}

export default function NowPage() {
  const { line, session, brief, error, refresh } = useNow();
  const [last, setLast] = useState<SessionView | null>(null);
  const idle = !!line && !line.current;
  useEffect(() => {
    if (!idle) return;
    const controller = new AbortController();
    readSessions(controller.signal)
      .then((all) => {
        if (!controller.signal.aborted)
          setLast(all.find((s) => s.state === "ended") ?? null);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [idle]);
  const lastMove = brief?.moves[brief.moves.length - 1];
  return (
    <main id="main" className="now-page">
      <PageHead
        title="Now"
        sub={
          line
            ? `transport ${line.transport}${session ? ` · ${session.id.slice(0, 12)} · ${session.order.timing.form}${session.order.recursion?.enabled ? " · recursion on" : ""}` : ""}`
            : "reading the line…"
        }
      />
      {error && <p role="alert">{error}</p>}
      {line && (
        <>
          <section className="now-band" aria-labelledby="now-listening">
            <h2 id="now-listening" className="micro-label">
              Listening
            </h2>
            <Listening line={line} session={session} onChanged={refresh} />
          </section>
          <section className="now-band" aria-labelledby="now-next">
            <h2 id="now-next" className="micro-label">
              Next in the line
            </h2>
            <LineList line={line} limit={5} onChanged={refresh} />
          </section>
          <section className="now-band" aria-labelledby="now-session">
            <h2 id="now-session" className="micro-label">
              The session
            </h2>
            {session && brief ? (
              <dl className="settings-facts">
                {orderSummary(session.order)
                  .slice(0, 2)
                  .map(([term, value]) => (
                    <div key={term}>
                      <dt>{term}</dt>
                      <dd>{value}</dd>
                    </div>
                  ))}
                <div>
                  <dt>Heard</dt>
                  <dd>
                    {brief.heard.sounds} sounds · {brief.heard.windows} windows
                    · {Math.round(brief.elapsed_seconds / 60)} min
                  </dd>
                </div>
                {lastMove && (
                  <div>
                    <dt>Last move</dt>
                    <dd>
                      {sourceText(lastMove.source)} · {lastMove.status ?? ""}
                    </dd>
                  </div>
                )}
              </dl>
            ) : last ? (
              <p className="meta">
                No session runs. The last one, “{last.title}”, ended:{" "}
                {last.end_reason ?? last.end}. <a href="/sessions">Sessions</a>
              </p>
            ) : (
              <p className="meta">
                No session runs. <a href="/sessions">Order one</a>.
              </p>
            )}
          </section>
        </>
      )}
    </main>
  );
}
