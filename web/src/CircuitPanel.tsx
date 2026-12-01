/**
 * A circuit in Khipu's own pages (N6): the Circuit group in /stack/routing, what a run's circuit
 * can and cannot do (Routing and Loop), and the circuit a chain kept (History).
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useKhipu } from "./KhipuContext";
import { Toggle } from "./Toggle";
import { Help, Reason, StatusChip } from "./ui";
import type { Options } from "./khipuSettings";
import {
  BOUNDS,
  LAYER_WORDS,
  MOVE_WORDS,
  PATTERNS,
  chainCircuit,
  circuitReadiness,
  circuitSettings,
  circuitStations,
  ear,
  initialCircuit,
  loadCircuitScore,
  runMemory,
  type ChainCircuit,
  type CircuitReadiness,
  type CircuitSettings,
  type CircuitStation,
  type RunMemoryView,
} from "./circuit";

const STATE_WORDS: Record<CircuitStation["state"], string> = {
  admitted: "admitted",
  candidate: "candidate",
  unchecked: "terms not read",
  excluded: "excluded",
};

function NumberField({
  label,
  field,
  value,
  onChange,
  disabled,
  step = 1,
  detail,
}: {
  label: string;
  field: keyof typeof BOUNDS;
  value: number;
  onChange: (value: number) => void;
  disabled?: boolean;
  step?: number;
  detail?: string;
}) {
  const [low, high] = BOUNDS[field];
  return (
    <label>
      {label}
      <input
        type="number"
        min={low}
        max={high}
        step={step}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(Number(event.target.value))}
      />
      {detail && <small>{detail}</small>}
    </label>
  );
}

function leaseWords(station: CircuitStation) {
  if (station.lease === true)
    return `held up to ${Math.round((station.lease_seconds ?? 1800) / 60)} min`;
  if (station.lease === false) return "not held";
  return "unknown";
}

/** The stations a circuit may visit, from the registry and Oída's capture sources. */
function StationTable({
  stations,
  chosen,
  onToggle,
  disabled,
}: {
  stations: CircuitStation[];
  chosen: string[];
  onToggle: (id: string) => void;
  disabled: boolean;
}) {
  return (
    <div className="table-wrap circuit-stations">
      <table>
        <caption className="sr-only">
          Stations a circuit may visit, with their terms and capture
        </caption>
        <thead>
          <tr>
            <th scope="col">In circuit</th>
            <th scope="col">Station</th>
            <th scope="col">Terms</th>
            <th scope="col">Capture</th>
            <th scope="col">Window</th>
          </tr>
        </thead>
        <tbody>
          {stations.map((station) => {
            const on = chosen.includes(station.id);
            return (
              <tr key={station.id} aria-selected={on}>
                <td>
                  <input
                    type="checkbox"
                    checked={on}
                    disabled={disabled || (!on && !station.analysis)}
                    aria-label={`${station.name} in the circuit`}
                    onChange={() => onToggle(station.id)}
                  />
                </td>
                <td>
                  <span className="circuit-station-name">{station.name}</span>
                  <small>{station.place}</small>
                </td>
                <td>
                  <StatusChip
                    tone={
                      station.state === "admitted"
                        ? undefined
                        : station.analysis
                          ? "caution"
                          : "alert"
                    }
                  >
                    {station.tier ?? "—"} · {STATE_WORDS[station.state]}
                  </StatusChip>
                  {!station.analysis && station.analysis_reason && (
                    <small>{station.analysis_reason}</small>
                  )}
                </td>
                <td>
                  <StatusChip
                    tone={
                      station.capture === false
                        ? "alert"
                        : station.capture === null
                          ? "muted"
                          : undefined
                    }
                  >
                    {station.capture === true
                      ? "capturable"
                      : station.capture === false
                        ? "not capturable"
                        : "unknown"}
                  </StatusChip>
                </td>
                <td title={station.lease_reason ?? undefined}>
                  <StatusChip
                    tone={
                      station.lease === true
                        ? undefined
                        : station.lease === false
                          ? "muted"
                          : "muted"
                    }
                  >
                    {leaseWords(station)}
                  </StatusChip>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Whether the run's circuit can run as a circuit, and what it will not do. */
export function CircuitReadinessView({
  options,
  title = "What this circuit will do",
}: {
  options: Options;
  title?: string;
}) {
  const [readiness, setReadiness] = useState<CircuitReadiness | null>(null);
  const [error, setError] = useState("");
  const key = useMemo(
    () =>
      JSON.stringify([
        options.circuit,
        options.decision,
        options.source.kind,
        options.source.ref,
      ]),
    [
      options.circuit,
      options.decision,
      options.source.kind,
      options.source.ref,
    ],
  );
  useEffect(() => {
    if (!options.circuit?.enabled) {
      setReadiness(null);
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      circuitReadiness(options, controller.signal)
        .then((value) => {
          setReadiness(
            value &&
              Array.isArray(value.cannot) &&
              Array.isArray(value.will_not)
              ? value
              : null,
          );
          setError("");
        })
        .catch((cause) => {
          if (!controller.signal.aborted) setError((cause as Error).message);
        });
    }, 250);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
    // The key holds what readiness depends on.
  }, [key]);
  if (!options.circuit?.enabled)
    return (
      <p className="source-detail circuit-readiness" data-status="off">
        No circuit: runs listen as configured, without moving between stations.
      </p>
    );
  return (
    <div
      className="circuit-readiness"
      data-status={readiness?.status ?? "unknown"}
      aria-live="polite"
    >
      <p className="circuit-readiness-head">
        <span>{title}</span>
        <StatusChip
          tone={
            readiness?.status === "refused"
              ? "alert"
              : readiness?.status === "limited"
                ? "caution"
                : readiness
                  ? undefined
                  : "muted"
          }
        >
          {readiness
            ? readiness.status === "refused"
              ? "cannot run"
              : readiness.status === "limited"
                ? "runs, with limits"
                : "ready"
            : "checking"}
        </StatusChip>
      </p>
      {error && <p role="alert">{error}</p>}
      {readiness && readiness.cannot.length > 0 && (
        <ul className="circuit-reasons" aria-label="Why it cannot run">
          {readiness.cannot.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      {readiness && readiness.will_not.length > 0 && (
        <ul className="circuit-limits" aria-label="What it will not do">
          {readiness.will_not.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      {readiness?.status === "ready" && (
        <p className="source-detail">
          {readiness.stations.length} station
          {readiness.stations.length === 1 ? "" : "s"}, decided by{" "}
          {readiness.decider?.provider_id ?? "the router"}
          {readiness.decider?.fallback_provider_id
            ? ` (then ${readiness.decider.fallback_provider_id})`
            : ""}
          {readiness.session?.windows
            ? `, a session of ${readiness.session.windows} windows`
            : ", one loop"}
          .
        </p>
      )}
    </div>
  );
}

/** The Circuit group of /stack/routing: the circuit new runs carry. */
export function CircuitGroup({ connected }: { connected: boolean }) {
  const { options, setOptions } = useKhipu();
  const circuit = options.circuit ?? initialCircuit;
  const [stations, setStations] = useState<CircuitStation[] | null>(null);
  const [oida, setOida] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!connected) return;
    const controller = new AbortController();
    circuitStations(controller.signal)
      .then((value) => {
        // An answer without a station list reads as no stations, never as a crash.
        setStations(Array.isArray(value?.stations) ? value.stations : []);
        setOida(value?.oida_connected !== false);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError((cause as Error).message);
      });
    return () => controller.abort();
  }, [connected]);
  const set = (patch: Partial<CircuitSettings>) =>
    setOptions((current) => ({
      ...current,
      circuit: circuitSettings({
        ...(current.circuit ?? initialCircuit),
        ...patch,
        // An edited circuit is no longer the score that set it.
        score: null,
      }),
    }));
  const toggleStation = (id: string) =>
    set({
      stations: circuit.stations.includes(id)
        ? circuit.stations.filter((s) => s !== id)
        : [...circuit.stations, id],
    });
  async function loadScore(chosen?: File) {
    if (!chosen) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const loaded = await loadCircuitScore(await chosen.text());
      setOptions((current) => ({
        ...current,
        source: {
          ...current.source,
          ...(loaded.options.source as Partial<Options["source"]>),
        },
        decision: {
          ...current.decision,
          ...(loaded.options.decision as Partial<Options["decision"]>),
          limits: {
            ...current.decision.limits,
            ...((loaded.options.decision.limits ?? {}) as object),
          },
        },
        memory: loaded.options.memory as Options["memory"],
        retention_mode: loaded.options
          .retention_mode as Options["retention_mode"],
        circuit: circuitSettings(loaded.options.circuit),
      }));
      setNotice(
        `Loaded “${loaded.title}” (${loaded.purpose}, policy ${loaded.policy_sha256.slice(0, 12)}…). The source, the router and the circuit are set; nothing has started.`,
      );
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
      if (file.current) file.current.value = "";
    }
  }
  const decision = options.decision;
  return (
    <section
      className="situated-subsection circuit-group"
      aria-labelledby="routing-circuit-title"
    >
      <h3 id="routing-circuit-title">Circuit</h3>
      <Toggle
        label="Run new loops as a circuit"
        shared
        detail="A routed loop over live stations: it may hear a window again, sound, and move on"
        checked={circuit.enabled}
        disabled={!connected}
        onChange={(value) => set({ enabled: value })}
      />
      {circuit.score && (
        <p className="source-detail">
          Set by the score “{circuit.score.title}” · policy{" "}
          <code>{circuit.score.policy_sha256.slice(0, 12)}</code>. Editing a
          field leaves the score.
        </p>
      )}
      <div className="situated-grid circuit-grid">
        <label>
          Pattern
          <select
            value={circuit.pattern}
            disabled={!connected}
            onChange={(event) =>
              set({ pattern: event.target.value as CircuitSettings["pattern"] })
            }
          >
            {PATTERNS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <small>
            {PATTERNS.find(([value]) => value === circuit.pattern)?.[2]}
          </small>
        </label>
        <NumberField
          label="Depth"
          field="max_depth"
          value={circuit.max_depth}
          disabled={!connected}
          onChange={(value) => set({ max_depth: value })}
          detail="How far it may go into one window: focus, correct, sound."
        />
        <NumberField
          label="Dwell, at least"
          field="dwell_min"
          value={circuit.dwell_min}
          disabled={!connected}
          onChange={(value) => set({ dwell_min: value })}
        />
        <NumberField
          label="Dwell, at most"
          field="dwell_max"
          value={circuit.dwell_max}
          disabled={!connected}
          onChange={(value) => set({ dwell_max: value })}
          detail="Listenings at one station before it moves on."
        />
        <NumberField
          label="Cooldown"
          field="cooldown"
          value={circuit.cooldown}
          disabled={!connected}
          onChange={(value) => set({ cooldown: value })}
          detail="Windows before it returns to a station."
        />
        <NumberField
          label="Failures in a row"
          field="max_failures"
          value={circuit.max_failures}
          disabled={!connected}
          onChange={(value) => set({ max_failures: value })}
          detail="A station that fails is cooled; this many in a row end the loop."
        />
        <NumberField
          label="Session windows"
          field="session_windows"
          value={circuit.session_windows}
          disabled={!connected}
          onChange={(value) => set({ session_windows: value })}
          detail="0 is one loop. A session chains loops until it has heard this many new windows."
        />
        <NumberField
          label="Session hours"
          field="session_hours"
          step={0.5}
          value={circuit.session_hours}
          disabled={!connected}
          onChange={(value) => set({ session_hours: value })}
        />
      </div>
      <Toggle
        label="Sound"
        detail="Answer an account with a small sounding, and listen to it in turn"
        checked={circuit.sounding}
        disabled={!connected}
        onChange={(value) => set({ sounding: value })}
      />
      <Toggle
        label="Speech content"
        detail="Allow routes that transcribe; off, no speaker is transcribed or named"
        checked={circuit.allow_speech_content}
        disabled={!connected}
        onChange={(value) => set({ allow_speech_content: value })}
      />
      <p className="source-detail">
        Decider: {decision.provider_id ?? "none chosen"}
        {decision.fallback === "provider" && decision.fallback_provider_id
          ? `, then ${decision.fallback_provider_id}`
          : ""}{" "}
        (Decision routing, above)
        {decision.enabled ? "" : " · decision routing is off"}.
      </p>
      {stations === null ? (
        <p className="source-detail">
          {connected
            ? "Reading stations…"
            : "Connect Khipu to choose stations."}
        </p>
      ) : (
        <>
          {!oida && (
            <Reason>
              Oída is not connected: capture and held windows are unknown.
            </Reason>
          )}
          <StationTable
            stations={stations}
            chosen={circuit.stations}
            disabled={!connected}
            onToggle={toggleStation}
          />
        </>
      )}
      <CircuitReadinessView options={options} />
      <div className="control-actions">
        <button
          type="button"
          disabled={!connected || busy}
          onClick={() => file.current?.click()}
        >
          Load a circuit score…
        </button>
        <input
          ref={file}
          type="file"
          accept=".md,text/markdown,text/plain"
          hidden
          onChange={(event) => void loadScore(event.target.files?.[0])}
        />
        <small>
          A LISTENING.md with one khipu-circuit-v1 block sets the source, the
          router and the circuit. Nothing starts.
        </small>
      </div>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <Help summary="About circuits">
        <p>
          A circuit is a routed loop over live stations. After each listening
          the router reads the account and chooses: hear the same window again
          with another ear, answer it with a sounding and hear that, or move to
          a new window. A window is held, at most thirty minutes, only where the
          station's terms allow a recording and Oída's capture source declares a
          lease; otherwise it is heard once.
        </p>
        <p>
          A circuit runs only with decision routing on, and its loop follows the
          situated rules in Reasoning (autonomy, loop, generation).
        </p>
      </Help>
    </section>
  );
}

function RunMemoryLine({ sessionId }: { sessionId: string }) {
  const [view, setView] = useState<RunMemoryView | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    runMemory(sessionId, controller.signal)
      .then(setView)
      .catch((cause) => {
        if (!controller.signal.aborted) setError((cause as Error).message);
      });
    return () => controller.abort();
  }, [sessionId]);
  if (error)
    return <p className="source-detail">Run memory unavailable: {error}</p>;
  if (!view) return null;
  const totals = view.memory?.totals ?? {};
  const sources = Object.entries(view.memory?.sources ?? {});
  return (
    <div className="circuit-memory">
      <p className="source-detail">
        Run memory in Akousmata · revision {view.memory?.revision ?? "—"} ·{" "}
        {totals.windows ?? 0} listenings, {totals.steps ?? 0} moves,{" "}
        {sources.length} station{sources.length === 1 ? "" : "s"}
        {view.navigator && (
          <>
            {" · "}
            <a href={view.navigator} target="_blank" rel="noreferrer">
              Open in Akousmata's Runs
            </a>
          </>
        )}
      </p>
    </div>
  );
}

/** The circuit a chain kept: its moves, its held windows and the stations it cooled. */
export function CircuitPath({ chainId }: { chainId: string }) {
  const [view, setView] = useState<ChainCircuit | null>(null);
  const [absent, setAbsent] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setView(null);
    setAbsent(false);
    chainCircuit(chainId, controller.signal)
      .then(setView)
      .catch(() => {
        if (!controller.signal.aborted) setAbsent(true);
      });
    return () => controller.abort();
  }, [chainId]);
  if (absent || !view) return null;
  return (
    <section className="circuit-path" aria-labelledby={`circuit-${chainId}`}>
      <h4 id={`circuit-${chainId}`}>Circuit</h4>
      <p className="source-detail">
        {view.memory.windows ?? "—"} new window
        {view.memory.windows === 1 ? "" : "s"}, {view.memory.listenings ?? "—"}{" "}
        listenings · {view.rules.pattern?.replace("_", " ") ?? "—"}, dwell{" "}
        {view.rules.dwell_min}–{view.rules.dwell_max}, cooldown{" "}
        {view.rules.cooldown}
        {view.score ? ` · score “${view.score.title}”` : ""}
        {view.ended.step_bound ? " · reached its step bound" : ""}
        {view.ended.session_bound ? " · the session heard its windows" : ""}
      </p>
      {view.session && (
        <p className="source-detail">
          Session of {view.session.chains.length} loop
          {view.session.chains.length === 1 ? "" : "s"}:{" "}
          {view.session.ended_by ?? "running"}.
        </p>
      )}
      <div className="table-wrap">
        <table className="circuit-moves">
          <caption className="sr-only">The circuit's moves</caption>
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Move</th>
              <th scope="col">Layer</th>
              <th scope="col">Ear</th>
              <th scope="col">Confidence</th>
              <th scope="col">Decider</th>
              <th scope="col">Station</th>
              <th scope="col">Why</th>
            </tr>
          </thead>
          <tbody>
            {view.moves.map((move) => (
              <tr key={move.index}>
                <td className="num">{move.index + 1}</td>
                <td>
                  {MOVE_WORDS[move.move ?? ""] ?? move.action}
                  {move.held && <small>held window</small>}
                  {move.sounding?.model && <small>{move.sounding.model}</small>}
                  {move.status && move.status !== "complete" && (
                    <StatusChip tone="caution">{move.status}</StatusChip>
                  )}
                </td>
                <td>{LAYER_WORDS[move.layer ?? ""] ?? "—"}</td>
                <td>{ear(move.ear)}</td>
                <td>{move.confidence ?? "—"}</td>
                <td>{move.decider ?? "—"}</td>
                <td>{move.station_label ?? move.station ?? "—"}</td>
                <td className="circuit-why">
                  {move.reasoning ?? "—"}
                  {move.alternative_reading && (
                    <small>Alternative: {move.alternative_reading}</small>
                  )}
                  {move.released && (
                    <small>Window released: {move.released}</small>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {view.held_windows.length > 0 && (
        <p className="source-detail">
          Held windows: {view.held_windows.length}, heard{" "}
          {view.held_windows.reduce((n, w) => n + w.listenings, 0)} times in
          all;{" "}
          {view.held_windows.every((w) => w.audio_deleted)
            ? "every one deleted at its end"
            : "not every deletion was confirmed"}
          .
        </p>
      )}
      {view.station_failures.length > 0 && (
        <ul className="circuit-limits" aria-label="Stations that failed">
          {view.station_failures.map((failure, index) => (
            <li key={index}>
              {failure.station}: {failure.error} · cooled until window{" "}
              {failure.cooled_until_window}
            </li>
          ))}
        </ul>
      )}
      {view.memory.session_id && (
        <RunMemoryLine sessionId={view.memory.session_id} />
      )}
    </section>
  );
}
