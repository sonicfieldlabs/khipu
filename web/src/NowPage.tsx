import { useState } from "react";
import { usePrivateRead } from "./usePrivateRead";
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
  type Line,
  type SessionView,
} from "./listen";
import { PageHead } from "./ui";

/** Publish line, session and brief together. A mismatched reply invalidates the entire view. */
export async function readNow(signal: AbortSignal, includeBrief = true) {
  if (document.visibilityState === "hidden")
    throw new DOMException("Hidden", "AbortError");
  const line = await readLine(signal);
  if (line.current?.kind !== "session")
    return { line, session: null, brief: null };
  const id = line.current.id;
  const [session, brief] = await Promise.all([
    readSession(id, signal),
    includeBrief ? readBrief(id, signal) : null,
  ]);
  if (
    session.id !== id ||
    (line.current.state && line.current.state !== session.state) ||
    (includeBrief &&
      (brief?.session !== id ||
        brief.state !== session.state ||
        brief.heard?.windows !== session.windows ||
        brief.heard?.sounds !== session.sounds))
  )
    throw new Error("The session changed. Checking the line again…");
  return { line, session, brief };
}

export function useNow(every = 3000, includeBrief = true) {
  const read = usePrivateRead({
    key: includeBrief ? "line-brief" : "line-current",
    interval: every,
    load: (signal) => readNow(signal, includeBrief),
  });
  return {
    line: read.value?.line ?? null,
    session: read.value?.session ?? null,
    brief: read.value?.brief ?? null,
    error: read.error?.message ?? "",
    refresh: () => {
      void read.revalidate();
    },
  };
}

export function LineFailure({
  message,
  retry,
}: {
  message: string;
  retry: () => void;
}) {
  return (
    <div className="line-failure">
      <p role="alert">{message}</p>
      <button type="button" onClick={retry}>
        Check the line again
      </button>
    </div>
  );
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
  const current = line.current;
  // Tear down open confirmations and pending feedback with their exact target.
  const key = JSON.stringify([
    current?.kind,
    current?.id,
    current?.kind === "session" && [
      current.run,
      current.current?.window,
      current.state,
    ],
  ]);
  return (
    <ListeningTarget
      key={key}
      {...{ line, session, onChanged, sessionsHref }}
    />
  );
}

function ListeningTarget({
  line,
  session,
  onChanged,
  sessionsHref,
}: Parameters<typeof Listening>[0]) {
  const [asking, setAsking] = useState<"skip" | "stop" | null>(null);
  const [pending, setPending] = useState(false);
  const [said, setSaid] = useState("");
  const current = line.current;
  const run =
    current?.kind === "session"
      ? current.run
      : current?.kind === "run"
        ? current.id
        : null;
  const sessionId = current?.kind === "session" ? current.id : undefined;
  async function act(what: "skip" | "stop") {
    if (pending) return;
    setAsking(null);
    setPending(true);
    setSaid("");
    try {
      if (what === "skip" && run) await skipThisAudio(run, sessionId);
      else if (what === "stop" && sessionId) await stopSession(sessionId);
      else return;
      setSaid(
        what === "skip"
          ? "Skip requested. Checking the line…"
          : "The session stops at its next boundary.",
      );
      onChanged();
    } catch (e) {
      setSaid((e as Error).message);
    } finally {
      setPending(false);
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
          <button
            type="button"
            disabled={pending || !run}
            onClick={() => setAsking("skip")}
          >
            Skip this audio
          </button>
        ) : (
          <a href="/monitor">Manage program in Monitor</a>
        )}
        {session && session.id === sessionId && (
          <button
            type="button"
            disabled={pending}
            onClick={() => setAsking("stop")}
          >
            Stop session
          </button>
        )}
      </div>
      {pending && <p role="status">Waiting for the owner…</p>}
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
  const previous = usePrivateRead({
    key: "last-ended-session",
    enabled: !!line && !line.current,
    interval: 20000,
    load: readSessions,
  });
  const last = previous.value?.find((s) => s.state === "ended");
  const lastMove = brief?.moves[brief.moves.length - 1];
  return (
    <main id="main" className="now-page">
      <PageHead
        title="Now"
        sub={
          line
            ? `transport ${line.transport}${session ? ` · ${session.id.slice(0, 12)} · ${session.order.timing.form}${session.order.recursion?.enabled ? " · recursion on" : ""}` : ""}`
            : error
              ? "line unavailable"
              : "reading the line…"
        }
      />
      {error && <LineFailure message={error} retry={refresh} />}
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
            ) : previous.error ? (
              <p role="alert">
                Last session unavailable. {previous.error.message}
              </p>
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
