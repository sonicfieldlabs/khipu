import { useEffect, useMemo, useRef, useState } from "react";
import { request, scoped } from "./api";
import { Scope } from "./Scope";
import { SequencerEditor } from "./SequencerEditor";
import { Help, StatusChip } from "./ui";
import type {
  AgentSourceSpec,
  CosmicSourceSpec,
  DestinationSpec,
  EngineSnapshot,
  LFOSourceSpec,
  ModulationCatalog,
  ModulationCatalogEntry,
  ModulationPlan,
  PreviewResponse,
  RandomSourceSpec,
  RouteSpec,
  SampleRecord,
  SourceSpec,
} from "./modulation";

const api = scoped("/api/owner/modulation/", "Modulation request unavailable");

const HORIZONS: [number, string][] = [
  [60, "60 s"],
  [600, "10 min"],
  [3600, "1 h"],
];

const COSMIC_FALLBACK = [
  { id: "noaa_swpc_solar_wind_speed", label: "Solar wind speed", unit: "km/s" },
  { id: "noaa_swpc_magnetic_field", label: "Magnetic field", unit: "nT" },
  { id: "noaa_swpc_planetary_k_index", label: "Planetary K index", unit: "" },
  { id: "nasa_jpl_close_approaches", label: "Close approaches", unit: "" },
  { id: "nasa_jpl_fireballs", label: "Fireballs", unit: "" },
];

const RADIO_FALLBACK = [
  { id: "somafm", name: "SomaFM" },
  { id: "fmr", name: "FMR" },
  { id: "fip", name: "FIP" },
  { id: "rrr", name: "Triple R" },
  { id: "rnz", name: "RNZ National" },
];

const WAVEFORMS: [LFOSourceSpec["waveform"], string][] = [
  ["sine", "∿ sine"],
  ["triangle", "△ triangle"],
  ["saw", "◺ saw"],
  ["ramp_down", "◝ ramp down"],
  ["square", "⊓ square"],
  ["sample_hold", "⊔ sample & hold"],
];

const SOURCE_LABELS: Record<SourceSpec["type"], string> = {
  cosmic: "Cosmic",
  lfo: "LFO",
  random: "Random",
  sequencer: "Sequencer",
  agent: "Agent",
};

export function ModulationPanel({
  modulation,
  onChange,
  catalog,
  baseOptions,
  permissions,
  live,
  bound,
  busy,
}: {
  modulation: ModulationPlan;
  onChange: (value: ModulationPlan) => void;
  catalog: ModulationCatalog | null;
  baseOptions: Record<string, unknown> | null;
  /**
   * The bound plan's permissions and boundaries. The preview resolves options
   * under exactly these, so the Resolved column cannot promise a change the run
   * would refuse.
   */
  permissions: { allow_generation: boolean; limits: Record<string, unknown> };
  live: Record<string, EngineSnapshot> | null;
  /** Which plan this section edits, so the scopes follow that program's engine. */
  bound: "loop" | number;
  busy: boolean;
}) {
  const [horizon, setHorizon] = useState(60);
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [presetName, setPresetName] = useState("");
  const [presets, setPresets] = useState<{ id: string; name: string }[]>([]);
  const [preset, setPreset] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const destinations = useMemo<ModulationCatalogEntry[]>(() => {
    const base = catalog?.destinations ?? [];
    const table = catalog?.parameters ?? {};
    // Depth one: a source that is itself modulated cannot modulate another.
    const modulatedTargets = new Set(
      modulation.routes
        .filter((route) => route.destination.startsWith("modulation."))
        .map((route) => route.destination.split(".")[1]),
    );
    const parameterEntries: ModulationCatalogEntry[] = [];
    for (const source of modulation.sources) {
      if (modulatedTargets.has(source.id)) continue;
      const rows = table[source.type] ?? {};
      for (const [param, [min, max]] of Object.entries(rows)) {
        if (
          typeof (source as unknown as Record<string, unknown>)[param] !==
          "number"
        )
          continue;
        parameterEntries.push({
          id: `modulation.${source.id}.${param}`,
          shape: "number",
          group: "Modulation",
          label: `${source.id} · ${param.replaceAll("_", " ")}`,
          min,
          max,
        });
      }
    }
    return [...base, ...parameterEntries];
  }, [catalog, modulation.sources, modulation.routes]);
  const choices = catalog?.choices;
  const appliedByDestination = useMemo(() => {
    const map: Record<string, { to: unknown; reason?: string }> = {};
    for (const change of preview?.applied ?? [])
      map[change.destination] = { to: change.to };
    for (const skip of preview?.skipped ?? [])
      map[skip.destination] = { to: null, reason: skip.reason };
    return map;
  }, [preview]);

  const patch = (changes: Partial<ModulationPlan>) =>
    onChange({ ...modulation, ...changes });
  const patchSource = (id: string, changes: Partial<SourceSpec>) =>
    patch({
      sources: modulation.sources.map((source) =>
        source.id === id ? ({ ...source, ...changes } as SourceSpec) : source,
      ),
    });
  const patchRoute = (id: string, changes: Partial<RouteSpec>) =>
    patch({
      routes: modulation.routes.map((route) =>
        route.id === id ? { ...route, ...changes } : route,
      ),
    });

  const addSource = (type: SourceSpec["type"], variant?: "envelope") => {
    const base = Math.max(
      0,
      ...modulation.sources.map((s) => Number(s.id.match(/\d+$/)?.[0] ?? 0)),
    );
    const id = `${type}-${base + 1}`;
    const seed: SourceSpec =
      type === "lfo"
        ? {
            type: "lfo",
            id,
            waveform: "sine",
            period_seconds: 60,
            period_steps: null,
            phase: 0,
            pulse_width: 0.5,
            seed: 0,
          }
        : type === "random"
          ? {
              type: "random",
              id,
              distribution: "uniform",
              seed: 0,
              rate_every_steps: 1,
              rate_every_seconds: null,
              smoothing: 0,
              walk_step: 0.1,
            }
          : type === "sequencer"
            ? variant === "envelope"
              ? {
                  type: "sequencer",
                  id,
                  values: [0, 0.5, 1],
                  step_length_steps: null,
                  step_length_seconds: 10,
                  loop: "once_hold",
                  interpolate: "linear",
                  swing: 0,
                }
              : {
                  type: "sequencer",
                  id,
                  values: [0, 0.5, 1],
                  step_length_steps: 1,
                  step_length_seconds: null,
                  loop: "forward",
                  interpolate: "none",
                  swing: 0,
                }
            : type === "cosmic"
              ? {
                  type: "cosmic",
                  id,
                  signal_id: COSMIC_FALLBACK[0].id,
                  mode: "live",
                  field: "normalized",
                  range_min: 0,
                  range_max: 1,
                  hold_stale: true,
                  max_age_seconds: 300,
                }
              : {
                  type: "agent",
                  id,
                  kind: "function",
                  expression: "clamp(stagnant_cycles / 2, 0, 1)",
                  every_n_steps: 1,
                  fallback: 0.5,
                };
    patch({ sources: [...modulation.sources, seed] });
  };

  const addRoute = () => {
    if (!modulation.sources.length || !destinations.length) return;
    patch({
      routes: [
        ...modulation.routes,
        {
          id: `route-${modulation.routes.length + 1}-${Date.now().toString(36)}`,
          source_id: modulation.sources[0].id,
          destination: destinations[0].id,
          amount: 1,
          offset: 0,
          curve: "lin",
          slew_seconds: 0,
          mode: "set",
          gate: 0.5,
          edge: "level",
          hold_samples: 1,
          combine: "sum",
          options: null,
        },
      ],
    });
  };

  const duplicateRoute = (id: string) => {
    const route = modulation.routes.find((r) => r.id === id);
    if (!route) return;
    const copy = {
      ...route,
      id: `${route.id}-copy-${Date.now().toString(36)}`,
    };
    const at = modulation.routes.findIndex((r) => r.id === id);
    const routes = [...modulation.routes];
    routes.splice(at + 1, 0, copy);
    patch({ routes });
  };

  const moveRoute = (id: string, to: number) => {
    const from = modulation.routes.findIndex((r) => r.id === id);
    if (from < 0 || to < 0 || to >= modulation.routes.length || from === to)
      return;
    const routes = [...modulation.routes];
    routes.splice(to, 0, routes.splice(from, 1)[0]);
    patch({ routes });
  };

  const destination = (id: string): DestinationSpec | undefined =>
    destinations.find((d) => d.id === id);

  const routeOptionsFor = (route: RouteSpec): string[] => {
    const target = destination(route.destination);
    if (!target) return [];
    if (target.options?.length) return target.options;
    if (route.destination === "source.ref") {
      // The list is one kind; the card's kind decides which catalog list applies.
      return sourceRefOptions(route);
    }
    return [];
  };

  /**
   * Which signals a `source.ref` route may offer. The kind comes from the owner
   * catalogs Khipu already read — a library key is one GERM knows, a signal
   * is one Cosmoaudition lists — rather than from the shape of the string. A ref
   * the catalogs do not know is kept so an existing route never loses an option.
   */
  const refCatalog = useMemo(() => {
    const radios = choices?.radios?.length ? choices.radios : RADIO_FALLBACK;
    const signals = choices?.cosmic_signals?.length
      ? choices.cosmic_signals
      : COSMIC_FALLBACK;
    return {
      library: (choices?.library ?? []).map((item) => item.key),
      radio: radios.map((station) => station.id),
      cosmic: signals.map((signal) => signal.id),
    };
  }, [choices]);

  const refKind = (ref: string): "library" | "radio" | "cosmic" | null => {
    if (refCatalog.library.includes(ref)) return "library";
    if (refCatalog.cosmic.includes(ref)) return "cosmic";
    if (refCatalog.radio.includes(ref)) return "radio";
    // A retained sound the catalog has not listed is still a library key.
    return /^[0-9a-f]{64}$/.test(ref) ? "library" : null;
  };

  const sourceRefOptions = (route: RouteSpec): string[] => {
    const known = route.options ?? [];
    const kinds = new Set(known.map(refKind).filter(Boolean));
    const kind = kinds.size === 1 ? [...kinds][0] : null;
    if (!kind) return known;
    const listed = refCatalog[kind];
    return [...listed, ...known.filter((ref) => !listed.includes(ref))];
  };

  const routeRefsLabels = (): Record<string, string> => {
    const labels: Record<string, string> = {};
    for (const item of choices?.library ?? []) labels[item.key] = item.title;
    for (const item of choices?.radios?.length
      ? choices.radios
      : RADIO_FALLBACK)
      labels[item.id] = item.name;
    for (const item of choices?.cosmic_signals?.length
      ? choices.cosmic_signals
      : COSMIC_FALLBACK)
      labels[item.id] = item.label;
    return labels;
  };

  // -- preview ------------------------------------------------------------
  // The request body is the only thing the preview depends on. Fingerprinting it
  // keeps a parent re-render, which hands down fresh object identities, from
  // asking Khipu to recompute a curve that has not changed.
  const previewBody = useMemo(
    () =>
      JSON.stringify({
        modulation,
        plan_limits: permissions,
        horizon_seconds: horizon,
        resolution: 160,
        ...(baseOptions ? { base_options: baseOptions } : {}),
      }),
    [modulation, permissions, horizon, baseOptions],
  );
  const previewTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (previewTimer.current) clearTimeout(previewTimer.current);
    if (!modulation.sources.length) {
      setPreview(null);
      return;
    }
    previewTimer.current = setTimeout(() => {
      request<PreviewResponse>("/api/owner/modulation/preview", {
        body: JSON.parse(previewBody),
      })
        .then((value) => {
          setPreview(value);
          setError("");
        })
        .catch((e) => setError((e as Error).message));
    }, 400);
    return () => {
      if (previewTimer.current) clearTimeout(previewTimer.current);
    };
    // `previewBody` already carries every input the request depends on.
  }, [previewBody, modulation.sources.length]);

  useEffect(() => {
    api<{ id: string; name: string }[]>("presets")
      .then(setPresets)
      .catch(() => setPresets([]));
  }, []);

  const savePreset = async () => {
    if (!presetName.trim()) return;
    try {
      const saved = await api("presets", {
        body: {
          id: preset || crypto.randomUUID(),
          name: presetName.trim(),
          modulation,
        },
      });
      setPresets((rows) => [
        saved,
        ...rows.filter((row) => row.id !== saved.id),
      ]);
      setPreset(saved.id);
      setNotice("Modulation preset saved on this Mac.");
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const deletePreset = async () => {
    if (!preset) return;
    try {
      await api(`presets/${encodeURIComponent(preset)}/delete`, { body: {} });
      setPresets((rows) => rows.filter((row) => row.id !== preset));
      setPreset("");
      setNotice("Modulation preset deleted from this Mac.");
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const applyPreset = (id: string) => {
    setPreset(id);
    const saved = presets.find((row) => row.id === id) as
      { id: string; name: string; modulation?: ModulationPlan } | undefined;
    if (saved?.modulation) onChange(saved.modulation);
  };

  // -- live scopes --------------------------------------------------------
  /**
   * The engine this section is watching. With a Swarm running, three programs
   * report at once; the scopes must follow the plan on screen rather than
   * whichever engine happened to be listed first. Swarm children are named
   * `swarm-<request>-<n>`.
   */
  const liveProgram: EngineSnapshot | null = useMemo(() => {
    const active = Object.entries(live ?? {}).filter(
      ([, snapshot]) => snapshot.enabled,
    );
    if (!active.length) return null;
    if (typeof bound === "number") {
      const suffix = `-${bound + 1}`;
      const agent = active.find(
        ([id]) => id.startsWith("swarm-") && id.endsWith(suffix),
      );
      return agent ? agent[1] : null;
    }
    const loop = active.find(([id]) => !id.startsWith("swarm-"));
    return loop ? loop[1] : null;
  }, [live, bound]);
  const liveHistory: Record<string, SampleRecord[]> = useMemo(() => {
    const map: Record<string, SampleRecord[]> = {};
    for (const sample of liveProgram?.history ?? [])
      (map[sample.source_id] ??= []).push(sample);
    return map;
  }, [liveProgram]);

  const scopeValues = (id: string): (number | null)[] => {
    const liveSamples = liveHistory[id];
    if (liveSamples?.length) return liveSamples.slice(-60).map((s) => s.value);
    if (preview) {
      const curve = preview.sources.find((source) => source.source_id === id);
      if (curve) return curve.points.map((point) => point.value);
    }
    return [];
  };

  const statusNow = (id: string) => {
    const liveSamples = liveHistory[id];
    return liveSamples?.length
      ? liveSamples[liveSamples.length - 1].status
      : undefined;
  };

  const staleNow = (id: string) => {
    const liveSamples = liveHistory[id];
    return Boolean(
      liveSamples?.length && liveSamples[liveSamples.length - 1].stale,
    );
  };

  const chipState = !modulation.enabled
    ? "Off"
    : `${modulation.routes.length} route${modulation.routes.length === 1 ? "" : "s"}`;

  return (
    <div className="modulation-panel">
      <div className="control-presets">
        <div className="mod-master">
          <button
            type="button"
            role="switch"
            aria-checked={modulation.enabled}
            className="binary-toggle"
            disabled={busy}
            onClick={() => patch({ enabled: !modulation.enabled })}
          >
            <span className="toggle-track" aria-hidden="true">
              <span />
            </span>
            <span>Modulation {modulation.enabled ? "on" : "off"}</span>
          </button>
          <StatusChip active={modulation.enabled}>{chipState}</StatusChip>
          {liveProgram && (
            <StatusChip active>Live · {liveProgram.program_id}</StatusChip>
          )}
        </div>
        <div
          className="mod-horizon"
          role="radiogroup"
          aria-label="Preview horizon"
        >
          {HORIZONS.map(([seconds, label]) => (
            <button
              key={seconds}
              type="button"
              role="radio"
              aria-checked={horizon === seconds}
              disabled={busy}
              onClick={() => setHorizon(seconds)}
            >
              {label}
            </button>
          ))}
        </div>
        <label>
          Presets
          <select
            value={preset}
            onChange={(event) => applyPreset(event.target.value)}
          >
            <option value="">Custom modulation</option>
            {presets.map((row) => (
              <option key={row.id} value={row.id}>
                {row.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Preset name
          <input
            value={presetName}
            onChange={(event) => setPresetName(event.target.value)}
            maxLength={80}
            placeholder="Name this modulation"
          />
        </label>
        <button disabled={busy || !presetName.trim()} onClick={savePreset}>
          Save preset
        </button>
        <button
          disabled={busy || !preset}
          onClick={() => void deletePreset()}
          aria-label="Delete the selected modulation preset"
        >
          Delete preset
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {catalog?.unavailable?.length ? (
        <p role="status">
          <small>
            Could not read {catalog.unavailable.join(", ")}. Options from those
            owners are missing, not empty — reload once they answer.
          </small>
        </p>
      ) : null}

      <div className="mod-rack">
        {modulation.sources.map((source) => (
          <article className="mod-card" key={source.id}>
            <header>
              <strong>{SOURCE_LABELS[source.type]}</strong>
              <span className="mod-value">
                {scopeValues(source.id).length > 0 &&
                  (() => {
                    const values = scopeValues(source.id);
                    const last = values[values.length - 1];
                    const status = statusNow(source.id);
                    return (
                      <span>
                        {last == null ? "—" : last.toFixed(2)}
                        {status && status !== "applied" && (
                          <small
                            className="status-chip"
                            data-tone={status === "held" ? "muted" : "alert"}
                          >
                            {status}
                          </small>
                        )}
                        {staleNow(source.id) && !status && (
                          <small className="status-chip" data-tone="alert">
                            stale
                          </small>
                        )}
                      </span>
                    );
                  })()}
              </span>
              <button
                aria-label={`Remove ${source.id}`}
                disabled={busy}
                onClick={() =>
                  patch({
                    sources: modulation.sources.filter(
                      (s) => s.id !== source.id,
                    ),
                    routes: modulation.routes.filter(
                      (r) =>
                        r.source_id !== source.id &&
                        !r.destination.startsWith(`modulation.${source.id}.`),
                    ),
                  })
                }
              >
                ×
              </button>
            </header>
            <Scope
              values={scopeValues(source.id)}
              stale={staleNow(source.id)}
            />
            <SourceControls
              source={source}
              choices={choices}
              busy={busy}
              onChange={(changes) => patchSource(source.id, changes)}
            />
          </article>
        ))}
        {modulation.sources.length < 8 && (
          <div className="mod-add">
            <span>Add source</span>
            {(
              [
                ["lfo", "LFO", undefined],
                ["random", "Random", undefined],
                ["sequencer", "Sequencer", undefined],
                ["sequencer", "Envelope", "envelope"],
                ["cosmic", "Cosmic signal", undefined],
                ["agent", "Agent", undefined],
              ] as [SourceSpec["type"], string, "envelope" | undefined][]
            ).map(([type, label, variant]) => (
              <button
                key={label}
                disabled={busy}
                onClick={() => addSource(type, variant)}
              >
                {label}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="table-wrap">
        <table className="mod-routes">
          <caption className="sr-only">
            Routes from sources to destinations
          </caption>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col">Destination</th>
              <th scope="col">Mapping</th>
              <th scope="col">Options</th>
              <th scope="col">Resolved</th>
              <th scope="col">
                <span className="sr-only">Row actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {modulation.routes.map((route, index) => (
              <tr key={route.id}>
                <td>
                  <select
                    aria-label={`Source for ${route.id}`}
                    value={route.source_id}
                    disabled={busy}
                    onChange={(event) =>
                      patchRoute(route.id, { source_id: event.target.value })
                    }
                  >
                    {modulation.sources.map((source) => (
                      <option key={source.id} value={source.id}>
                        {source.id}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  <select
                    aria-label={`Destination for ${route.id}`}
                    value={route.destination}
                    disabled={busy}
                    onChange={(event) =>
                      patchRoute(route.id, {
                        destination: event.target.value,
                        options: null,
                      })
                    }
                  >
                    {[
                      "Program",
                      "Modulation",
                      "Discovery",
                      "Source",
                      "Listening",
                      "Attention",
                      "Reasoning",
                      "Generation",
                    ].map((group) => {
                      const rows = destinations.filter(
                        (d) => d.group === group,
                      );
                      if (!rows.length) return null;
                      return (
                        <optgroup key={group} label={group}>
                          {rows.map((row) => (
                            <option key={row.id} value={row.id}>
                              {row.label}
                              {row.requires === "generation" ? " ·" : ""}
                            </option>
                          ))}
                        </optgroup>
                      );
                    })}
                  </select>
                </td>
                <td>
                  <MappingControls
                    route={route}
                    target={destination(route.destination)}
                    busy={busy}
                    onChange={(changes) => patchRoute(route.id, changes)}
                  />
                </td>
                <td>
                  <RouteOptions
                    route={route}
                    target={destination(route.destination)}
                    options={routeOptionsFor(route)}
                    labels={routeRefsLabels()}
                    busy={busy}
                    onChange={(changes) => patchRoute(route.id, changes)}
                  />
                </td>
                <td className="mod-resolved">
                  <ResolvedCell
                    target={destination(route.destination)}
                    applied={appliedByDestination[route.destination]}
                  />
                </td>
                <td className="mod-route-actions">
                  <button
                    aria-label={`Move route ${index + 1} up`}
                    disabled={busy || index === 0}
                    onClick={() => moveRoute(route.id, index - 1)}
                  >
                    ↑
                  </button>
                  <button
                    aria-label={`Move route ${index + 1} down`}
                    disabled={busy || index === modulation.routes.length - 1}
                    onClick={() => moveRoute(route.id, index + 1)}
                  >
                    ↓
                  </button>
                  <button
                    aria-label={`Duplicate route ${index + 1}`}
                    disabled={busy}
                    onClick={() => duplicateRoute(route.id)}
                  >
                    ⧉
                  </button>
                  <button
                    aria-label={`Remove route ${index + 1}`}
                    disabled={busy}
                    onClick={() =>
                      patch({
                        routes: modulation.routes.filter(
                          (r) => r.id !== route.id,
                        ),
                      })
                    }
                  >
                    ×
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="control-actions">
        <button
          disabled={busy || !modulation.sources.length || !destinations.length}
          onClick={addRoute}
        >
          Add route
        </button>
      </div>

      {preview?.options && (
        <p className="mod-next" role="status">
          Next step would listen to{" "}
          <strong>
            {stringOf(
              (preview.options as { source?: { label?: string } }).source
                ?.label,
            )}
          </strong>{" "}
          with{" "}
          <strong>
            {stringOf(
              (preview.options as { source?: { route_preset?: string } }).source
                ?.route_preset,
            )}
          </strong>
          {(() => {
            const source = (
              preview.options as {
                source?: { listening_mode?: string | null; seconds?: number };
              }
            ).source;
            return (
              <>
                {source?.listening_mode ? (
                  <>
                    {" "}
                    / <strong>{source.listening_mode}</strong>
                  </>
                ) : null}
                {source?.seconds ? (
                  <>
                    {" "}
                    for <strong>{source.seconds}s</strong>
                  </>
                ) : null}
              </>
            );
          })()}{" "}
          · attention:{" "}
          {Object.entries(
            (preview.options as { attention?: Record<string, boolean> })
              .attention ?? {},
          )
            .filter(([, on]) => on)
            .map(([key]) => key.replaceAll("_", " "))
            .join(", ") || "none"}{" "}
          · generation {(preview.options as { generation?: string }).generation}
          {(preview.skipped ?? []).length > 0 && (
            <small>
              {" "}
              · skipped:{" "}
              {(preview.skipped ?? []).map((s) => s.reason).join("; ")}
            </small>
          )}
        </p>
      )}

      <Help summary="About modulation">
        <p>
          Modulation changes the options of the next admitted step —
          control-rate at action boundaries, never audio-rate inside a
          listening. A source produces a value 0–1; a route maps it onto one
          destination. Everything is clamped to the destination's range and the
          loop's permissions; a refused change is recorded as skipped, never
          silently applied.
        </p>
        <p>
          Cosmic values are observations with a clock and a staleness, not
          sound. Reading one is a data read like polling Signals, cached for ten
          seconds and never charged to the plan's budget. Given the same plan
          and seeds the sequence replays identically; cosmic readings are the
          exception and are marked stale when old or held.
        </p>
        <p>
          A signal route may reorder one kind of source — radios, library sounds
          or cosmic signals — but never change the kind, and never at all when
          the boundaries set original-source territory.
        </p>
        {preview?.steps_basis && (
          <p>
            Sources counted in steps are previewed with {preview.steps_basis}. A
            step lasts as long as its listening takes, which only the run knows.
          </p>
        )}
      </Help>
    </div>
  );
}

function stringOf(value: unknown): string {
  return typeof value === "string" ? value : "—";
}

function SourceControls({
  source,
  choices,
  busy,
  onChange,
}: {
  source: SourceSpec;
  choices: ModulationCatalog["choices"] | undefined;
  busy: boolean;
  onChange: (changes: Partial<SourceSpec>) => void;
}) {
  if (source.type === "lfo")
    return <LFOControls spec={source} busy={busy} onChange={onChange} />;
  if (source.type === "random")
    return <RandomControls spec={source} busy={busy} onChange={onChange} />;
  if (source.type === "sequencer")
    return (
      <SequencerEditor spec={source} onChange={(patch) => onChange(patch)} />
    );
  if (source.type === "cosmic")
    return (
      <CosmicControls
        spec={source}
        choices={choices}
        busy={busy}
        onChange={onChange}
      />
    );
  return <AgentControls spec={source} busy={busy} onChange={onChange} />;
}

function LFOControls({
  spec,
  busy,
  onChange,
}: {
  spec: LFOSourceSpec;
  busy: boolean;
  onChange: (changes: Partial<SourceSpec>) => void;
}) {
  return (
    <>
      <fieldset className="mod-waveforms" disabled={busy}>
        <legend className="sr-only">Waveform</legend>
        {WAVEFORMS.map(([value, label]) => (
          <label key={value} data-checked={spec.waveform === value}>
            <input
              type="radio"
              name={`wave-${spec.id}`}
              checked={spec.waveform === value}
              onChange={() => onChange({ waveform: value })}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <div className="control-grid">
        <label>
          Period
          <span className="seq-length">
            <input
              type="number"
              min={0.25}
              max={spec.period_steps != null ? 64 : 86400}
              step={0.25}
              value={spec.period_steps ?? spec.period_seconds ?? 60}
              disabled={busy}
              onChange={(event) =>
                onChange(
                  spec.period_steps != null
                    ? { period_steps: Number(event.target.value) }
                    : { period_seconds: Number(event.target.value) },
                )
              }
            />
            <select
              aria-label={`Period unit for ${spec.id}`}
              value={spec.period_steps != null ? "steps" : "seconds"}
              disabled={busy}
              onChange={(event) =>
                onChange(
                  event.target.value === "steps"
                    ? { period_seconds: null, period_steps: 4 }
                    : { period_seconds: 60, period_steps: null },
                )
              }
            >
              <option value="seconds">seconds</option>
              <option value="steps">steps</option>
            </select>
          </span>
        </label>
        <label>
          Phase · {spec.phase.toFixed(2)}
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={spec.phase}
            disabled={busy}
            onChange={(event) =>
              onChange({ phase: Number(event.target.value) })
            }
          />
        </label>
        {spec.waveform === "square" && (
          <label>
            Pulse width · {spec.pulse_width.toFixed(2)}
            <input
              type="range"
              min={0.05}
              max={0.95}
              step={0.05}
              value={spec.pulse_width}
              disabled={busy}
              onChange={(event) =>
                onChange({ pulse_width: Number(event.target.value) })
              }
            />
          </label>
        )}
        {spec.waveform === "sample_hold" && (
          <label>
            Seed
            <input
              type="number"
              min={0}
              max={4294967294}
              value={spec.seed}
              disabled={busy}
              onChange={(event) =>
                onChange({ seed: Number(event.target.value) || 0 })
              }
            />
          </label>
        )}
      </div>
    </>
  );
}

function RandomControls({
  spec,
  busy,
  onChange,
}: {
  spec: RandomSourceSpec;
  busy: boolean;
  onChange: (changes: Partial<SourceSpec>) => void;
}) {
  return (
    <div className="control-grid">
      <label>
        Distribution
        <select
          value={spec.distribution}
          disabled={busy}
          onChange={(event) =>
            onChange({
              distribution: event.target
                .value as RandomSourceSpec["distribution"],
            })
          }
        >
          <option value="uniform">Uniform</option>
          <option value="gaussian">Gaussian</option>
          <option value="walk">Walk</option>
        </select>
      </label>
      <label>
        Seed
        <input
          type="number"
          min={0}
          max={4294967294}
          value={spec.seed}
          disabled={busy}
          onChange={(event) =>
            onChange({ seed: Number(event.target.value) || 0 })
          }
        />
      </label>
      <label>
        Rate
        <span className="seq-length">
          <input
            type="number"
            min={spec.rate_every_steps != null ? 1 : 0.25}
            max={spec.rate_every_steps != null ? 64 : 86400}
            step={spec.rate_every_steps != null ? 1 : 0.25}
            value={spec.rate_every_steps ?? spec.rate_every_seconds ?? 1}
            disabled={busy}
            onChange={(event) =>
              onChange(
                spec.rate_every_steps != null
                  ? { rate_every_steps: Number(event.target.value) }
                  : { rate_every_seconds: Number(event.target.value) },
              )
            }
          />
          <select
            aria-label={`Rate unit for ${spec.id}`}
            value={spec.rate_every_steps != null ? "steps" : "seconds"}
            disabled={busy}
            onChange={(event) =>
              onChange(
                event.target.value === "steps"
                  ? { rate_every_steps: 1, rate_every_seconds: null }
                  : { rate_every_steps: null, rate_every_seconds: 10 },
              )
            }
          >
            <option value="steps">every N steps</option>
            <option value="seconds">every S seconds</option>
          </select>
        </span>
      </label>
      <label>
        Smoothing · {spec.smoothing.toFixed(2)}
        <input
          type="range"
          min={0}
          max={0.99}
          step={0.01}
          value={spec.smoothing}
          disabled={busy}
          onChange={(event) =>
            onChange({ smoothing: Number(event.target.value) })
          }
        />
      </label>
      {spec.distribution === "walk" && (
        <label>
          Walk step · {spec.walk_step.toFixed(2)}
          <input
            type="range"
            min={0.01}
            max={0.5}
            step={0.01}
            value={spec.walk_step}
            disabled={busy}
            onChange={(event) =>
              onChange({ walk_step: Number(event.target.value) })
            }
          />
        </label>
      )}
    </div>
  );
}

function CosmicControls({
  spec,
  choices,
  busy,
  onChange,
}: {
  spec: CosmicSourceSpec;
  choices: ModulationCatalog["choices"] | undefined;
  busy: boolean;
  onChange: (changes: Partial<SourceSpec>) => void;
}) {
  const listed = choices?.cosmic_readings?.length
    ? choices.cosmic_readings
    : choices?.cosmic_signals?.length
      ? choices.cosmic_signals
      : COSMIC_FALLBACK;
  // A plan saved before 24 September may name a provider; keep it selectable as written.
  const signals = listed.some((signal) => signal.id === spec.signal_id)
    ? listed
    : [
        { id: spec.signal_id, label: `${spec.signal_id} (as saved)`, unit: "" },
        ...listed,
      ];
  return (
    <div className="control-grid">
      <label>
        Signal
        <select
          value={spec.signal_id}
          disabled={busy}
          onChange={(event) => onChange({ signal_id: event.target.value })}
        >
          {signals.map((signal) => (
            <option key={signal.id} value={signal.id}>
              {signal.label}
              {signal.unit ? ` (${signal.unit})` : ""}
            </option>
          ))}
        </select>
        <small>Observation, not sound.</small>
      </label>
      <label>
        Field
        <select
          value={spec.field}
          disabled={busy}
          onChange={(event) =>
            onChange({ field: event.target.value as CosmicSourceSpec["field"] })
          }
        >
          <option value="normalized">Normalized 0–1</option>
          <option value="value">Observed value</option>
        </select>
      </label>
      {spec.field === "value" && (
        <>
          <label>
            Range min
            <input
              type="number"
              value={spec.range_min}
              disabled={busy}
              onChange={(event) =>
                onChange({ range_min: Number(event.target.value) })
              }
            />
          </label>
          <label>
            Range max
            <input
              type="number"
              value={spec.range_max}
              disabled={busy}
              onChange={(event) =>
                onChange({ range_max: Number(event.target.value) })
              }
            />
          </label>
        </>
      )}
      <label>
        Hold stale
        <select
          value={spec.hold_stale ? "hold" : "fresh"}
          disabled={busy}
          onChange={(event) =>
            onChange({ hold_stale: event.target.value === "hold" })
          }
        >
          <option value="hold">Hold last value</option>
          <option value="fresh">Refuse stale (fresh only)</option>
        </select>
      </label>
      <label>
        Max age (seconds)
        <input
          type="number"
          min={1}
          max={86400}
          value={spec.max_age_seconds}
          disabled={busy}
          onChange={(event) =>
            onChange({ max_age_seconds: Number(event.target.value) || 300 })
          }
        />
      </label>
      <label>
        Uncertainty output
        <input
          type="number"
          min={0}
          max={1}
          step={0.01}
          placeholder="None (no dispatch)"
          value={spec.uncertainty_output ?? ""}
          disabled={busy}
          onChange={(event) =>
            onChange({
              uncertainty_output:
                event.target.value === ""
                  ? null
                  : Math.max(0, Math.min(1, Number(event.target.value))),
            })
          }
        />
      </label>
    </div>
  );
}

const AGENT_PRESETS: [string, string][] = [
  ["Stagnation ramp", "clamp(stagnant_cycles / 3, 0, 1)"],
  ["Budget saver", "iff(budget.used / budget.max > 0.8, 0, 1)"],
  ["Novelty pulse", "clamp(relations.new_last_step / 2, 0, 1)"],
];

type Validation = {
  ok: boolean;
  error?: string;
  column?: number | null;
  names?: string[];
  characters?: number;
};

function AgentControls({
  spec,
  busy,
  onChange,
}: {
  spec: AgentSourceSpec;
  busy: boolean;
  onChange: (changes: Partial<SourceSpec>) => void;
}) {
  const [validation, setValidation] = useState<Validation | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      api<Validation>("agent/validate", {
        body: { expression: spec.expression },
      })
        .then(setValidation)
        .catch((e) =>
          setValidation({ ok: false, error: (e as Error).message }),
        );
    }, 350);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [spec.expression]);
  return (
    <div className="control-grid">
      <label>
        Expression
        <select
          aria-label={`Expression presets for ${spec.id}`}
          value=""
          disabled={busy}
          onChange={(event) => {
            if (event.target.value)
              onChange({ expression: event.target.value });
          }}
        >
          <option value="">Expression presets…</option>
          {AGENT_PRESETS.map(([name, expression]) => (
            <option key={name} value={expression}>
              {name}
            </option>
          ))}
        </select>
        <textarea
          rows={2}
          maxLength={400}
          value={spec.expression}
          disabled={busy}
          placeholder="clamp(1 - relations.new_last_step / 3, 0, 1)"
          onChange={(event) => onChange({ expression: event.target.value })}
        />
        {validation &&
          (validation.ok ? (
            <small>
              Reads: {(validation.names || []).join(", ") || "nothing yet"} ·{" "}
              {validation.characters} characters
            </small>
          ) : (
            <small role="alert">
              {validation.error || "Expression refused"}
            </small>
          ))}
      </label>
      <label>
        Evaluate every
        <input
          type="number"
          min={1}
          max={8}
          value={spec.every_n_steps}
          disabled={busy}
          onChange={(event) =>
            onChange({ every_n_steps: Number(event.target.value) || 1 })
          }
        />
        <small>steps · the value is held in between</small>
      </label>
      <label>
        Fallback · {spec.fallback.toFixed(2)}
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={spec.fallback}
          disabled={busy}
          onChange={(event) =>
            onChange({ fallback: Number(event.target.value) })
          }
        />
        <small>Held when the expression cannot be evaluated.</small>
      </label>
    </div>
  );
}

function MappingControls({
  route,
  target,
  busy,
  onChange,
}: {
  route: RouteSpec;
  target: DestinationSpec | undefined;
  busy: boolean;
  onChange: (changes: Partial<RouteSpec>) => void;
}) {
  if (!target) return <small>Choose a destination</small>;
  if (target.shape === "number")
    return (
      <div className="control-grid">
        <label>
          Amount · {route.amount.toFixed(2)}
          <input
            type="range"
            min={-2}
            max={2}
            step={0.05}
            value={route.amount}
            disabled={busy}
            onChange={(event) =>
              onChange({ amount: Number(event.target.value) })
            }
          />
        </label>
        <label>
          Offset · {route.offset.toFixed(2)}
          <input
            type="range"
            min={-1}
            max={1}
            step={0.05}
            value={route.offset}
            disabled={busy}
            onChange={(event) =>
              onChange({ offset: Number(event.target.value) })
            }
          />
        </label>
        <label>
          Curve
          <select
            value={route.curve.startsWith("steps:") ? "steps" : route.curve}
            disabled={busy}
            onChange={(event) =>
              onChange({
                curve:
                  event.target.value === "steps"
                    ? "steps:4"
                    : event.target.value,
              })
            }
          >
            <option value="lin">Linear</option>
            <option value="exp">Exponential</option>
            <option value="log">Logarithmic</option>
            <option value="steps">Steps</option>
          </select>
        </label>
        {route.curve.startsWith("steps:") && (
          <label>
            Levels
            <input
              type="number"
              min={2}
              max={16}
              value={Number(route.curve.slice(6)) || 4}
              disabled={busy}
              onChange={(event) =>
                onChange({ curve: `steps:${Number(event.target.value) || 4}` })
              }
            />
          </label>
        )}
        <label>
          Mode
          <select
            value={route.mode}
            disabled={busy}
            onChange={(event) =>
              onChange({ mode: event.target.value as RouteSpec["mode"] })
            }
          >
            <option value="set">Set</option>
            <option value="add">Add</option>
            <option value="multiply">Multiply</option>
          </select>
        </label>
        <label>
          Slew (seconds)
          <input
            type="number"
            min={0}
            max={600}
            step={0.5}
            value={route.slew_seconds}
            disabled={busy}
            onChange={(event) =>
              onChange({ slew_seconds: Number(event.target.value) || 0 })
            }
          />
        </label>
      </div>
    );
  return (
    <div className="control-grid">
      <label>
        Gate · {route.gate.toFixed(2)}
        <input
          type="range"
          min={0}
          max={1}
          step={0.05}
          value={route.gate}
          disabled={busy}
          onChange={(event) => onChange({ gate: Number(event.target.value) })}
        />
      </label>
      <label>
        Edge
        <select
          value={route.edge}
          disabled={busy}
          onChange={(event) =>
            onChange({ edge: event.target.value as RouteSpec["edge"] })
          }
        >
          <option value="level">Level</option>
          <option value="rising">Rising</option>
          <option value="falling">Falling</option>
          <option value="both">Both edges</option>
        </select>
      </label>
    </div>
  );
}

function RouteOptions({
  route,
  target,
  options,
  labels,
  busy,
  onChange,
}: {
  route: RouteSpec;
  target: DestinationSpec | undefined;
  options: string[];
  labels: Record<string, string>;
  busy: boolean;
  onChange: (changes: Partial<RouteSpec>) => void;
}) {
  if (!target) return null;
  if (target.shape === "text") {
    const phrases = route.options ?? [];
    return (
      <div className="mod-phrases">
        <ol>
          {phrases.map((phrase, index) => (
            <li key={`${phrase}-${index}`}>
              {phrase}
              <button
                aria-label={`Remove phrase ${index + 1}`}
                disabled={busy}
                onClick={() =>
                  onChange({ options: phrases.filter((_, at) => at !== index) })
                }
              >
                ×
              </button>
            </li>
          ))}
        </ol>
        <input
          maxLength={200}
          disabled={busy || phrases.length >= 16}
          placeholder="Add a phrase"
          onKeyDown={(event) => {
            if (event.key !== "Enter") return;
            const value = event.currentTarget.value.trim();
            if (!value) return;
            onChange({ options: [...phrases, value] });
            event.currentTarget.value = "";
            event.preventDefault();
          }}
        />
      </div>
    );
  }
  if (target.shape !== "choice") return null;
  const chosen = route.options ?? [];
  return (
    <div className="mod-ordered">
      <ol aria-label={`Ordered options for ${route.id}`}>
        {chosen.map((option, index) => (
          <li key={option}>
            {index + 1}. {labels[option] || option}
            <button
              aria-label={`Remove ${labels[option] || option}`}
              disabled={busy}
              onClick={() =>
                onChange({ options: chosen.filter((_, at) => at !== index) })
              }
            >
              ×
            </button>
          </li>
        ))}
      </ol>
      <select
        aria-label={`Add an option to ${route.id}`}
        value=""
        disabled={busy || !options.length}
        onChange={(event) => {
          if (!event.target.value) return;
          onChange({ options: [...chosen, event.target.value] });
        }}
      >
        <option value="">Add an option…</option>
        {options
          .filter((option) => !chosen.includes(option))
          .map((option) => (
            <option key={option} value={option}>
              {labels[option] || option}
            </option>
          ))}
      </select>
    </div>
  );
}

function ResolvedCell({
  target,
  applied,
}: {
  target: DestinationSpec | undefined;
  applied?: { to: unknown; reason?: string };
}) {
  if (!target) return <small>—</small>;
  if (applied?.reason) return <small>skipped: {applied.reason}</small>;
  if (applied && applied.to != null) {
    if (target.shape === "number")
      return <span>{Number(applied.to).toLocaleString()}</span>;
    if (typeof applied.to === "boolean")
      return <span>{applied.to ? "on" : "off"}</span>;
    return <span>{String(applied.to)}</span>;
  }
  return <small>—</small>;
}
