import { configurationValue } from "./draftStorage";
import { useEffect, useState, type ReactNode } from "react";
import { scoped } from "./api";
import { usePanelActive } from "./PanelActivity";

const api = scoped("/api/owner/transport/", "Transport unavailable");
/** The run bar's dot (DESIGN.md §6): ink when running, caution when held, failure on error. */
export function transportTone(
  state: { admission?: string; scheduler_error?: string | null } | null,
) {
  if (!state) return "unknown";
  if (state.scheduler_error) return "bad";
  return state.admission === "running" ? "ok" : "warn";
}
export type Configuration = {
  contract: "centaur/configuration/v1";
  target: string;
  options: unknown;
  chain: unknown;
  loop: unknown;
  swarm: unknown;
  discovery: unknown;
};
/** The run bar (DESIGN.md §6, design plan U5): at the bottom of Stack's views, with the run
 * controls, transport, Snapshots and Agenda behind one disclosure, and the workspace's status. */
export function TransportToolbar({
  children,
  capture,
  load,
  status,
}: {
  children: ReactNode;
  capture: () => Configuration;
  load: (value: Configuration) => void;
  /** What the Stack's State box used to say; the bar is its live region. */
  status?: ReactNode;
}) {
  const panelActive = usePanelActive();
  const [state, setState] = useState<any>(null);
  const [snapshots, setSnapshots] = useState<any[]>([]);
  const [entries, setEntries] = useState<any[]>([]);
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("Listening configuration");
  const [zone, setZone] = useState(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone,
  );
  const [time, setTime] = useState("09:00");
  const [windowSeconds, setWindowSeconds] = useState(60);
  const [overlap, setOverlap] = useState("skip");
  const [enabled, setEnabled] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function refresh() {
    const [transport, saved, agenda] = await Promise.all([
      api("state"),
      api("snapshots"),
      api("agenda"),
    ]);
    setState(transport);
    setSnapshots(saved.snapshots);
    setEntries(agenda.entries);
  }
  useEffect(() => {
    if (!panelActive) return;
    let closed = false;
    const read = () => {
      // A hidden tab or inactive Stack view reads nothing, and reads again as soon as shown.
      if (document.visibilityState === "hidden") return;
      void api("state")
        .then((v) => {
          if (!closed) setState(v);
        })
        .catch((e) => {
          if (!closed) setMessage(e.message);
        });
    };
    read();
    const timer = setInterval(read, 2000);
    document.addEventListener("visibilitychange", read);
    return () => {
      closed = true;
      document.removeEventListener("visibilitychange", read);
      clearInterval(timer);
    };
  }, [panelActive]);
  async function act(work: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try {
      await work();
      await refresh();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const snapshot = snapshots.find((s) => s.id === selected);
  return (
    <section className="run-bar" aria-label="Khipu transport">
      <div className="transport-actions">
        {children}
        <button
          disabled={
            busy ||
            !state ||
            state.admission === "stopped" ||
            state.admission === "paused"
          }
          onClick={() =>
            act(async () => {
              await api("pause", { body: {} });
            })
          }
        >
          Pause all
        </button>
        <button
          disabled={busy || !state || state.admission === "running"}
          onClick={() =>
            act(async () => {
              await api("resume", { body: {} });
            })
          }
        >
          Resume
        </button>
        <button
          disabled={busy}
          onClick={() =>
            act(async () => {
              await api("stop", { body: {} });
            })
          }
        >
          Stop all
        </button>
        <span role="status" className="run-bar-state">
          <span
            className="status-dot"
            data-tone={transportTone(state)}
            aria-hidden="true"
          />
          {state
            ? `${state.mode.replaceAll("_", " ")} · ${state.active} active`
            : "Connecting transport…"}
        </span>
        {!!state?.actions?.length && (
          <button
            disabled={busy}
            onClick={() =>
              act(async () => {
                await api("reconcile", { body: {} });
              })
            }
          >
            Reconcile {state.actions.length} owner actions
          </button>
        )}
      </div>
      <details className="run-bar-more">
        <summary>Snapshots and agenda</summary>
        <div className="transport-configurations">
          <details
            onToggle={(e) => {
              if (e.currentTarget.open) void act(refresh);
            }}
          >
            <summary>Snapshots</summary>
            <p>
              Loading changes the draft. Playback and capture permissions are
              excluded.
            </p>
            <label>
              Name
              <input
                value={name}
                maxLength={80}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <button
              disabled={busy || !name.trim()}
              onClick={() =>
                act(async () => {
                  const saved = await api("snapshots/save", {
                    body: {
                      name,
                      configuration: configurationValue(capture()),
                    },
                  });
                  setSelected(saved.id);
                  setMessage("Immutable snapshot saved on this Mac.");
                })
              }
            >
              Save current configuration
            </button>
            <label>
              Saved configuration
              <select
                value={selected}
                onChange={(e) => setSelected(e.target.value)}
              >
                <option value="">Choose a snapshot</option>
                {snapshots.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} · revision {s.revision}
                  </option>
                ))}
              </select>
            </label>
            <div className="control-actions">
              <button
                disabled={busy || !snapshot}
                onClick={() =>
                  act(async () => {
                    const saved = await api(`snapshots/${selected}`);
                    load(saved.configuration);
                    setName(saved.name);
                    setMessage(
                      saved.unresolved.length
                        ? `Draft loaded; review sources: ${saved.unresolved.join(", ")}`
                        : "Draft loaded. Review it before running.",
                    );
                  })
                }
              >
                Load draft
              </button>
              <button
                disabled={busy || !snapshot}
                onClick={() =>
                  act(async () => {
                    await api(`snapshots/${selected}/rename`, {
                      body: { name },
                    });
                  })
                }
              >
                Rename
              </button>
              <button
                disabled={busy || !snapshot}
                onClick={() =>
                  act(async () => {
                    const saved = await api(`snapshots/${selected}/duplicate`, {
                      body: {},
                    });
                    setSelected(saved.id);
                  })
                }
              >
                Duplicate
              </button>
              <button
                disabled={busy || !snapshot}
                onClick={() =>
                  act(async () => {
                    await api(`snapshots/${selected}/delete`, { body: {} });
                    setSelected("");
                    setMessage(
                      "Snapshot deleted; dependent schedules disabled.",
                    );
                  })
                }
              >
                Delete
              </button>
            </div>
          </details>
          <details
            onToggle={(e) => {
              if (e.currentTarget.open) void act(refresh);
            }}
          >
            <summary>Agenda</summary>
            <p>
              Runs only while this Khipu instance is open. Missed windows are
              recorded and never replayed. Stop all holds scheduling until
              Resume.
            </p>
            <label>
              Pinned snapshot
              <select
                value={selected}
                onChange={(e) => setSelected(e.target.value)}
              >
                <option value="">Choose a snapshot</option>
                {snapshots.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} · revision {s.revision}
                  </option>
                ))}
              </select>
            </label>
            <div className="transport-fields">
              <label>
                Daily local time
                <input
                  type="time"
                  value={time}
                  onChange={(e) => setTime(e.target.value)}
                />
              </label>
              <label>
                IANA timezone
                <input value={zone} onChange={(e) => setZone(e.target.value)} />
              </label>
              <label>
                Eligibility window (seconds)
                <input
                  type="number"
                  min={10}
                  max={3600}
                  value={windowSeconds}
                  onChange={(e) => setWindowSeconds(Number(e.target.value))}
                />
              </label>
              <label>
                If busy
                <select
                  value={overlap}
                  onChange={(e) => setOverlap(e.target.value)}
                >
                  <option value="skip">Skip occurrence</option>
                  <option value="queue">Queue one until window expires</option>
                </select>
              </label>
            </div>
            <label>
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
              />
              Enable this schedule
            </label>
            <button
              disabled={busy || !snapshot}
              onClick={() =>
                act(async () => {
                  const saved = await api(`snapshots/${selected}`);
                  await api("agenda/save", {
                    body: {
                      name: saved.name,
                      snapshot_id: saved.id,
                      snapshot_hash: saved.sha256,
                      revision: saved.revision,
                      target: saved.configuration.target,
                      timezone: zone,
                      schedule: { kind: "daily", time },
                      window_seconds: windowSeconds,
                      overlap,
                      enabled,
                    },
                  });
                  setMessage("Schedule saved with an immutable snapshot pin.");
                })
              }
            >
              Save schedule
            </button>
            {entries.map((e) => (
              <p key={e.id}>
                {e.name} · {e.timezone} · {e.enabled ? "enabled" : "disabled"} ·{" "}
                {e.next_occurrence
                  ? new Date(e.next_occurrence * 1000).toLocaleString()
                  : "finished"}{" "}
                <button
                  disabled={busy}
                  onClick={() =>
                    act(async () => {
                      await api(
                        `agenda/${e.id}/${e.enabled ? "disable" : "enable"}`,
                        { body: {} },
                      );
                    })
                  }
                >
                  {e.enabled ? "Disable" : "Enable"}
                </button>
                <button
                  disabled={busy}
                  onClick={() =>
                    act(async () => {
                      await api(`agenda/${e.id}/delete`, { body: {} });
                    })
                  }
                >
                  Delete schedule
                </button>
              </p>
            ))}
            <p>
              <a href="/history#agenda">Occurrence receipts in History</a>
            </p>
          </details>
        </div>
      </details>
      {status && <div className="run-bar-status">{status}</div>}
      {state?.actions?.map((a: any) => (
        <p key={a.id}>
          {a.owner} · {a.path} · {a.status.replaceAll("_", " ")}
          {a.job_id
            ? ` · job ${a.job_id}`
            : a.operation_id
              ? ` · operation ${a.operation_id}`
              : " · owner cancellation unavailable"}
          {a.status === "needs_review" && (
            <ReviewResolution path={`actions/${a.id}/review`} done={refresh} />
          )}
        </p>
      ))}
      {message && <p role="status">{message}</p>}
    </section>
  );
}

export function AgendaReceipts() {
  const [items, setItems] = useState<any[]>([]),
    [error, setError] = useState("");
  async function read() {
    try {
      setItems((await api("agenda")).occurrences);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }
  useEffect(() => {
    void read();
  }, []);
  return (
    <details id="agenda" className="situated-subsection">
      <summary>Agenda occurrence receipts</summary>
      <button onClick={read}>Refresh occurrences</button>
      {error && <p role="alert">{error}</p>}
      {items.length ? (
        items.map((r: any) => (
          <p key={r.entry_id + r.scheduled_utc}>
            {new Date(r.scheduled_utc * 1000).toLocaleString()} · {r.target} ·{" "}
            {r.status.replaceAll("_", " ")}
            {r.execution_id && ` · ${r.execution_id}`}
            {r.error && ` · ${r.error}`}
            {r.status === "needs_review" && (
              <ReviewResolution
                path={`occurrences/${r.entry_id}/${r.scheduled_utc}/review`}
                done={read}
              />
            )}
          </p>
        ))
      ) : (
        <p>No scheduled occurrences recorded.</p>
      )}
    </details>
  );
}

export function ReviewResolution({
  path,
  done,
}: {
  path: string;
  done: () => void | Promise<void>;
}) {
  const [reason, setReason] = useState(""),
    [error, setError] = useState("");
  return (
    <span className="review-resolution">
      <label>
        Owner review notes
        <input
          value={reason}
          maxLength={1000}
          onChange={(e) => setReason(e.target.value)}
        />
      </label>
      <button
        disabled={reason.trim().length < 10}
        onClick={async () => {
          try {
            await api(path, { body: { reason } });
            await done();
          } catch (e) {
            setError((e as Error).message);
          }
        }}
      >
        Record my review
      </button>
      <small>
        Operator acknowledgement; does not claim confirmed owner termination.
      </small>
      {error && <span role="alert">{error}</span>}
    </span>
  );
}
