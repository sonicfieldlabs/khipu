import { runSteps, directRoles } from "./harness";
import { ReviewSteps } from "./DirectRoles";
import { useHarnesses } from "./HarnessControls";
import { configurationValue } from "./draftStorage";
import { useState, type ReactNode } from "react";
import { scoped } from "./api";
import { usePrivateRead } from "./usePrivateRead";
import { refreshKhipuFeed, useKhipuFeed } from "./useKhipuFeed";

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
  const feed = useKhipuFeed();
  const state = feed.data?.transport;
  const [open, setOpen] = useState(false);
  const saved = usePrivateRead({
    key: "transport-snapshots",
    enabled: open,
    interval: 20000,
    load: (signal) => api("snapshots", { signal }),
  });
  const agenda = usePrivateRead({
    key: "transport-agenda",
    enabled: open,
    interval: 20000,
    load: (signal) => api("agenda", { signal }),
  });
  const snapshots: any[] = saved.value?.snapshots ?? [];
  const entries: any[] = agenda.value?.entries ?? [];
  const [selected, setSelected] = useState("");
  const current = usePrivateRead<{
    configuration: Configuration;
    sha256: string;
  }>({
    key: "agenda-review:" + selected,
    enabled: open && !!selected,
    load: (signal) =>
      api("snapshots/" + encodeURIComponent(selected), { signal }),
  });
  const [authorization, authorize] = useState("");
  const selectedSteps = current.value
    ? runSteps(current.value.configuration)
    : [];
  const direct = selectedSteps.some((s) => directRoles(s).length);
  const ctx = useHarnesses();
  const registered = selectedSteps.every((s) =>
    [s?.reasoning_harness, s?.decision_harness].every(
      (pin) =>
        !pin ||
        ctx?.allowances.some(
          (a) =>
            a.harness_id === pin.harness_id &&
            a.provider === pin.provider_id &&
            a.remaining,
        ),
    ),
  );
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
    refreshKhipuFeed();
    if (open) await Promise.all([saved.revalidate(), agenda.revalidate()]);
  }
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
  const approval = JSON.stringify([
    selected,
    current.value?.sha256,
    time,
    zone,
    overlap,
    windowSeconds,
  ]);
  const maySave =
    !!snapshot &&
    !!current.value &&
    current.value.sha256 === snapshot.sha256 &&
    (!direct || (registered && authorization === approval));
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
            : feed.error ||
              (feed.data ? "Transport unavailable" : "Connecting transport…")}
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
      <details
        className="run-bar-more"
        onToggle={(e) => setOpen(e.currentTarget.open)}
      >
        <summary>Snapshots and agenda</summary>
        {(agenda.error || saved.error) && (
          <p role="alert">{agenda.error?.message || saved.error?.message}</p>
        )}
        <div className="transport-configurations">
          <details>
            <summary>Snapshots</summary>
            <p>
              Loading changes the draft. Playback, capture and external
              permissions are excluded.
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
                onChange={(e) => {
                  authorize("");
                  setSelected(e.target.value);
                }}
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
          <details>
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
                onChange={(e) => {
                  authorize("");
                  setSelected(e.target.value);
                }}
              >
                <option value="">Choose a snapshot</option>
                {snapshots.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} · revision {s.revision}
                  </option>
                ))}
              </select>
            </label>
            {current.error && <p role="alert">{current.error.message}</p>}
            {direct && (
              <>
                <ReviewSteps steps={selectedSteps} />
                {!registered && (
                  <p role="alert">
                    Check each selected provider and its limits on the station.
                  </p>
                )}
                <label className="h-check">
                  <input
                    type="checkbox"
                    disabled={!registered}
                    checked={registered && approval === authorization}
                    onChange={(e) =>
                      authorize(e.target.checked ? approval : "")
                    }
                  />
                  Allow these direct stages to send listening text, questions,
                  possible speech and memory at every scheduled occurrence.
                  Providers may retain text and use quota. Use a persistent
                  source and local audio. Disable or delete the schedule to stop
                  future occurrences.
                </label>
              </>
            )}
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
              disabled={busy || !maySave}
              onClick={() =>
                act(async () => {
                  const saved = await api(`snapshots/${selected}`);
                  if (!maySave || saved.sha256 !== current.value?.sha256)
                    throw Error("Review the pinned snapshot again.");
                  await api("agenda/save", {
                    body: {
                      name: saved.name,
                      ...(direct ? { direct_text: true } : {}),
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
                  authorize("");
                  setMessage("Schedule saved with an immutable snapshot pin.");
                })
              }
            >
              Save schedule
            </button>
            {entries.map((e) => (
              <p key={e.id}>
                {e.name}{" "}
                {e.direct_text && (
                  <strong>· external text each occurrence </strong>
                )}
                · {e.timezone} · {e.enabled ? "enabled" : "disabled"} ·{" "}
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
  const [open, setOpen] = useState(() => location.hash === "#agenda");
  const { value, error, revalidate } = usePrivateRead({
    key: "transport-agenda",
    enabled: open,
    interval: 20000,
    load: (signal) => api("agenda", { signal }),
  });
  const items: any[] = value?.occurrences ?? [];
  const read = () => {
    void revalidate();
  };
  return (
    <details
      id="agenda"
      className="situated-subsection"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>Agenda occurrence receipts</summary>
      <button onClick={read}>Refresh occurrences</button>
      {error && <p role="alert">{error.message}</p>}
      {!value ? (
        !error && <p role="status">Checking occurrences…</p>
      ) : items.length ? (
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
