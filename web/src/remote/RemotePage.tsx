import { useEffect, useState, type ReactNode } from "react";
import { readQueue } from "../listeningQueue";
import { SessionOrderForm } from "../SessionOrderForm";
import { usePrivateRead } from "../usePrivateRead";
import { NowScreen } from "./NowScreen";
import { QueueScreen, RemoteListening } from "./QueueScreen";
import { briefInterval, readBrief, transportText } from "./remoteApi";
import {
  Notice,
  routeFromHash,
  sendKept,
  TABS,
  useRemoteHead,
  type KeptCount,
  type Tab,
} from "./remoteShared";
import { RunsScreen } from "./RunsScreen";
import { SendScreen } from "./SendScreen";

export {
  keptSaid,
  programLine,
  programStep,
  routeFromHash,
  sendKept,
  spanWindow,
  type KeptCount,
} from "./remoteShared";
export { NowScreen } from "./NowScreen";
export { RunsScreen } from "./RunsScreen";

/**
 * Khipu Remote: a view of this same Khipu for the hand. It loads no model and decides nothing
 * the desk cannot; every order passes the workspace generation, transport admission and the
 * operation policy, as the desk's do.
 */
export default function RemotePage({
  workspace,
  connected = true,
  playback = null,
}: {
  workspace?: string;
  connected?: boolean;
  /** Khipu's playback session control, which the app holds. */
  playback?: ReactNode;
}) {
  useRemoteHead();
  const [{ tab, run }, setRoute] = useState(() => routeFromHash());
  const [sendActivity, setSendActivity] = useState("");
  useEffect(() => {
    const change = () => setRoute(routeFromHash());
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  const open = (next: Tab, id = "") => {
    const hash = next === "runs" && id ? `runs/${id}` : next;
    if (location.hash.slice(1) !== hash) location.hash = hash;
    setRoute({ tab: next, run: next === "runs" ? id : "" });
    window.scrollTo(0, 0);
    requestAnimationFrame(() => {
      const main = document.getElementById("main");
      if (main) {
        main.tabIndex = -1;
        main.focus({ preventScroll: true });
      }
    });
  };
  const brief = usePrivateRead({
    key: "remote-brief",
    enabled: connected,
    load: readBrief,
    interval: briefInterval,
  });
  const [lineBadge, setLineBadge] = useState(0);
  useEffect(() => setLineBadge(0), [tab, connected, brief.error]);
  const queue = usePrivateRead({
    key: "remote-queue",
    load: readQueue,
    enabled: connected && (tab === "send" || tab === "line"),
    revision: brief.value?.queue.revision,
    interval: brief.value?.queue.revision === undefined ? 5000 : 20000,
  });
  const value = brief.value;
  const lineCount = value ? Math.max(value.queue.queued, lineBadge) : 0;
  // Takes kept on this phone are sent again, with their first keys, when the page opens and
  // whenever it is shown again (the phone unlocked, the app came back).
  const [kept, setKept] = useState<KeptCount | null>(null);
  useEffect(() => {
    if (!connected) return;
    let live = true;
    const again = () => {
      if (document.visibilityState === "hidden") return;
      void sendKept().then((result) => {
        if (live) setKept(result);
      });
    };
    again();
    window.addEventListener("online", again);
    document.addEventListener("visibilitychange", again);
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", again);
      window.removeEventListener("online", again);
    };
  }, [connected]);
  return (
    <div className="remote">
      <header className="remote-head">
        <span className="remote-mark">Khipu</span>
        {workspace && <span className="remote-meta">{workspace}</span>}
        <span className="remote-spacer" />
        {value && (
          <span
            className="remote-dot"
            role="img"
            aria-label={transportText(value)}
            data-tone={
              value.transport.needs_review
                ? "bad"
                : value.transport.mode === "running"
                  ? "ok"
                  : "warn"
            }
            title={transportText(value)}
          />
        )}
        {playback}
        <a className="remote-desk" href="/monitor">
          Desk
        </a>
      </header>
      <main id="main" className="remote-main">
        {/* Send stays mounted on every screen: a take being recorded or a delivery being sent
            goes on while another screen is open, and the note being written stays. */}
        <div hidden={tab !== "send"}>
          <SendScreen
            presets={queue.value?.presets ?? null}
            presetsError={queue.error?.message ?? ""}
            open={open}
            onActivity={setSendActivity}
          />
        </div>
        {tab === "send" ? null : !value ? (
          <section className="remote-screen">
            {!connected ? (
              <Notice>
                Waiting for the workspace to reconnect. You can still record in
                Send.
              </Notice>
            ) : brief.error ? (
              <>
                <Notice tone="bad">{brief.error.message}</Notice>
                <button
                  type="button"
                  className="remote-button"
                  onClick={brief.revalidate}
                >
                  Try again
                </button>
              </>
            ) : (
              <Notice>Reading what Khipu is doing…</Notice>
            )}
          </section>
        ) : tab === "now" ? (
          <>
            <NowScreen
              brief={value}
              refresh={brief.revalidate}
              open={open}
              kept={kept}
            />
            <RemoteListening onCount={setLineBadge} />
          </>
        ) : tab === "session" ? (
          <section aria-labelledby="remote-session" className="remote-screen">
            <h1 id="remote-session" className="remote-title">
              Session
            </h1>
            <SessionOrderForm
              compact
              workspace={workspace}
              onPlaced={() => {
                void brief.revalidate();
              }}
            />
          </section>
        ) : tab === "line" ? (
          <QueueScreen
            queue={queue.value}
            queueError={queue.error?.message ?? ""}
            onLineCount={setLineBadge}
            refreshQueue={() => {
              void queue.revalidate();
              void brief.revalidate();
            }}
          />
        ) : (
          <RunsScreen
            brief={value}
            selected={run}
            select={(id) => open("runs", id)}
          />
        )}
      </main>
      <nav className="remote-tabs" aria-label="Khipu Remote">
        {TABS.map(([name, label]) => (
          <button
            key={name}
            type="button"
            className="remote-tab"
            aria-current={tab === name ? "page" : undefined}
            onClick={() => open(name)}
          >
            {label}
            {name === "line" && lineCount ? ` (${lineCount})` : ""}
            {name === "send" && sendActivity && tab !== "send"
              ? ` (${sendActivity})`
              : ""}
          </button>
        ))}
      </nav>
    </div>
  );
}
