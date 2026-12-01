import { useEffect, useState } from "react";
import { playbackEnabled } from "../playbackState";
import { usePrivateRead } from "../usePrivateRead";
import {
  ATTENTION,
  arrivalAudio,
  attentionOf,
  readAgendaAndCosts,
  readProgram,
  steerProgram,
  usd,
  type Attention,
  type BriefProgram,
} from "./remoteApi";

const message = (error: unknown) =>
  error instanceof Error ? error.message : "Khipu did not answer";

/**
 * Steer what is live: pause or resume a program, and change the four attention switches. Each
 * change is an intervention the program keeps in its own record, as the desk's are.
 */
export function SteerProgram({
  program,
  refresh,
}: {
  program: BriefProgram;
  refresh: () => void;
}) {
  const detail = usePrivateRead({
    key: `remote-program:${program.id}`,
    load: (signal) => readProgram(program.id, signal),
    interval: 5000,
  });
  const current = attentionOf(detail.value);
  const [draft, setDraft] = useState<Attention | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [said, setSaid] = useState("");
  useEffect(() => {
    if (current && !draft) setDraft(current);
  }, [current, draft]);
  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setError("");
    setSaid("");
    try {
      await work();
      setSaid(done);
      detail.refresh();
      refresh();
    } catch (failure) {
      setError(message(failure));
    } finally {
      setBusy(false);
    }
  };
  const paused = program.status === "paused" || program.status === "pausing";
  const changed =
    draft && current && ATTENTION.some(([key]) => draft[key] !== current[key]);
  return (
    <div className="remote-order" aria-label="Steer">
      <div className="remote-actions">
        <button
          type="button"
          className="remote-button"
          disabled={busy}
          onClick={() =>
            void act(
              () => steerProgram(program.id, paused ? "resume" : "pause"),
              paused ? "Resumed." : "Pausing at the next boundary.",
            )
          }
        >
          {paused ? "Resume program" : "Pause program"}
        </button>
      </div>
      {draft ? (
        <fieldset className="remote-field" disabled={busy}>
          <legend>Attention</legend>
          {ATTENTION.map(([key, label]) => (
            <label key={key} className="remote-choice">
              <input
                type="checkbox"
                checked={draft[key]}
                onChange={(event) =>
                  setDraft({ ...draft, [key]: event.target.checked })
                }
              />
              {label}
            </label>
          ))}
          <div className="remote-actions">
            <button
              type="button"
              className="remote-button"
              data-kind="primary"
              disabled={busy || !changed}
              onClick={() =>
                void act(
                  () => steerProgram(program.id, "redirect", draft),
                  "Attention changed; the program's record keeps it.",
                )
              }
            >
              Change attention
            </button>
          </div>
        </fieldset>
      ) : detail.value ? (
        <p className="remote-meta">This program sets no attention to steer.</p>
      ) : null}
      {said && (
        <p className="remote-notice" role="status">
          {said}
        </p>
      )}
      {error && (
        <p className="remote-notice" data-tone="bad" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/** What is scheduled and what has been committed to paid reasoning. Read only. */
export function AgendaAndCosts() {
  const [open, setOpen] = useState(false);
  const read = usePrivateRead({
    key: "remote-agenda-costs",
    load: readAgendaAndCosts,
    enabled: open,
    interval: 30000,
  });
  const value = read.value;
  return (
    <details
      className="remote-details"
      onToggle={(event) => setOpen((event.target as HTMLDetailsElement).open)}
    >
      <summary>Agenda and costs</summary>
      {read.error && (
        <p className="remote-notice" data-tone="bad">
          {read.error.message}
        </p>
      )}
      {open && !value && !read.error && (
        <p className="remote-meta">Reading the agenda and the costs…</p>
      )}
      {value && (
        <div className="remote-account">
          {value.entries.length ? (
            <ul className="remote-list">
              {value.entries.map((entry) => (
                <li key={entry.id}>
                  {entry.name} · {entry.enabled ? "enabled" : "disabled"}
                  {entry.next_occurrence
                    ? ` · next ${new Date(entry.next_occurrence * 1000).toLocaleString()}`
                    : ""}
                </li>
              ))}
            </ul>
          ) : (
            <p className="remote-line">Nothing is scheduled.</p>
          )}
          {value.budget && (
            <p className="remote-line">
              Paid reasoning budget {value.budget.enabled ? "on" : "off"}:{" "}
              {usd(value.budget.committed)} committed of{" "}
              {usd(value.budget.ceiling)} · {value.budget.calls} of{" "}
              {value.budget.maxCalls} calls
            </p>
          )}
          {value.routed && (
            <p className="remote-line">
              Routed jobs: {usd(value.routed.committed)} committed
              {value.routed.unpriced
                ? ` · ${value.routed.unpriced} attempts without a price`
                : ""}
            </p>
          )}
          <p className="remote-meta">
            Estimates and reservations, never a provider's invoice. Budgets and
            keys change only at the computer.
          </p>
        </div>
      )}
    </details>
  );
}

/** Whether Khipu's playback session is open in this tab. */
export function usePlayback() {
  const [enabled, setEnabled] = useState(playbackEnabled);
  useEffect(() => {
    const change = () => setEnabled(playbackEnabled());
    window.addEventListener("khipu-playback-change", change);
    return () => window.removeEventListener("khipu-playback-change", change);
  }, []);
  return enabled;
}

/** The arrival's own sound, playable only while the playback session is open. */
export function HearArrival({ id }: { id: string }) {
  const enabled = usePlayback();
  return enabled ? (
    <audio
      className="remote-audio"
      controls
      preload="none"
      src={arrivalAudio(id)}
    />
  ) : (
    <p className="remote-meta">
      Open the playback session (the speaker at the top) to hear this sound.
    </p>
  );
}
