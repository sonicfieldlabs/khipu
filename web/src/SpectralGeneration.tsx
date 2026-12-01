import { useState } from "react";
import { request } from "./api";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";

type Selection = {
  record_ref: string;
  series_id?: string;
  series_sha256?: string;
  view_id?: string;
  view_sha256?: string;
  frame?: number;
  channel?: number;
  partials?: number;
  mode?: string;
  input_range?: number[];
  frequency_range?: number[];
  resampling?: string;
  missing_data?: string;
};
type Source = {
  kind: string;
  label: string;
  selection: Selection;
  unit?: string;
  points?: number;
  mode?: string;
  shape?: number[];
};
export function SpectralGeneration() {
  const [loaded, setLoaded] = useState(false);
  const [selected, setSelected] = useState("");
  const [selection, setSelection] = useState<Selection | null>(null);
  const [rate, setRate] = useState(44100);
  const [duration, setDuration] = useState(2);
  const [gain, setGain] = useState(0.2);
  const [status, setStatus] = useState("");
  const action = usePrivateAction();
  const listing = usePrivateRead<{ sources: Source[] }>({
    key: "spectral-sources",
    enabled: loaded,
    load: (signal) =>
      request("/api/owner/generation/spectral/sources", {
        signal,
        limit: 2 * 1024 * 1024,
        fallback: "Retained numeric sources are unavailable.",
      }),
  });
  const sources = listing.value?.sources ?? [];
  const sourceKey = (source: Source) =>
    JSON.stringify([
      source.kind,
      source.selection.record_ref,
      source.selection.series_id,
      source.selection.series_sha256,
      source.selection.view_id,
      source.selection.view_sha256,
    ]);
  const source = sources.find((source) => sourceKey(source) === selected);
  const busy = action.busy;
  function load() {
    setLoaded(true);
    if (loaded) void listing.refresh().catch(() => {});
  }
  async function render() {
    if (!selection || !source) return;
    await action.run(async (signal) => {
      const result = await request(
        "/api/owner/generation/spectral/" +
          (source.kind === "frame" ? "frame" : "audify"),
        {
          method: "POST",
          signal,
          limit: 2 * 1024 * 1024,
          body: {
            selection,
            sample_rate: rate,
            duration,
            gain,
          },
        },
      );
      signal.throwIfAborted();
      setStatus(
        "Generation job queued: " +
          result.job_id +
          ". Check Jobs and Library for its result; no automatic playback.",
      );
    });
  }
  function update(key: keyof Selection, value: unknown) {
    setSelection((s) => (s ? { ...s, [key]: value } : s));
  }
  return (
    <details className="spectral-generation">
      <summary>Sonify an observation · reconstruct a spectral frame</summary>
      <p>
        These operations create a new sound with a mapping receipt and source
        lineage. They do not create a new observation or listening account.
      </p>
      <button type="button" onClick={() => void load()}>
        Load retained numeric sources
      </button>
      {sources.length > 0 && (
        <label>
          Retained source
          <select
            value={selected}
            onChange={(e) => {
              const key = e.target.value;
              setSelected(key);
              const source = sources.find(
                (source) => sourceKey(source) === key,
              );
              setSelection(source ? structuredClone(source.selection) : null);
            }}
          >
            <option value="">Choose a source</option>
            {sources.map((s) => (
              <option key={sourceKey(s)} value={sourceKey(s)}>
                {s.label} {s.mode ? `(${s.mode})` : ""}
              </option>
            ))}
          </select>
        </label>
      )}
      {selection && source && (
        <div className="generation-parameters">
          {source.kind === "observation" ? (
            <>
              <small>
                {source.points} observations · {source.unit}. Missing values are
                refused. Set an explicit normalization range; a scalar controls
                an oscillator only.
              </small>
              <label>
                Mapping
                <select
                  value={selection.mode}
                  onChange={(e) => update("mode", e.target.value)}
                >
                  <option value="parameter_mapping">
                    Map values to oscillator frequency
                  </option>
                  <option
                    value="direct_audification"
                    disabled={(source.points ?? 0) < 2}
                  >
                    Direct audification
                  </option>
                </select>
              </label>
              <label>
                Time interpolation
                <select
                  value={selection.resampling}
                  onChange={(e) => update("resampling", e.target.value)}
                >
                  <option value="none">No resampling / hold parameter</option>
                  <option value="linear">Explicit linear resampling</option>
                </select>
              </label>
              {(["input_range", "frequency_range"] as const).map((key) => (
                <label key={key}>
                  {key === "input_range"
                    ? "Input range (source units)"
                    : "Frequency range (Hz)"}
                  {[0, 1].map((i) => (
                    <input
                      key={i}
                      aria-label={`${key} ${i === 0 ? "minimum" : "maximum"}`}
                      type="number"
                      step="any"
                      value={selection[key]?.[i] ?? 0}
                      onChange={(e) => {
                        const range = [...(selection[key] ?? [0, 1])];
                        range[i] = e.target.valueAsNumber;
                        update(key, range);
                      }}
                    />
                  ))}
                </label>
              ))}
            </>
          ) : (
            <>
              <small>
                Retained shape: {source.shape?.join(" × ")} (channel, frequency,
                time). Reconstruction discards phase and normalizes magnitude.
              </small>
              {(["frame", "channel", "partials"] as const).map((key) => (
                <label key={key}>
                  {key}
                  <input
                    type="number"
                    min={key === "partials" ? 1 : 0}
                    step={1}
                    value={selection[key]}
                    onChange={(e) => update(key, e.target.valueAsNumber)}
                  />
                </label>
              ))}
            </>
          )}
          <label>
            Output sample rate
            <select
              value={rate}
              onChange={(e) => setRate(Number(e.target.value))}
            >
              {[44100, 48000, 96000, 192000].map((r) => (
                <option key={r} value={r}>
                  {r} Hz
                </option>
              ))}
            </select>
          </label>
          <label>
            Duration (seconds)
            <input
              type="number"
              min={0.1}
              max={30}
              step={0.1}
              value={duration}
              onChange={(e) => setDuration(e.target.valueAsNumber)}
            />
          </label>
          <label>
            Gain
            <input
              type="number"
              min={0}
              max={1}
              step={0.01}
              value={gain}
              onChange={(e) => setGain(e.target.valueAsNumber)}
            />
          </label>
          <button type="button" disabled={busy} onClick={() => void render()}>
            Render new sound
          </button>
        </div>
      )}
      {status && <p role="status">{status}</p>}
      {(action.error || listing.error) && (
        <p role="alert">{action.error || listing.error?.message}</p>
      )}
      {listing.value && !sources.length && (
        <p>No eligible series or retained complex STFT views.</p>
      )}
    </details>
  );
}
