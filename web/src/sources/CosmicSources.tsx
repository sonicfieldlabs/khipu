import { useEffect, useRef, useState } from "react";
import type { AudioLibraryState } from "../AudioLibrary";
import type { Signal } from "../catalog";
import { useKhipu } from "../KhipuContext";
import type { SourceChange } from "../listeningSource";
import { usePanelActive } from "../PanelActivity";
import { StatusChip } from "../ui";
import { usePrivateRead } from "../usePrivateRead";
import { callSource, sourceErrorMessage } from "./sourcesApi";

export function LocalObservationSources() {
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
    load: (signal) => callSource("/local-observations", undefined, signal),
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

export function Cosmic({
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
        const snapshot = await callSource<{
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
          setError(sourceErrorMessage(e));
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
