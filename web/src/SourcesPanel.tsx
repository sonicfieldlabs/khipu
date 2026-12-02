import { SimulatedSignals } from "./SimulatedSignals";
import { ArrivalsPanel } from "./ArrivalsPanel";
import { PoolsPanel } from "./PoolsPanel";
import { SignalExpansion } from "./SignalExpansion";
import type { ReactNode } from "react";
import { useKhipu } from "./KhipuContext";
import { usePrivateRead } from "./usePrivateRead";
import { AudioJukebox, type AudioLibraryState } from "./AudioLibrary";
import { SourceDial, sourceModes } from "./SourceDial";
import { useEffect, useRef, useState } from "react";
import { captureKeepaliveCleanup, requestBytes, scoped } from "./api";
import { usePanelActive } from "./PanelActivity";
import type { Signal, Station } from "./catalog";
import {
  type ListeningSource,
  type SourceChange,
  resolveSourceMetadata,
} from "./listeningSource";
import { Help, Segmented, StatusChip } from "./ui";

type Device = { id: string; label: string };
type Chunk = {
  sequence: number;
  duration: number;
  sample_rate: number;
  channels: number;
  rms_dbfs: number | null;
};
type Input = {
  id: string;
  device: Device;
  session_id: string;
  state: string;
  active: boolean;
  error: string | null;
  chunks: Chunk[];
  source_type?: string;
};
const base = "/api/owner/sources";
const api = scoped(base, "The source request failed");
const call = <T = any,>(path: string, body?: object, signal?: AbortSignal) =>
  api<T>(path, { body, signal, timeout: 75000, limit: 2 * 1024 * 1024 });
const message = (error: unknown) =>
  error instanceof Error ? error.message : "The source is unavailable";

function Radio({
  stations,
  reset,
  onSourceChange,
  refreshCatalog,
}: {
  stations: Station[];
  reset: number;
  onSourceChange: SourceChange;
  refreshCatalog: () => void;
}) {
  const { choices, choose, setOptions } = useKhipu();
  const found = stations.findIndex((s) => s.id === choices.radio?.ref);
  const index = found < 0 ? 0 : found;
  const setIndex = (value: React.SetStateAction<number>) => {
    const selected =
      stations[typeof value === "function" ? value(index) : value];
    if (selected)
      choose("radio", {
        ref: selected.id,
        label: selected.name,
        start_seconds: 0,
      });
  };
  const [enabled, setEnabled] = useState(false);
  const [rotate, setRotate] = useState(false);
  const [search, setSearch] = useState("");
  const [state, setState] = useState("Off");
  const [error, setError] = useState("");
  const [registering, setRegistering] = useState(false);
  const [finitePlaylist, setFinitePlaylist] = useState(false);
  const formatDeclaration = usePrivateRead<{
    format_capabilities?: { contract: string; routes: string[] };
  }>({
    key: "radio-format-capabilities",
    load: (signal) => call("/registered", undefined, signal),
  });
  const finiteAvailable =
    formatDeclaration.value?.format_capabilities?.contract ===
      "oida/stream-formats/v1" &&
    formatDeclaration.value.format_capabilities.routes.includes("finite_hls");
  const [consentRef, setConsentRef] = useState("");
  const [rightsRef, setRightsRef] = useState("");
  const [sourceRef, setSourceRef] = useState("");
  const audio = useRef<HTMLAudioElement>(null);
  const station = choices.radio?.ref?.startsWith("radio_")
    ? undefined
    : stations[index];
  useEffect(() => {
    if (station && !choices.radio?.ref)
      choose("radio", {
        ref: station.id,
        label: station.name,
        start_seconds: 0,
      });
  }, [station?.id, choices.radio?.ref, choose]);
  useEffect(() => {
    onSourceChange(
      enabled && station
        ? { kind: "radio", ref: station.id, label: station.name }
        : null,
    );
  }, [enabled, station?.id, station?.name, onSourceChange]);
  useEffect(() => {
    if (!enabled || station?.oida_source?.retention !== "temp_only") return;
    setOptions((current) => {
      if (
        (current.retention_mode === "temp_buffer" ||
          current.retention_mode === "do_not_preserve") &&
        !current.aperture?.views.length
      )
        return current;
      return {
        ...current,
        retention_mode: "temp_buffer",
        memory: "record_audio",
        aperture: current.aperture
          ? { ...current.aperture, views: [] }
          : current.aperture,
      };
    });
  }, [enabled, station?.id, station?.oida_source?.retention, setOptions]);
  const lastReset = useRef(reset);
  useEffect(() => {
    if (lastReset.current === reset) return;
    lastReset.current = reset;
    setEnabled(false);
    setRotate(false);
  }, [reset]);
  useEffect(() => {
    const player = audio.current;
    if (!player || !enabled || !station) {
      setState("Off");
      return;
    }
    setError("");
    setState("Connecting");
    player.src = station.playback_url;
    player.play().catch(() => {
      setState("Paused");
      setError("Press play to start this station.");
    });
    const timer = window.setTimeout(() => {
      if (player.readyState < 2) {
        setState("Unavailable");
        setError(
          "This station is not responding. Retry or choose another station.",
        );
        player.pause();
        player.removeAttribute("src");
        player.load();
      }
    }, 15000);
    return () => {
      clearTimeout(timer);
      player.pause();
      player.removeAttribute("src");
      player.load();
    };
  }, [enabled, station]);
  useEffect(() => {
    if (!enabled || !rotate || state !== "Playing" || stations.length < 2)
      return;
    const timer = window.setInterval(
      () => setIndex((i) => (i + 1) % stations.length),
      60000,
    );
    return () => clearInterval(timer);
  }, [enabled, rotate, state, stations.length]);
  async function register() {
    if (
      !station ||
      !consentRef.trim() ||
      !rightsRef.trim() ||
      !sourceRef.trim()
    ) {
      setError(
        "Provide consent, rights, and source references before registration.",
      );
      return;
    }
    setRegistering(true);
    setError("");
    try {
      await call("/registered", {
        url: station.url,
        consent: "granted",
        consent_ref: consentRef.trim(),
        rights_ref: rightsRef.trim(),
        source_ref: sourceRef.trim(),
        retention: "temp_only",
        max_seconds: 30,
        ...(finitePlaylist && finiteAvailable
          ? { playlist_policy: "finite" }
          : {}),
      });
      refreshCatalog();
    } catch (cause) {
      setError(message(cause));
    } finally {
      setRegistering(false);
    }
  }
  if (choices.radio?.ref?.startsWith("radio_"))
    return (
      <article className="source-card">
        <h3>{choices.radio.label}</h3>
        <p>
          Registered stream selected. Listening uses temporary capture; no
          browser preview or retained audio.
        </p>
        <button onClick={() => setIndex(0)}>Return to curated radio</button>
      </article>
    );
  return (
    <article className="source-card">
      <div className="source-card-heading">
        <StatusChip active={state === "Playing"}>{state}</StatusChip>
        <button
          disabled={!station}
          aria-pressed={enabled}
          onClick={() => setEnabled((v) => !v)}
        >
          {enabled ? "Turn radio off" : "Turn radio on"}
        </button>
      </div>
      <label htmlFor="radio-station">Station</label>
      <input
        type="search"
        value={search}
        placeholder="Search country or station"
        aria-label="Search radio stations"
        onChange={(event) => setSearch(event.target.value)}
      />
      <select
        id="radio-station"
        value={index}
        onChange={(e) => setIndex(Number(e.target.value))}
        disabled={!stations.length}
      >
        {[...new Set(stations.map((row) => row.region))].map((region) => (
          <optgroup key={region} label={region}>
            {stations.map((s, i) =>
              s.region === region &&
              [s.name, s.country, s.location]
                .join(" ")
                .toLowerCase()
                .includes(search.trim().toLowerCase()) ? (
                <option key={s.id} value={i}>
                  {s.name} — {s.location}
                </option>
              ) : null,
            )}
          </optgroup>
        ))}
      </select>
      <div className="source-actions">
        <button
          disabled={!stations.length}
          aria-label="Previous station"
          onClick={() =>
            setIndex((i) => (i + stations.length - 1) % stations.length)
          }
        >
          ←
        </button>
        <button
          disabled={!stations.length}
          aria-label="Next station"
          onClick={() => setIndex((i) => (i + 1) % stations.length)}
        >
          →
        </button>
        <label className="source-check">
          <input
            type="checkbox"
            checked={rotate}
            onChange={(e) => setRotate(e.target.checked)}
          />
          Rotate every minute while playing
        </label>
        {station && (
          <a href={station.website} target="_blank" rel="noreferrer">
            {station.location} ↗
          </a>
        )}
      </div>
      {station && (
        <>
          <small className="source-detail">
            {station.source_conditions && (
              <>
                {station.analysis === false ? "Refused: " : "Terms: "}
                {station.source_conditions}
                {" · "}
              </>
            )}
            Directory check: {station.check_status}
            {" · "}
            {station.oida_source
              ? `Oída source ${station.oida_source.consent ?? "unknown consent"} · ${station.oida_source.retention ?? "retention not declared"}`
              : "Preview only. Register an attested source with Oída to listen with models."}
          </small>
          {!station.oida_source && (
            <details>
              <summary>Register this source for temporary listening</summary>
              <p>
                Oída requires references that establish permission and source
                provenance. Registration retains no stream audio.
              </p>
              {finiteAvailable && (
                <label>
                  <input
                    type="checkbox"
                    checked={finitePlaylist}
                    onChange={(event) =>
                      setFinitePlaylist(event.target.checked)
                    }
                  />
                  Permit bounded finite HLS or a single-entry M3U playlist
                </label>
              )}
              {finiteAvailable && (
                <p>
                  Live, encrypted, master, and nested playlists remain
                  unavailable.
                </p>
              )}
              <label>
                Consent attestation reference
                <input
                  value={consentRef}
                  onChange={(event) => setConsentRef(event.target.value)}
                />
              </label>
              <label>
                Rights reference
                <input
                  value={rightsRef}
                  onChange={(event) => setRightsRef(event.target.value)}
                />
              </label>
              <label>
                Source reference
                <input
                  value={sourceRef}
                  onChange={(event) => setSourceRef(event.target.value)}
                />
              </label>
              <button disabled={registering} onClick={() => void register()}>
                {registering ? "Registering…" : "Register with Oída"}
              </button>
            </details>
          )}
        </>
      )}
      <audio
        ref={audio}
        controls
        preload="none"
        aria-label="Radio player"
        hidden={!enabled}
        onPlaying={() => {
          setState("Playing");
          setError("");
        }}
        onPause={() => setState(enabled ? "Paused" : "Off")}
        onWaiting={() => setState("Buffering")}
        onError={() => {
          if (enabled) {
            setState("Unavailable");
            setError(
              "This station could not play. Choose another station or retry.",
            );
          }
        }}
      />
      {error && (
        <p role="alert" className="source-error">
          {error}
        </p>
      )}
    </article>
  );
}

function LocalObservationSources() {
  const [open, setOpen] = useState(false);
  const imported = usePrivateRead<{
    status: string;
    signals: {
      id: string;
      value: number | null;
      unit: string;
      temporalCharacter: string;
    }[];
  }>({
    key: "local-observation-sources",
    enabled: open,
    load: (signal) => call("/local-observations", undefined, signal),
  });
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Local forecast and account imports</summary>
      <p>
        Imported reports retain their source provenance. They are not live
        observations or independently verified accounts.
      </p>
      <p>
        {imported.error
          ? "Local imports unavailable"
          : (imported.value?.status ?? "No current import")}
      </p>
      {imported.value?.signals?.slice(0, 32).map((signal) => (
        <p key={signal.id}>
          {signal.id}: {signal.value === null ? "unavailable" : signal.value}{" "}
          {signal.unit} · {signal.temporalCharacter}
        </p>
      ))}
    </details>
  );
}

function Cosmic({
  library,
  signals,
  catalogError,
  reset,
  onSourceChange,
}: {
  library: AudioLibraryState;
  signals: Signal[];
  catalogError: string | null;
  reset: number;
  onSourceChange: SourceChange;
}) {
  const { choices, choose } = useKhipu();
  const [access, setAccess] = useState("raw");
  const [otherSelected, setOtherSelected] = useState<string[]>([]);
  const focus = choices.cosmic?.ref || "";
  const selected = Array.from(
    new Set([...(focus ? [focus] : []), ...otherSelected]),
  );
  const setFocus = (id: string) =>
    choose("cosmic", {
      ref: id,
      label: signals.find((s) => s.id === id)?.label || id,
    });
  const setSelected = (value: React.SetStateAction<string[]>) => {
    const next = typeof value === "function" ? value(selected) : value;
    setOtherSelected(next);
    setFocus(next.includes(focus) ? focus : next[0] || "");
  };
  const mode = choices.cosmic?.mode || "live";
  const setMode = (value: "live" | "fixture") =>
    choose("cosmic", { mode: value });
  const focusId = selected.includes(focus) ? focus : selected[0];
  const focusLabel = signals.find((s) => s.id === focusId)?.label;
  useEffect(() => {
    onSourceChange(
      focusId && focusLabel
        ? { kind: "cosmic", ref: focusId, label: focusLabel, mode }
        : null,
    );
  }, [focusId, focusLabel, mode, onSourceChange]);
  const [observed, setObserved] = useState<Signal[]>([]);
  const [history, setHistory] = useState<Record<string, Signal[]>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const sonifications = library.items.flatMap((item) => {
    const mapping = item.generation_receipt?.audification as
      | {
          selection: { series_id: string };
          source_mode: string;
          mapping: { id: string };
        }
      | undefined;
    return mapping
      ? [
          {
            key: item.key,
            series: mapping.selection.series_id,
            mode: mapping.source_mode,
            mapping: mapping.mapping.id,
          },
        ]
      : [];
  });
  const matchingSonifications = sonifications.filter(
    (item) => selected.includes(item.series) && item.mode === mode,
  );

  const [refreshed, setRefreshed] = useState("");
  const ids = [
    ...new Set(
      signals.filter((s) => selected.includes(s.id)).map((s) => s.sourceId),
    ),
  ]
    .sort()
    .join(",");
  const lastReset = useRef(reset);
  useEffect(() => {
    if (lastReset.current === reset) return;
    lastReset.current = reset;
    setSelected([]);
  }, [reset]);
  const panelActive = usePanelActive();
  const [pageVisible, setPageVisible] = useState(
    () =>
      typeof document === "undefined" || document.visibilityState !== "hidden",
  );
  useEffect(() => {
    if (typeof document === "undefined") return;
    const sync = () => setPageVisible(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);
  useEffect(() => {
    setObserved([]);
    setHistory({});
    setError("");
    setRefreshed("");
    if (!ids || !panelActive || !pageVisible) {
      setBusy(false);
      return;
    }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      setBusy(true);
      try {
        const snapshot = await call<{
          mode: string;
          signals: Signal[];
          sources: { sourceId: string; status: string; error?: string }[];
        }>(
          "/cosmo?" + new URLSearchParams({ mode, sources: ids }),
          undefined,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (snapshot.mode !== mode || !Array.isArray(snapshot.signals))
          throw Error("Unsupported cosmic snapshot");
        setObserved(
          snapshot.signals.map((s) => {
            const health = snapshot.sources?.find(
              (h) => h.sourceId === s.sourceId,
            );
            return { ...s, sourceStatus: health?.status, error: health?.error };
          }),
        );
        setError("");
        setRefreshed(new Date().toLocaleTimeString());
        setHistory((current) => {
          const next = { ...current };
          for (const s of snapshot.signals) {
            if (
              typeof s.value !== "number" ||
              !Number.isFinite(s.value) ||
              !s.timestamp
            )
              continue;
            const rows = next[s.id] ?? [];
            if (
              !rows.some(
                (row) => row.timestamp === s.timestamp && row.value === s.value,
              )
            )
              next[s.id] = [...rows, s].slice(-30);
          }
          return next;
        });
      } catch (e) {
        if (!controller.signal.aborted) {
          setError(message(e));
          setObserved([]);
        }
      } finally {
        if (!controller.signal.aborted) {
          setBusy(false);
          timer = setTimeout(poll, 30000);
        }
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [ids, mode, attempt, panelActive, pageVisible]);
  return (
    <article className="source-card source-cosmic">
      <div className="source-card-heading">
        <StatusChip active={selected.length > 0 && observed.length > 0}>
          {selected.length
            ? busy
              ? "Updating"
              : error
                ? "Unavailable"
                : `${selected.length} selected`
            : "Off"}
        </StatusChip>
        {!!selected.length && (
          <div className="source-actions">
            <button onClick={() => setAttempt((v) => v + 1)} disabled={busy}>
              Refresh data
            </button>
            <button onClick={() => setSelected([])}>Turn signals off</button>
          </div>
        )}
      </div>
      <label>
        Access mode
        <select value={access} onChange={(e) => setAccess(e.target.value)}>
          <option value="raw">Raw observation</option>
          <option value="normalized">Normalized control value</option>
          <option disabled={!matchingSonifications.length} value="sonified">
            Sonified · retained mapped renders
          </option>
        </select>
      </label>
      {access === "sonified" && (
        <div>
          <p>
            These are separate authored renders. The source observations remain
            below; playback requires this session’s opt-in.
          </p>
          {matchingSonifications.map((item) => (
            <div key={item.key}>
              <small>
                {item.series} · {item.mode} · mapping {item.mapping}
              </small>
              <audio
                controls
                preload="none"
                src={"/api/owner/generation/audio/" + item.key}
              />
            </div>
          ))}
          {!matchingSonifications.length && (
            <p>
              No matching retained render. Create a mapping in Generation, then
              refresh data here.
            </p>
          )}
        </div>
      )}
      <label htmlFor="cosmo-mode">Observation mode</label>
      <select
        id="cosmo-mode"
        value={mode}
        onChange={(e) => setMode(e.target.value as "live" | "fixture")}
      >
        <option value="live">Live providers</option>
        <option value="fixture">Fixture · recorded example data</option>
      </select>
      {catalogError && (
        <p className="source-error" role="alert">
          {catalogError}
        </p>
      )}
      <div className="signal-options">
        {signals.map((s) => (
          <label className="source-check" key={s.id}>
            <input
              type="checkbox"
              checked={selected.includes(s.id)}
              onChange={(e) =>
                setSelected((list) =>
                  e.target.checked
                    ? [...list, s.id]
                    : list.filter((id) => id !== s.id),
                )
              }
            />
            <span>
              {s.label}
              <small>{s.unit}</small>
            </span>
          </label>
        ))}
      </div>
      {selected.length > 0 && (
        <label>
          Signal for Listening
          <select value={focusId} onChange={(e) => setFocus(e.target.value)}>
            {signals
              .filter((s) => selected.includes(s.id))
              .map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
          </select>
        </label>
      )}
      {!!selected.length && (
        <small className="source-detail">
          {mode === "fixture"
            ? "Recorded fixtures; not current measurements."
            : "Checks providers every 30 seconds. Repeated measurements are not new samples."}{" "}
          {refreshed && `Last checked ${refreshed}.`}
        </small>
      )}
      {error && (
        <p role="alert" className="source-error">
          {error}
        </p>
      )}
      <div className="signal-readings">
        {signals
          .filter((s) => selected.includes(s.id))
          .map((meta) => {
            const s = observed.find((row) => row.id === meta.id);
            const valid =
              typeof s?.value === "number" && Number.isFinite(s.value);
            const stamp = s?.timestamp ? Date.parse(s.timestamp) : NaN;
            const stale =
              Number.isFinite(stamp) &&
              typeof s?.staleAfterSeconds === "number" &&
              Date.now() - stamp > s.staleAfterSeconds * 1000;
            const rows = history[meta.id] ?? [];
            const values = rows.map((row) => row.value as number);
            const min = Math.min(...values),
              max = Math.max(...values);
            return (
              <div className="signal-reading" key={meta.id}>
                <h4>{meta.label}</h4>
                <p className="signal-value">
                  {(() => {
                    const reading =
                      access === "normalized" ? s?.normalized : s?.value;
                    return valid &&
                      typeof reading === "number" &&
                      Number.isFinite(reading)
                      ? reading.toLocaleString(undefined, {
                          maximumFractionDigits: 5,
                        })
                      : "—";
                  })()}{" "}
                  <small>
                    {access === "normalized" ? "0–1 control" : meta.unit}
                  </small>
                </p>
                <small className="source-detail">
                  {!valid
                    ? "No measurement available"
                    : mode === "fixture" || s?.sourceStatus === "fixture-only"
                      ? "Fixture observation"
                      : stale || s?.confidence === "stale"
                        ? "Stale observation"
                        : s?.error
                          ? "Cached observation"
                          : "Provider observation"}
                  {s?.confidence && ` · ${s.confidence} confidence`}
                  {s?.error && ` · ${s.error.slice(0, 240)}`}
                </small>
                {valid &&
                  typeof s?.normalized === "number" &&
                  Number.isFinite(s.normalized) && (
                    <label
                      className="source-detail"
                      title="0–1 mapping supplied by Cosmoaudition; not the physical measurement range"
                    >
                      Normalized control value · {s.normalized.toFixed(3)}
                      <meter min={0} max={1} value={s.normalized} />
                    </label>
                  )}
                {s?.sourceUrl && (
                  <small className="source-detail">
                    <a href={s.sourceUrl} target="_blank" rel="noreferrer">
                      Provider data ↗
                    </a>
                    {s.epistemicStatus && ` · ${s.epistemicStatus}`}
                  </small>
                )}
                {Number.isFinite(stamp) && (
                  <time dateTime={s!.timestamp}>
                    {new Date(stamp).toLocaleString()}
                  </time>
                )}
                {rows.length > 1 ? (
                  <svg
                    viewBox="0 0 300 60"
                    role="img"
                    aria-label={`${meta.label}, ${rows.length} distinct observations; range ${min} to ${max} ${meta.unit}`}
                  >
                    <polyline
                      points={values
                        .map(
                          (v, i) =>
                            `${(i / (values.length - 1)) * 300},${50 - (max === min ? 0.5 : (v - min) / (max - min)) * 40}`,
                        )
                        .join(" ")}
                    />
                  </svg>
                ) : (
                  <div className="signal-wait">
                    {valid
                      ? "Waiting for another distinct measurement"
                      : "Waiting for data"}
                  </div>
                )}
              </div>
            );
          })}
      </div>
      <small className="source-detail">
        Measured or reported values, not acoustic recordings. No sonification or
        listening model runs here.
      </small>
    </article>
  );
}

export function Microphone({
  reset,
  onSourceChange,
}: {
  reset: number;
  onSourceChange: SourceChange;
}) {
  const { choices, choose, sourceMode, catalog } = useKhipu();
  const devices = catalog.devices;
  const device = choices.microphone?.ref || "";
  const setDevice = (value: React.SetStateAction<string>) => {
    const id = typeof value === "function" ? value(device) : value;
    choose("microphone", {
      ref: id,
      label: devices.find((d) => d.id === id)?.label || id,
    });
  };
  const [input, setInput] = useState<Input | null>(null);
  const [systemOutput, setSystemOutput] = useState<{
    status: string;
    reason?: string;
    device?: Device;
  } | null>(null);
  useEffect(() => {
    if (sourceMode !== 3) return;
    let active = true;
    void call("/system-output")
      .then((value) => {
        if (active) setSystemOutput(value);
      })
      .catch(() => {
        if (active)
          setSystemOutput({
            status: "unavailable",
            reason: "System output is unavailable from the listening service.",
          });
      });
    return () => {
      active = false;
    };
  }, [sourceMode, devices]);
  useEffect(() => {
    onSourceChange(
      input?.active && input.state === "receiving" && input.device.id === device
        ? { kind: "microphone", ref: input.id, label: input.device.label }
        : null,
    );
  }, [
    input?.id,
    input?.active,
    input?.state,
    input?.device.label,
    device,
    onSourceChange,
  ]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [monitor, setMonitor] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const session = useRef<string | null>(null);
  const releaseSession = useRef<(() => void) | null>(null);
  const polling = useRef<AbortController | null>(null);
  const context = useRef<AudioContext | null>(null);
  const lastChunk = useRef(-1);
  const nextTime = useRef(0);
  const generation = useRef(0);
  const alive = useRef(true);
  const closeMonitor = () => {
    const audio = context.current;
    context.current = null;
    if (audio) void audio.close();
    setMonitor(false);
    nextTime.current = 0;
  };
  async function stop() {
    generation.current++;
    closeMonitor();
    const id = session.current;
    if (!id) return;
    session.current = null;
    releaseSession.current = null;
    polling.current?.abort();
    setInput(null);
    setBusy(true);
    try {
      await call(`/mic/${id}/stop`, {});
      setError("");
    } catch (e) {
      setError(
        `${message(e)}. Monitoring is muted; the Mac lease stops capture within 45 seconds without updates.`,
      );
    } finally {
      session.current = null;
      setInput(null);
      setBusy(false);
    }
  }
  const lastReset = useRef(reset);
  useEffect(() => {
    if (lastReset.current === reset) return;
    lastReset.current = reset;
    void stop();
  }, [reset]);
  useEffect(() => {
    alive.current = true;
    const release = () => {
      generation.current++;
      releaseSession.current?.();
      session.current = null;
      releaseSession.current = null;
      polling.current?.abort();
      if (context.current) void context.current.close();
      context.current = null;
      if (alive.current) {
        setInput(null);
        setMonitor(false);
        setBusy(false);
      }
    };
    window.addEventListener("pagehide", release);
    window.addEventListener("khipu-workspace-change", release);
    return () => {
      alive.current = false;
      generation.current++;
      release();
      if (context.current) void context.current.close();
      window.removeEventListener("pagehide", release);
      window.removeEventListener("khipu-workspace-change", release);
    };
  }, []);
  async function refresh() {
    setBusy(true);
    setError("");
    try {
      await catalog.refreshDevices();
      setLoaded(true);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!devices.length) return;
    const chosen = devices.find((v) => v.id === device) || devices[0];
    if (chosen && chosen.id !== device)
      choose("microphone", { ref: chosen.id, label: chosen.label });
    setLoaded(true);
  }, [devices, device]);
  async function start(system = false) {
    const selected = system
      ? systemOutput?.device
      : devices.find((d) => d.id === device);
    if (!selected) return;
    if (system)
      choose("microphone", { ref: selected.id, label: selected.label });
    setBusy(true);
    setError("");
    const epoch = ++generation.current;
    try {
      const result = await call<Input>(
        system ? "/system-output/start" : "/mic/start",
        {
          device_id: selected.id,
          device_label: selected.label,
        },
      );
      if (!alive.current || generation.current !== epoch) {
        void call(`/mic/${result.id}/stop`, {}).catch(() => {});
        return;
      }
      lastChunk.current = -1;
      session.current = result.id;
      releaseSession.current = captureKeepaliveCleanup(
        base + `/mic/${result.id}/stop`,
      );
      setInput(result);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!input?.id) return;
    const id = input.id;
    const controller = new AbortController();
    polling.current = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const status = await call<Input>(
          `/mic/${id}/status`,
          {},
          controller.signal,
        );
        if (controller.signal.aborted || session.current !== id) return;
        setInput(status);
        if (status.error) {
          setError(status.error);
          closeMonitor();
          return;
        }
        const audio = context.current;
        if (audio) {
          const pending = status.chunks.filter(
            (c) => c.sequence > lastChunk.current,
          );
          for (const chunk of pending.slice(-3)) {
            const data = await requestBytes(
              base + `/mic/${encodeURIComponent(id)}/chunks/${chunk.sequence}`,
              {
                signal: controller.signal,
                limit: 16 * 1024 * 1024,
                fallback: "Could not read microphone audio chunk",
              },
            );
            const decoded = await audio.decodeAudioData(
              data.buffer.slice(
                data.byteOffset,
                data.byteOffset + data.byteLength,
              ) as ArrayBuffer,
            );
            if (controller.signal.aborted || context.current !== audio) return;
            const node = audio.createBufferSource();
            node.buffer = decoded;
            node.connect(audio.destination);
            if (
              nextTime.current < audio.currentTime ||
              nextTime.current > audio.currentTime + 8
            )
              nextTime.current = audio.currentTime + 0.1;
            node.start(nextTime.current);
            nextTime.current += decoded.duration;
            lastChunk.current = chunk.sequence;
          }
        } else lastChunk.current = status.chunks.at(-1)?.sequence ?? -1;
      } catch (e) {
        if (!controller.signal.aborted) {
          setError(message(e));
          closeMonitor();
        }
      } finally {
        if (!controller.signal.aborted && session.current === id)
          timer = setTimeout(poll, 1000);
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [input?.id]);
  useEffect(() => {
    if (sourceMode === 3 && !loaded && !busy && !devices.length) void refresh();
  }, [sourceMode, loaded]);
  useEffect(() => {
    if (input?.active && input.device.id !== device) void stop();
  }, [device]);
  const chunk = input?.chunks.at(-1);
  const level = chunk?.rms_dbfs;
  return (
    <article className="source-card">
      <div className="source-card-heading">
        <StatusChip active={input?.state === "receiving"}>
          {input?.state ?? "Closed"}
        </StatusChip>
        <div className="source-actions">
          {!!devices.length && (
            <button
              disabled={busy}
              onClick={() => void (input ? stop() : start())}
            >
              {input ? "Close input" : "Open input"}
            </button>
          )}
          <button disabled={busy || !!input} onClick={() => void refresh()}>
            {busy && !input ? "Working…" : "Refresh Mac inputs"}
          </button>
        </div>
      </div>
      {loaded && !devices.length && (
        <p>
          No audio inputs found on the Mac. Connect your interface, then
          refresh.
        </p>
      )}
      {systemOutput && (
        <div className="source-actions">
          <button
            disabled={busy || !!input || systemOutput.status !== "available"}
            onClick={() => void start(true)}
          >
            What is playing · open system output
          </button>
          <small>
            {systemOutput.status === "available"
              ? "Temporary buffer; record-only memory. Monitoring is disabled."
              : systemOutput.reason}
          </small>
        </div>
      )}
      {!!devices.length && (
        <>
          <label htmlFor="mac-input">Mac audio device</label>
          <select
            id="mac-input"
            value={device}
            disabled={!!input || busy}
            onChange={(e) => setDevice(e.target.value)}
          >
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.label}
              </option>
            ))}
          </select>
          {input?.active && input.source_type !== "system_output" && (
            <div className="source-actions">
              <button
                aria-pressed={monitor}
                onClick={() => {
                  if (monitor) closeMonitor();
                  else if (!context.current) {
                    const audio = new AudioContext();
                    context.current = audio;
                    void audio
                      .resume()
                      .then(() => {
                        if (context.current === audio) setMonitor(true);
                        else void audio.close();
                      })
                      .catch((e) => {
                        if (context.current === audio) {
                          setError(message(e));
                          closeMonitor();
                        } else void audio.close();
                      });
                  }
                }}
              >
                {monitor ? "Mute monitor" : "Monitor audio"}
              </button>
            </div>
          )}
        </>
      )}
      {input && (
        <>
          <label htmlFor="mac-level">
            Input level{" "}
            {typeof level === "number"
              ? `${level.toFixed(1)} dBFS`
              : "· awaiting audio"}
          </label>
          <meter
            id="mac-level"
            min={-60}
            max={0}
            value={
              typeof level === "number"
                ? Math.max(-60, Math.min(0, level))
                : -60
            }
          />
          <small className="source-detail">
            {chunk &&
              `${chunk.sample_rate.toLocaleString()} Hz · ${chunk.channels} channels · captured on the Mac · `}
            {monitor
              ? "Monitoring with a short buffer; use headphones to avoid feedback."
              : "Monitor muted; the Mac input remains open."}{" "}
            Only the latest 20 seconds remain in the input buffer.
          </small>
        </>
      )}
      {error && (
        <p role="alert" className="source-error">
          {error}
        </p>
      )}
    </article>
  );
}

function SourceTrafficClassifier({
  source,
}: {
  source: ListeningSource | null;
}) {
  if (!source) return null;
  const trafficType =
    source.traffic_type || (source.kind === "cosmic" ? "context" : "audio");
  const sourceType =
    source.source_type ||
    (source.kind === "radio"
      ? "temporary_stream"
      : source.kind === "microphone"
        ? "live_input"
        : source.kind === "library"
          ? "library_asset"
          : source.kind === "cosmic"
            ? "nonacoustic_series"
            : "digital_fixture");
  const phase = source.lifecycle_phase || "stream_opened";

  return (
    <div className="source-traffic-classifier">
      <div className="source-traffic-head">
        <div className="source-traffic-tags">
          <span className="traffic-flag" data-present>
            {trafficType === "audio"
              ? "🔊 AUDIO TRAFFIC"
              : trafficType === "context"
                ? "📜 CONTEXT TRAFFIC"
                : "⚙️ CONTROL TRAFFIC"}
          </span>
          <span className="traffic-flag">
            Type: {sourceType.replace(/_/g, " ")}
          </span>
          {source.territory && (
            <span className="traffic-flag">Territory: {source.territory}</span>
          )}
        </div>
        {source.capture_bound_s && (
          <small className="source-traffic-bound">
            Max Capture Bound: {source.capture_bound_s}s
          </small>
        )}
      </div>

      <div className="lifecycle-steps">
        <span className="lifecycle-label">Lifecycle:</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "candidate_discovered" ? "step" : undefined}
        >
          1. Discover Candidate
        </span>
        <span>→</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "stream_opened" ? "step" : undefined}
        >
          2. Open Stream
        </span>
        <span>→</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "window_captured" ? "step" : undefined}
        >
          3. Capture Window
        </span>
        <span>→</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "bytes_retained" ? "step" : undefined}
        >
          4. Retain Bytes
        </span>
      </div>

      {source.reacquisition_notice && (
        <div className="source-reacquisition">
          ⚠️ {source.reacquisition_notice}
        </div>
      )}
    </div>
  );
}

type SourcesView = "radio" | "pools" | "inputs";
const SOURCES_VIEWS = [
  ["radio", "Radio"],
  ["pools", "Pools"],
  ["inputs", "Inputs"],
] as const;

export function SourcesPanel({
  onSourceChange,
  library,
  swarm,
}: {
  onSourceChange: SourceChange;
  library: AudioLibraryState;
  swarm: ReactNode;
}) {
  const {
    choices: sourceChoices,
    choose,
    sourceMode: mode,
    setSourceMode: setMode,
    files,
    setFiles,
    uploadFile,
    removeFile,
    stopUploads,
    options: settings,
    catalog,
  } = useKhipu();
  const libraryKeys = sourceChoices.library?.ref
    ? [sourceChoices.library.ref]
    : [];
  const setLibraryKeys = (keys: string[]) =>
    choose("library", {
      ref: keys[0] || "",
      label: library.items.find((s) => s.key === keys[0])?.title || "Library",
      start_seconds: 0,
    });
  const [error, setError] = useState("");
  const fileFocus =
    files.find((f) => f.path === sourceChoices.file?.ref)?.id || "";
  const setFileFocus = (id: string) => {
    const f = files.find((f) => f.id === id);
    if (f?.path)
      choose("file", { ref: f.path, label: f.name, start_seconds: 0 });
  };
  const [activeSource, setActiveSource] = useState<ListeningSource | null>(
    null,
  );
  const [radioSource, setRadioSource] = useState<ListeningSource | null>(null);
  const [cosmicSource, setCosmicSource] = useState<ListeningSource | null>(
    null,
  );
  const [micSource, setMicSource] = useState<ListeningSource | null>(null);
  const selectedFile = files.find(
    (f) => f.id === fileFocus && f.enabled && f.path,
  );
  useEffect(() => {
    const fileSource: ListeningSource | null = selectedFile?.path
      ? {
          kind: "file",
          ref: selectedFile.path,
          label: selectedFile.name,
          getStartSeconds: () => {
            const player = root.current?.querySelector<HTMLAudioElement>(
              `[data-file="${selectedFile.id}"]`,
            );
            return player && player.readyState > 0 && !player.ended
              ? player.currentTime
              : settings.source.start_seconds;
          },
        }
      : null;
    const presetFile: ListeningSource | null =
      settings.source.kind === "file" &&
      settings.source.ref &&
      !files.some((f) => f.path === settings.source.ref)
        ? {
            kind: "file",
            ref: settings.source.ref,
            label: settings.source.label,
            getStartSeconds: () => settings.source.start_seconds,
          }
        : null;
    const sound = library.items.find((item) => item.key === libraryKeys[0]);
    const librarySource: ListeningSource | null = sound
      ? {
          kind: "library",
          ref: sound.key,
          label: sound.title.slice(0, 256),
          getStartSeconds: () => {
            const player = root.current?.querySelector<HTMLAudioElement>(
              `[data-sound="${sound.key}"]`,
            );
            return player && player.readyState > 0 && !player.ended
              ? player.currentTime
              : settings.source.start_seconds;
          },
        }
      : null;
    const rawSource = [
      fileSource || presetFile,
      settings.source.kind === "radio" &&
      settings.source.ref.startsWith("radio_")
        ? {
            kind: "radio" as const,
            ref: settings.source.ref,
            label: settings.source.label,
          }
        : radioSource,
      cosmicSource,
      micSource,
      librarySource,
      null,
      settings.source.kind === "simulated" && settings.source.ref
        ? {
            kind: "simulated" as const,
            ref: settings.source.ref,
            label: settings.source.label,
            getStartSeconds: () => settings.source.start_seconds,
          }
        : null,
    ][mode];
    const resolved = resolveSourceMetadata(rawSource);
    setActiveSource(resolved);
    onSourceChange(resolved);
  }, [
    mode,
    selectedFile?.id,
    selectedFile?.path,
    selectedFile?.name,
    radioSource,
    cosmicSource,
    micSource,
    library.items,
    sourceChoices.library?.ref,
    sourceChoices.radio?.ref,
    sourceChoices.file?.ref,
    sourceChoices.file?.start_seconds,
    sourceChoices.library?.start_seconds,
    settings.source.kind,
    settings.source.ref,
    settings.source.label,
    settings.source.start_seconds,
    onSourceChange,
  ]);
  const [reset, setReset] = useState(0);
  const [poolsView, setPoolsView] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const selector =
      mode === 4
        ? `[data-sound="${libraryKeys[0]}"]`
        : mode === 0
          ? `[data-file="${fileFocus}"]`
          : null;
    const player = selector
      ? root.current?.querySelector<HTMLAudioElement>(selector)
      : null;
    if (
      player?.readyState &&
      player.paused &&
      Math.abs(player.currentTime - settings.source.start_seconds) > 0.1
    )
      player.currentTime = Math.min(
        settings.source.start_seconds,
        Number.isFinite(player.duration)
          ? player.duration
          : settings.source.start_seconds,
      );
  }, [
    mode,
    sourceChoices.library?.ref,
    fileFocus,
    settings.source.start_seconds,
  ]);
  async function upload(list: FileList | File[]) {
    for (const file of Array.from(list)) {
      try {
        const result = await uploadFile(file);
        choose("file", {
          ref: result.path,
          label: file.name,
          start_seconds: 0,
        });
        library.refresh();
      } catch (e) {
        setError(message(e));
      }
    }
  }
  function stopAll() {
    setLibraryKeys([]);
    root.current?.querySelectorAll("audio").forEach((player) => player.pause());
    stopUploads();
    setReset((v) => v + 1);
  }
  const enabledFiles = files.filter((f) => f.enabled).length;
  // Sources' three views (DESIGN.md §6): Radio and Inputs open the source console at their
  // kind, which still offers every kind; Pools holds the pools and the pool remote.
  const view: SourcesView = poolsView
    ? "pools"
    : mode === 3
      ? "inputs"
      : "radio";
  const chooseView = (next: SourcesView) => {
    setPoolsView(next === "pools");
    if (next === "radio") setMode(1);
    if (next === "inputs") setMode(3);
  };
  return (
    <div className="sources-workspace" ref={root}>
      <Segmented
        label="Sources"
        value={view}
        options={SOURCES_VIEWS}
        onChange={chooseView}
      />
      {(error || catalog.error) && (
        <p role="alert" className="source-error">
          {error || catalog.error}{" "}
          <button
            onClick={() => {
              setError("");
              catalog.refresh();
            }}
          >
            Retry connection
          </button>
        </p>
      )}
      {!catalog.loaded && !catalog.error && (
        <p role="status">Connecting to source services…</p>
      )}
      {poolsView && (
        <>
          <PoolsPanel />
          <ArrivalsPanel />
        </>
      )}
      <div hidden={poolsView}>
        <SignalExpansion />
        <LocalObservationSources />
        <SourceTrafficClassifier source={activeSource} />
        <div className="source-console">
          <SourceDial value={mode} onChange={setMode} />
          <div className="source-module">
            <div
              id="source-module-0"
              role="region"
              aria-label={sourceModes[0]}
              hidden={mode !== 0}
            >
              <article className="source-card">
                <div className="source-card-heading">
                  <StatusChip active={enabledFiles > 0}>
                    {enabledFiles} enabled
                  </StatusChip>
                  <button onClick={stopAll}>Stop source inputs</button>
                </div>
                {settings.source.ref &&
                  settings.source.kind === "file" &&
                  !files.some((f) => f.path === settings.source.ref) && (
                    <small className="source-detail">
                      Selected file from preset:{" "}
                      <strong>{settings.source.label}</strong>
                    </small>
                  )}
                <label
                  className="source-drop"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (catalog.uploads) void upload(e.dataTransfer.files);
                  }}
                >
                  <span>Choose audio files or drop them here</span>
                  <small>
                    WAV, MP3, FLAC, OGG, M4A · up to 12 files · 64 MiB each ·
                    uploaded to the Mac
                  </small>
                  <input
                    type="file"
                    multiple
                    accept="audio/*,.wav,.flac,.mp3,.ogg,.m4a,.aiff"
                    disabled={!catalog.uploads}
                    onChange={(e) => {
                      if (e.target.files) void upload(e.target.files);
                      e.target.value = "";
                    }}
                  />
                </label>
                {catalog.loaded && !catalog.uploads && (
                  <p>Connect Oída to upload files to the Mac.</p>
                )}
                <div className="source-files">
                  {files.map((file) => (
                    <div className="source-file" key={file.id}>
                      <div className="source-file-heading">
                        <label className="source-check">
                          <input
                            type="checkbox"
                            checked={file.enabled}
                            disabled={!file.path}
                            onChange={(e) => {
                              const enabled = e.target.checked;
                              if (!enabled)
                                root.current
                                  ?.querySelector<HTMLAudioElement>(
                                    `[data-file="${file.id}"]`,
                                  )
                                  ?.pause();
                              setFiles((rows) =>
                                rows.map((row) =>
                                  row.id === file.id
                                    ? { ...row, enabled }
                                    : row,
                                ),
                              );
                            }}
                          />
                          <span>{file.name}</span>
                        </label>
                        <small className="source-detail">
                          {file.state}
                          {file.path &&
                            (file.enabled ? " · enabled" : " · off")}
                        </small>
                        <button
                          aria-label={`Remove ${file.name}`}
                          onClick={() => removeFile(file.id)}
                        >
                          Remove
                        </button>
                      </div>
                      <audio
                        data-file={file.id}
                        onSeeked={(e) => {
                          if (file.path === sourceChoices.file?.ref)
                            choose("file", {
                              start_seconds: e.currentTarget.currentTime,
                            });
                        }}
                        src={file.url}
                        controls
                        preload="metadata"
                        aria-label={`Preview ${file.name}`}
                        onPlay={(e) => {
                          if (!file.enabled) e.currentTarget.pause();
                        }}
                        onError={() =>
                          setFiles((rows) =>
                            rows.map((row) =>
                              row.id === file.id
                                ? {
                                    ...row,
                                    error:
                                      "This browser cannot preview this audio format. The Mac upload may still be usable.",
                                  }
                                : row,
                            ),
                          )
                        }
                      />
                      <div className="source-actions">
                        <label className="source-check">
                          <input
                            type="checkbox"
                            onChange={(e) => {
                              const player =
                                root.current?.querySelector<HTMLAudioElement>(
                                  `[data-file="${file.id}"]`,
                                );
                              if (player) player.loop = e.target.checked;
                            }}
                          />
                          Loop preview
                        </label>
                        {file.path && (
                          <label className="source-check">
                            <input
                              type="radio"
                              name="listening-file"
                              checked={selectedFile?.id === file.id}
                              disabled={!file.enabled}
                              onChange={() => setFileFocus(file.id)}
                            />
                            Use for Listening
                          </label>
                        )}
                        {file.path && (
                          <details>
                            <summary>Local source location</summary>
                            <code>{file.path}</code>
                          </details>
                        )}
                      </div>
                      {file.error && (
                        <p className="source-error" role="alert">
                          {file.error}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </article>
            </div>
            <div
              id="source-module-1"
              role="region"
              aria-label={sourceModes[1]}
              hidden={mode !== 1}
            >
              <Radio
                stations={catalog.radios}
                reset={reset}
                onSourceChange={setRadioSource}
                refreshCatalog={catalog.refresh}
              />
            </div>
            <div
              id="source-module-2"
              role="region"
              aria-label={sourceModes[2]}
              hidden={mode !== 2}
            >
              <Cosmic
                library={library}
                signals={catalog.signals}
                catalogError={catalog.cosmoError}
                reset={reset}
                onSourceChange={setCosmicSource}
              />
            </div>
            <div
              id="source-module-3"
              role="region"
              aria-label={sourceModes[3]}
              hidden={mode !== 3}
            >
              <Microphone reset={reset} onSourceChange={setMicSource} />
            </div>
            <div
              id="source-module-4"
              role="region"
              aria-label={sourceModes[4]}
              hidden={mode !== 4}
            >
              <article className="source-card">
                <small className="source-detail">
                  Choose a stored sound to feed Listening; listening uses the
                  window from the player’s position.
                </small>
                <AudioJukebox
                  library={library}
                  selected={libraryKeys}
                  onSelect={setLibraryKeys}
                  single
                  onPosition={(key, seconds) => {
                    if (key === sourceChoices.library?.ref)
                      choose("library", { start_seconds: seconds });
                  }}
                />
              </article>
            </div>
            <div
              id="source-module-5"
              role="region"
              aria-label={sourceModes[5]}
              hidden={mode !== 5}
            >
              {swarm}
            </div>
            <div
              id="source-module-6"
              role="region"
              aria-label={sourceModes[6]}
              hidden={mode !== 6}
            >
              <SimulatedSignals />
            </div>
          </div>
        </div>
        <div className="control-actions">
          {mode !== 0 && <button onClick={stopAll}>Stop source inputs</button>}
          {catalog.cosmoError && (
            <button onClick={() => catalog.refresh()}>
              Retry signal catalog
            </button>
          )}
        </div>
      </div>
      <Help summary="About Sources">
        <p>
          Sources prepares and monitors inputs; it never listens by itself. Open
          several signals, preview audio and inspect incoming data; they stay
          open as you move through the station. Uploads use Oída’s decoder and
          remain on the Mac; removing an entry does not delete the file. Radio
          relays only the five configured stations. Mac inputs enumerate the
          audio devices of the Mac running Oída; monitoring is muted until
          requested. Swarm runs up to three bounded loops; Discovery has its own
          controls in Run.
        </p>
      </Help>
    </div>
  );
}
