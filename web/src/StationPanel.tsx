import { useEffect, useRef, useState } from "react";
import {
  AUDIO,
  CONTENT,
  STREAMS,
  exportStationPackage,
  loadStation,
  loadStationPackages,
  loadStationSessions,
  previewStation,
  resetStationJournal,
  saveStation,
  type StationPackageRow,
  type StationSessionRow,
  type StationSettings,
} from "./stationSettings";
import { Help, StatusChip } from "./ui";

/**
 * What Khipu shares with its Station page (/station): the read-only player that
 * shows this workspace's activity and replays what it retained. The page
 * controls nothing; everything it shows is decided here.
 */
export function StationPanel() {
  const [value, setValue] = useState<StationSettings | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<unknown>(null);
  const [sessions, setSessions] = useState<StationSessionRow[]>([]);
  const [packages, setPackages] = useState<StationPackageRow[]>([]);
  const [session, setSession] = useState("");
  const [withAudio, setWithAudio] = useState(false);
  const [activeSeconds, setActiveSeconds] = useState("");
  const [idleSeconds, setIdleSeconds] = useState("");

  const focused = useRef<"active" | "idle" | null>(null);
  const loading = useRef<AbortController | null>(null);
  const sessionReadAt = useRef(0);
  async function reload(force = false) {
    if (loading.current && !force) return;
    loading.current?.abort();
    const controller = new AbortController();
    loading.current = controller;
    try {
      const refreshSessions =
        force || Date.now() - sessionReadAt.current > 60000;
      const [settings, listing, index] = await Promise.all([
        loadStation(controller.signal),
        loadStationPackages(controller.signal),
        refreshSessions
          ? loadStationSessions(controller.signal)
          : Promise.resolve(null),
      ]);
      if (controller.signal.aborted) return;
      setValue(settings);
      if (focused.current !== "active")
        setActiveSeconds(String(settings.pacing.projector_active_seconds));
      if (focused.current !== "idle")
        setIdleSeconds(String(settings.pacing.projector_idle_seconds));
      setPackages(listing.packages);
      if (index) {
        setSessions(index.sessions);
        sessionReadAt.current = Date.now();
      }
      setError("");
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message);
    } finally {
      if (loading.current === controller) loading.current = null;
    }
  }
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let cycle = 0;
    async function check() {
      const current = ++cycle;
      clearTimeout(timer);
      if (document.visibilityState === "hidden") {
        loading.current?.abort();
        loading.current = null;
        return;
      }
      await reload();
      if (current === cycle) timer = setTimeout(check, 10000);
    }
    void check();
    document.addEventListener("visibilitychange", check);
    return () => {
      cycle++;
      document.removeEventListener("visibilitychange", check);
      clearTimeout(timer);
      loading.current?.abort();
      loading.current = null;
    };
  }, []);

  async function act(work: () => Promise<string | unknown>, done: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await work();
      setNotice(typeof result === "string" ? result : done);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      await reload(true);
      setBusy(false);
    }
  }

  const save = (changes: Parameters<typeof saveStation>[0], done = "Saved.") =>
    value && act(() => saveStation(changes, value.revision), done);

  if (!value)
    return (
      <p role={error ? "alert" : "status"}>
        {error || "Reading Station settings…"}
      </p>
    );
  const status = value.status;
  return (
    <div className="station-feed-panel">
      <div className="station-feed-row">
        <label className="station-feed-switch">
          <input
            type="checkbox"
            checked={value.enabled}
            disabled={busy}
            onChange={(e) =>
              save(
                { enabled: e.target.checked },
                e.target.checked
                  ? "Sharing with the Station page."
                  : "Sharing stopped.",
              )
            }
          />{" "}
          Share with the Station page
        </label>
        <StatusChip
          active={value.enabled && status.projector.state === "running"}
        >
          {value.enabled ? status.projector.state : "off"}
        </StatusChip>
      </div>
      <small>
        Audience: local only. The page answers on this machine and over
        Khipu&apos;s Serve origin, to Khipu&apos;s own pages.{" "}
        {value.unavailable.editorial}
      </small>
      <p className="source-detail">
        While sharing is on, the projector reads Khipu&apos;s stores every{" "}
        {value.pacing.projector_active_seconds} s during work and every{" "}
        {value.pacing.projector_idle_seconds} s otherwise
        {status.projector.owner_elapsed_ms !== undefined &&
          `; its last owner read took ${Math.round(status.projector.owner_elapsed_ms)} ms`}
        . <a href="/station">Open the Station page</a>
      </p>

      <fieldset disabled={busy}>
        <legend>Streams</legend>
        <div className="station-feed-grid">
          {STREAMS.map((name) => (
            <label key={name}>
              <input
                type="checkbox"
                checked={value.streams[name] ?? false}
                onChange={(e) =>
                  save({ streams: { [name]: e.target.checked } })
                }
              />{" "}
              {name}
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset disabled={busy}>
        <legend>Content the Station may read</legend>
        <div className="station-feed-grid">
          {CONTENT.map(([name, text]) => (
            <label key={name}>
              <input
                type="checkbox"
                checked={value.content[name] ?? false}
                onChange={(e) =>
                  save({ content: { [name]: e.target.checked } })
                }
              />{" "}
              {text}
            </label>
          ))}
        </div>
        <small>
          Always read under current visibility: withheld or forgotten records
          never reach the Station.
        </small>
      </fieldset>

      <fieldset disabled={busy}>
        <legend>Audio</legend>
        {AUDIO.map(([name, text]) => (
          <label key={name}>
            <input
              type="checkbox"
              checked={value.audio[name] ?? false}
              onChange={(e) => save({ audio: { [name]: e.target.checked } })}
            />{" "}
            {text}
          </label>
        ))}
        <small>{value.unavailable.radio_audio}</small>
      </fieldset>

      <fieldset disabled={busy}>
        <legend>Pacing</legend>
        <div className="station-feed-row">
          <label>
            Active every{" "}
            <input
              type="number"
              min={1}
              max={60}
              value={activeSeconds}
              onFocus={() => {
                focused.current = "active";
              }}
              onBlurCapture={() => {
                focused.current = null;
              }}
              onChange={(e) => setActiveSeconds(e.target.value)}
              onBlur={() => {
                const next = Number(activeSeconds);
                if (
                  !Number.isFinite(next) ||
                  next === value.pacing.projector_active_seconds
                ) {
                  setActiveSeconds(
                    String(value.pacing.projector_active_seconds),
                  );
                  return;
                }
                void save({
                  pacing: {
                    ...value.pacing,
                    projector_active_seconds: Math.max(
                      1,
                      Math.min(60, Math.round(next)),
                    ),
                  },
                });
              }}
            />{" "}
            s
          </label>
          <label>
            Idle every{" "}
            <input
              type="number"
              min={5}
              max={600}
              value={idleSeconds}
              onFocus={() => {
                focused.current = "idle";
              }}
              onBlurCapture={() => {
                focused.current = null;
              }}
              onChange={(e) => setIdleSeconds(e.target.value)}
              onBlur={() => {
                const next = Number(idleSeconds);
                if (
                  !Number.isFinite(next) ||
                  next === value.pacing.projector_idle_seconds
                ) {
                  setIdleSeconds(String(value.pacing.projector_idle_seconds));
                  return;
                }
                void save({
                  pacing: {
                    ...value.pacing,
                    projector_idle_seconds: Math.max(
                      5,
                      Math.min(600, Math.round(next)),
                    ),
                  },
                });
              }}
            />{" "}
            s
          </label>
        </div>
      </fieldset>

      <p className="source-detail">
        Journal: {status.events} events · epoch {status.epoch.slice(0, 8)} ·
        last tick {status.projector.last_tick ?? "none"} · owners{" "}
        {status.projector.owner_reads}
      </p>
      {status.projector.last_error && (
        <p role="alert">{status.projector.last_error}</p>
      )}
      <div className="station-feed-row">
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            act(async () => setPreview(await previewStation()), "")
          }
        >
          Preview what the Station reads
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            window.confirm(
              "Clear the Station journal? Record numbers are kept.",
            ) &&
            act(
              () => resetStationJournal(status.epoch),
              "Journal reset; it rebuilds from Khipu's records.",
            )
          }
        >
          Reset journal
        </button>
      </div>
      {preview !== null && (
        <details>
          <summary>Inspect preview</summary>
          <pre>{JSON.stringify(preview, null, 2)}</pre>
        </details>
      )}
      <fieldset disabled={busy}>
        <legend>Packages for offline replay</legend>
        <div className="station-feed-row">
          <select
            aria-label="Session to package"
            value={session}
            onChange={(e) => setSession(e.target.value)}
          >
            <option value="">Choose a session…</option>
            {sessions.map((row) => (
              <option key={row.key} value={row.key}>
                {row.started_at?.slice(0, 16).replace("T", " ")} · {row.kind} ·{" "}
                {row.status ?? "?"}
              </option>
            ))}
          </select>
          <label>
            <input
              type="checkbox"
              checked={withAudio}
              onChange={(e) => setWithAudio(e.target.checked)}
            />{" "}
            Include permitted audio
          </label>
          <button
            type="button"
            disabled={!session}
            onClick={() =>
              act(async () => {
                const made = await exportStationPackage(session, withAudio);
                return `Package ${made.name}: ${made.files} files.`;
              }, "Package written and verified.")
            }
          >
            Export package
          </button>
        </div>
        <small>
          Written inside this workspace's Khipu state and checked against its
          manifest. Content is resolved now, under current visibility; a later
          withholding does not recall a copy.
        </small>
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            loading.current?.abort();
            const controller = new AbortController();
            loading.current = controller;
            setBusy(true);
            try {
              const result = await loadStationPackages(controller.signal, true);
              if (!controller.signal.aborted) {
                setPackages(result.packages);
                setNotice("Full package integrity check completed.");
              }
            } catch (e) {
              if (!controller.signal.aborted) setError((e as Error).message);
            } finally {
              if (loading.current === controller) loading.current = null;
              setBusy(false);
            }
          }}
        >
          Verify package files
        </button>
        {packages.length > 0 && (
          <ul className="station-feed-clients">
            {packages.slice(0, 12).map((row) => (
              <li key={row.name}>
                <span>
                  {row.name}{" "}
                  <small>
                    {row.state === "verified"
                      ? `${row.counts?.events ?? 0} events · files verified`
                      : row.state === "awaiting_verification"
                        ? "Awaiting file verification"
                        : row.reason}
                  </small>
                </span>
                {row.state !== "invalid" && (
                  <a
                    href={`/station?mode=package&package=${encodeURIComponent(row.name)}`}
                  >
                    Replay
                  </a>
                )}
              </li>
            ))}
          </ul>
        )}
      </fieldset>
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      <Help summary="About Station">
        <p>
          The Station page (Station, in the menu) shows what this workspace is
          doing and replays what it retained. It runs no model and controls
          nothing: which signal plays next and when a loop stops are decided
          here. It reads events that carry no text, and asks for text
          separately, under current visibility and only for the kinds allowed
          above.
        </p>
        <p>
          Events rebuilt from retained receipts are marked as reconstructed;
          only changes the projector saw happen are marked live. A Station
          screen is presentation, not evidence of model hearing.
        </p>
      </Help>
    </div>
  );
}
