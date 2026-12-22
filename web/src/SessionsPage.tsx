import { HarnessProvider } from "./HarnessControls";
import { roleLabel } from "./harness";
import { useCallback, useEffect, useState } from "react";
import {
  closeSession,
  continueSession,
  readSessionCeilings,
  readSessions,
  saveSessionCeilings,
  type SessionCeilings,
  type SessionView,
} from "./listen";
import { ConfirmDialog } from "./ConfirmDialog";
import { SessionDecisions } from "./SessionDecisions";
import { SessionOrderForm } from "./SessionOrderForm";
import { PageHead } from "./ui";

const stateText = (s: SessionView) =>
  s.state === "ended"
    ? `ended · ${s.end_reason ?? s.end ?? ""}`
    : s.state === "listening"
      ? "listening"
      : s.state;

function SessionCeilingsPanel() {
  const [ceilings, setCeilings] = useState<SessionCeilings | null>(null);
  const [hours, setHours] = useState("");
  const [disk, setDisk] = useState("");
  const [memory, setMemory] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState("");
  const load = useCallback((signal?: AbortSignal) => {
    readSessionCeilings(signal)
      .then((value) => {
        setCeilings(value);
        setHours(String(value.session_hours));
        setDisk(String(value.disk_floor_gib));
        setMemory(String(value.memory_give_up_minutes));
      })
      .catch(() => {});
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [load]);
  async function save() {
    if (!ceilings || busy) return;
    setBusy(true);
    setSaid("");
    try {
      const updated = await saveSessionCeilings(
        {
          session_hours: Number(hours),
          disk_floor_gib: Number(disk),
          memory_give_up_minutes: Number(memory),
        },
        ceilings.revision,
      );
      setCeilings(updated);
      setHours(String(updated.session_hours));
      setDisk(String(updated.disk_floor_gib));
      setMemory(String(updated.memory_give_up_minutes));
      setSaid("Ceilings saved.");
    } catch (e) {
      setSaid((e as Error).message);
      load();
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="session-decisions-toggle">
      <summary>
        Session ceilings
        {ceilings
          ? ` · ${ceilings.session_hours} h · ${ceilings.disk_floor_gib} GiB free · ${ceilings.memory_give_up_minutes} min memory`
          : ""}
      </summary>
      {ceilings ? (
        <form
          className="session-form"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <label>
            Maximum session length (hours, 1–72)
            <input
              type="number"
              min={1}
              max={72}
              value={hours}
              disabled={busy}
              onChange={(e) => setHours(e.target.value)}
            />
          </label>
          <label>
            Minimum free disk floor (GiB, 1–4096)
            <input
              type="number"
              min={1}
              max={4096}
              value={disk}
              disabled={busy}
              onChange={(e) => setDisk(e.target.value)}
            />
          </label>
          <label>
            Critical memory give-up (minutes, 1–240)
            <input
              type="number"
              min={1}
              max={240}
              value={memory}
              disabled={busy}
              onChange={(e) => setMemory(e.target.value)}
            />
          </label>
          <button type="submit" disabled={busy}>
            {busy ? "Saving…" : "Save ceilings"}
          </button>
          {said && <p role="status">{said}</p>}
        </form>
      ) : (
        <p className="meta">Reading ceilings…</p>
      )}
    </details>
  );
}

/** Sessions (DESIGN.md §13.4): the form, the direction line, the saved ones, and the recent. */
export default function SessionsPage({
  workspace,
}: {
  workspace?: string | null;
}) {
  const [sessions, setSessions] = useState<SessionView[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busyId, setBusyId] = useState("");
  const [closing, setClosing] = useState<SessionView | null>(null);
  const [openDecisions, setOpenDecisions] = useState<Record<string, boolean>>(
    {},
  );
  const refresh = useCallback(() => {
    readSessions()
      .then((value) => {
        setSessions(value);
        setError("");
      })
      .catch((e) => setError((e as Error).message));
  }, []);
  useEffect(refresh, [refresh]);
  async function handleInterrupted(
    s: SessionView,
    action: "continue" | "close",
  ) {
    setBusyId(s.id);
    setError("");
    setNotice("");
    try {
      if (action === "continue") {
        await continueSession(s.id);
        setNotice(`Continued “${s.title}”.`);
      } else {
        await closeSession(s.id);
        setNotice(`Closed “${s.title}”.`);
      }
      refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusyId("");
    }
  }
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
        <HarnessProvider>
          <SessionOrderForm workspace={workspace} onPlaced={refresh} />
        </HarnessProvider>
        <SessionCeilingsPanel />
      </section>
      <section className="now-band" aria-labelledby="sessions-recent">
        <h2 id="sessions-recent" className="micro-label">
          Recent sessions
        </h2>
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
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
                  {s.order.recursion?.decision_harness &&
                    " · " +
                      roleLabel(
                        s.order.recursion.decision_harness,
                        s.order.recursion.decision_effort,
                      ) +
                      " · external text"}
                  {s.failed ? ` · ${s.failed} failed` : ""}
                  {s.origin?.agent
                    ? ` · ordered by ${s.origin.agent.replace(/^agent:/, "")}`
                    : ""}
                  {s.order.relay === "private" ? " · private" : ""}
                  {s.report ? " · reported" : ""}
                </span>
                <span className="mono meta">{s.id.slice(0, 12)}</span>
                {s.state === "interrupted" && (
                  <span className="line-actions">
                    <button
                      type="button"
                      disabled={busyId === s.id}
                      onClick={() => void handleInterrupted(s, "continue")}
                    >
                      Continue
                    </button>
                    <button
                      type="button"
                      disabled={busyId === s.id}
                      onClick={() => setClosing(s)}
                    >
                      Close
                    </button>
                  </span>
                )}
                {s.order.recursion?.enabled && (
                  <details
                    className="session-decisions-toggle"
                    onToggle={(e) => {
                      if (e.currentTarget.open)
                        setOpenDecisions((prev) =>
                          prev[s.id] ? prev : { ...prev, [s.id]: true },
                        );
                    }}
                  >
                    <summary>Decisions</summary>
                    {openDecisions[s.id] && <SessionDecisions session={s.id} />}
                  </details>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      {closing && (
        <ConfirmDialog
          title="Close interrupted session?"
          confirm="Close session"
          onCancel={() => setClosing(null)}
          onConfirm={() => {
            const target = closing;
            setClosing(null);
            void handleInterrupted(target, "close");
          }}
        >
          <p>
            “{closing.title}” will end as closed; its completed windows stay in
            Memory and History.
          </p>
        </ConfirmDialog>
      )}
    </main>
  );
}
