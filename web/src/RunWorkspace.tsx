import { ConfirmDialog } from "./ConfirmDialog";
import { RunRoles, ReviewSteps, StageSummary } from "./DirectRoles";
import { Operation } from "./HarnessHistory";
import { useHarnesses } from "./HarnessControls";
import {
  budgetProblem,
  directProblem,
  directRoles,
  changeToOwner,
} from "./harness";
import { ExternalPermissions } from "./ExternalPermissions";
import { TransportToolbar, type Configuration } from "./TransportToolbar";
import { PanelActivity, usePanelActive } from "./PanelActivity";
import EvalPresets from "./benchmark/Presets";
import { ApertureControl } from "./AcousticsPanel";
import { CurrentModels } from "./CurrentModels";
import { lazy, Suspense } from "react";
const ModelsPanel = lazy(() =>
  import("./ModelsPanel").then((m) => ({ default: m.ModelsPanel })),
);
import { modelRoutingUI } from "./features";
import { EffectivePlanPreview } from "./EffectivePlanPreview";
import { catalogueState } from "./catalogueState";
import { EcologyControls } from "./EcologyControls";
import {
  clampDuration,
  initial,
  listeningModelPatch,
  maximumDuration,
  minimumDuration,
  selectGenerator,
  type GenerationModel,
  type Options,
  type Source,
  type RetentionMode,
} from "./khipuSettings";
import { GenerationModels } from "./GenerationModels";
import { ListeningWindow } from "./ListeningWindow";
import { soundLabel } from "./AudioLibrary";
import { scoped } from "./api";
import {
  useKhipuFeed,
  useStackVisible,
  stackVisible,
  refreshKhipuFeed,
} from "./useKhipuFeed";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useTransientNotice } from "./useTransientNotice";
import type { AudioLibraryState, Sound } from "./AudioLibrary";
import { Toggle } from "./Toggle";
import { ReasoningPath } from "./ReasoningHistory";
import { DiscoveryPanel } from "./DiscoveryPanel";
import { isProgramPlan, useControlPrograms } from "./ControlPrograms";
import { useKhipu } from "./KhipuContext";
import { choiceName, sourceChoices } from "./sourceChoices";
import { Reason, SectionHeading, StatusChip } from "./ui";
import { openStackSection } from "./stackSections";
const ModulationPanel = lazy(() =>
  import("./ModulationPanel").then((m) => ({ default: m.ModulationPanel })),
);
import {
  emptyModulation,
  type EngineSnapshot,
  type ModulationPlan,
} from "./modulation";
export type { Options } from "./khipuSettings";
export type Run = {
  id: string;
  created_at: string;
  updated_at?: string;
  status: string;
  stage: string;
  error: string | null;
  cleanup_note?: string;
  options: Options;
  steps: { stage: string; at: string; detail: string }[];
  results: {
    record_id?: string;
    summary?: string;
    direct_inquiries?: { operation: string; effective_model: string }[];
    reasoning_answer?: string;
    reasoner?: { provider_id: string; model_id: string };
    reasoning_chain?: any;
    generation_jobs?: { job_id: string; status: string }[];
    sounds?: Sound[];
  };
};
export type Preset = { id: string; name: string; options: Options };
const api = scoped("");
const active = (r: Run) => ["running", "stopping"].includes(r.status);
type Target = "quick" | "discovery" | "chain" | "loop" | "swarm";
const targets: [Target, string][] = [
  ["quick", "Quick Setup"],
  ["discovery", "Discovery"],
  ["chain", "Chain"],
  ["loop", "Loop"],
  ["swarm", "Swarm"],
];
const kinds: Source["kind"][] = [
  "file",
  "radio",
  "cosmic",
  "microphone",
  "library",
];
export default function RunWorkspace({
  children,
  library,
  visited,
  expandLibrary,
  onMemoryChange,
  section,
}: {
  children: (swarm: ReactNode) => ReactNode;
  library: AudioLibraryState;
  visited: ReadonlySet<string>;
  expandLibrary: () => void;
  onMemoryChange: (recordId: string | null) => void;
  stackPanels: string[];
  /** The section this view shows (DESIGN.md §7); the others stay mounted and hidden. */
  section: string;
}) {
  const {
    options,
    setOptions,
    ownerDefaults,
    uploadFile,
    sourceMode,
    setSourceMode,
    choices: sourceChoicesSaved,
    flushReasoning,
    syncStatus,
    catalog,
  } = useKhipu();
  const { models, routes, modalities, providers, devices, radios, signals } =
    catalog;
  const feed = useKhipuFeed();
  const activeQuickSetup = useStackVisible() && section === "listening-run";
  const [runDetail, setRunDetail] = useState<Run | null>(null);
  const [resultsOpen, setResultsOpen] = useState(false);
  const [selectedRun, setSelectedRun] = useState(""),
    [preset, setPreset] = useState(""),
    [name, setName] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useTransientNotice();
  const [reasoningModels, setReasoningModels] = useState<
    { id: string; name: string }[]
  >([]);
  const [mode, setMode] = useState<"run" | "chain" | "loop" | "discovery">(
    "run",
  );
  const discoveryDraft = useRef<{
    value: unknown;
    apply: (value: any) => void;
  } | null>(null);
  const discoveryRun = useRef<(() => Promise<void>) | null>(null);
  const [startedRuns, setStartedRuns] = useState<Run[]>([]);
  const runs = useMemo<Run[]>(() => {
    const listed: Run[] = feed.data?.control?.runs ?? [];
    const fresh = startedRuns.filter((r) => !listed.some((v) => v.id === r.id));
    return [...fresh, ...listed];
  }, [feed.data, startedRuns]);
  const presets = useMemo<Preset[]>(
    () => feed.data?.control?.presets ?? [],
    [feed.data],
  );
  const connectionError = feed.error;
  useEffect(() => {
    if (sourceMode === 5) setMode("run");
  }, [sourceMode]);
  // Opening Discovery, Chain or Loop from a link also makes it the run target, once.
  useEffect(() => {
    if (["chain", "loop", "discovery"].includes(section))
      setMode(section as "chain" | "loop" | "discovery");
    // Only the section the page opened on selects a target.
  }, []);
  const [modulationTarget, setModulationTarget] = useState<"loop" | number>(
    "loop",
  );
  const route = routes.find((r) => r.id === options.source.route_preset);
  const selectedListeningModel = options.source.audio_model
    ? models.find(
        (m) =>
          m.audio_model?.deployment_id ===
          options.source.audio_model?.deployment_id,
      )
    : models.find((m) => m.id === options.source.model_id);
  const listeningReady =
    options.source.kind === "cosmic" ||
    (!!route &&
      (!route.moss_passes?.length || !!selectedListeningModel?.available));
  const program = useControlPrograms(
    options,
    presets,
    (value) => {
      setOptions(value);
      setMode("run");
      openStackSection("listening-run");
    },
    // Swarm copies Quick Setup only once it could run.
    {
      routes,
      models,
      modalities,
      ready: listeningReady && !!options.source.ref,
    },
    (index) => {
      setModulationTarget(index);
      openStackSection("modulation");
    },
  );
  const boundAgent =
    modulationTarget === "loop" ? null : program.agents[modulationTarget];
  const boundModulation: {
    value: ModulationPlan;
    set: (value: ModulationPlan) => void;
    /** The plan the preview resolves against: the Loop's, or the bound agent's. */
    baseOptions: Options | null;
    permissions: { allow_generation: boolean; limits: Record<string, unknown> };
  } =
    modulationTarget === "loop"
      ? {
          value: program.modulation,
          set: program.setModulation,
          baseOptions: program.firstLoopStep,
          permissions: program.loopPermissions,
        }
      : {
          value:
            boundAgent?.modulation &&
            typeof boundAgent.modulation.enabled === "boolean" &&
            Array.isArray(boundAgent.modulation.sources)
              ? { ...emptyModulation(), ...boundAgent.modulation }
              : emptyModulation(),
          set: (value) => program.patchModulation?.(modulationTarget, value),
          baseOptions: boundAgent?.steps?.[0] ?? null,
          permissions: {
            allow_generation: Boolean(boundAgent?.allow_generation),
            limits: boundAgent?.limits ?? {},
          },
        };
  useEffect(() => {
    if (!activeQuickSetup || options.reasoning_harness) return;
    const c = new AbortController();
    setReasoningModels([]);
    api(
      "/api/owner/reasoning/models?provider_id=" +
        encodeURIComponent(options.provider_id),
      {
        signal: c.signal,
      },
    )
      .then((v) => {
        if (!c.signal.aborted) setReasoningModels(v.models ?? []);
      })
      .catch((e) => {
        if (!c.signal.aborted) setError((e as Error).message);
      });
    return () => c.abort();
  }, [options.provider_id, options.reasoning_harness, activeQuickSetup]);
  const requestRef = useRef<{ fingerprint: string; id: string } | null>(null);
  const row = runs.find((r) => r.id === selectedRun) || runs[0];
  const run =
    runDetail?.id === row?.id && runDetail?.updated_at === row?.updated_at
      ? runDetail
      : row;
  useEffect(() => {
    if (!resultsOpen || !row || !stackVisible()) return;
    const c = new AbortController();
    api(`/api/owner/control/runs/${row.id}`, { signal: c.signal })
      .then(setRunDetail)
      .catch((e) => {
        if (!c.signal.aborted) setError(e.message);
      });
    return () => c.abort();
  }, [row?.id, row?.updated_at, resultsOpen]);
  const running = runs.find(active);
  const notified = useRef(new Set<string>());
  useEffect(() => {
    const listed: Run[] | undefined = feed.data?.control?.runs;
    if (!listed) return;
    let completed: Run | undefined;
    for (const r of listed)
      if (!active(r) && !notified.current.has(r.id)) completed ||= r;
    const initialized = notified.current.size > 0;
    notified.current = new Set(
      listed.map((r) => r.id + (active(r) ? ":active" : "")),
    );
    if (completed && initialized)
      onMemoryChange(completed.results.record_id || null);
  }, [feed.data, onMemoryChange]);
  function patch<K extends keyof Options>(key: K, value: Options[K]) {
    setOptions((o) => ({ ...o, [key]: value }));
  }
  function sourcePatch(value: Partial<Source>) {
    setOptions((o) => ({
      ...o,
      source: {
        ...o.source,
        ...value,
        ...(value.ref !== undefined && value.ref !== o.source.ref
          ? { external: null, allow_external_audio: false }
          : {}),
      },
    }));
  }
  const sourceInitialized = useRef(false);
  useEffect(() => {
    if (sourceInitialized.current || !library.items.length) return;
    sourceInitialized.current = true;
    if (options.source.kind === "library" && !options.source.ref)
      sourcePatch({ ref: library.items[0].key, label: library.items[0].title });
  }, [library.items, options.source.kind, options.source.ref]);
  useEffect(() => {
    if (
      !options.source.model_id &&
      !options.source.audio_model &&
      models.some((m) => m.available)
    )
      sourcePatch(listeningModelPatch(models.find((m) => m.available)));
  }, [models, options.source.model_id, options.source.audio_model]);
  const choices = useMemo(
    () =>
      sourceChoices(options.source.kind, {
        radios,
        signals,
        devices,
        library: library.items,
        soundLabel: (s) => soundLabel(s as Sound),
      }),
    [options.source.kind, radios, signals, devices, library.items],
  );
  const missing =
    options.source.kind !== "file" &&
    !choices.some((c) => c.id === options.source.ref);
  function changeKind(kind: Source["kind"] | "swarm") {
    if (kind === "swarm") {
      setSourceMode(5);
      return;
    }
    setSourceMode(kinds.indexOf(kind));
    const next = sourceChoices(kind, {
      radios,
      signals,
      devices,
      library: library.items,
    })[0];
    setOptions((o) => ({
      ...o,
      generation:
        kind === "cosmic" &&
        o.generation === "audio" &&
        !o.generation_audio_keys.length
          ? "listening"
          : o.generation,
      source: {
        ...o.source,
        kind,
        external: null,
        allow_external_audio: false,
        ref: sourceChoicesSaved[kind]?.ref || next?.id || "",
        label: sourceChoicesSaved[kind]?.label || next?.name || kind,
        start_seconds: 0,
      },
    }));
  }
  const target: Target =
    mode === "run" ? (sourceMode === 5 ? "swarm" : "quick") : (mode as Target);
  // The rail's Swarm entry opens Quick Setup with Swarm chosen: /stack?target=swarm.
  useEffect(() => {
    const read = () => {
      const wanted = new URLSearchParams(location.search).get("target");
      if (wanted && targets.some(([value]) => value === wanted))
        chooseTarget(wanted as Target);
    };
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
    // Only the URL triggers this; chooseTarget reads the current state itself.
  }, []);
  function chooseTarget(value: Target) {
    if (value === "swarm") {
      setSourceMode(5);
      setMode("run");
      return;
    }
    if (sourceMode === 5) setSourceMode(kinds.indexOf(options.source.kind));
    setMode(value === "quick" ? "run" : value);
  }
  function applyPreset(id: string) {
    setPreset(id);
    const saved = presets.find((p) => p.id === id);
    if (saved) {
      setOptions({ ...initial, ...saved.options });
      setName(saved.name);
      return;
    }
    setName("");
    setOptions((old) => {
      const o = changeToOwner(old, ownerDefaults);
      return {
        ...o,
        reasoning: id === "reason_sound",
        generation:
          id === "radio_sound" || id === "reason_sound"
            ? "listening"
            : id === "variation"
              ? "audio"
              : "off",
        memory: "record_audio",
        source:
          id.startsWith("radio") && radios[0]
            ? {
                ...o.source,
                kind: "radio",
                ref: radios[0].id,
                label: radios[0].name,
              }
            : o.source.kind === "cosmic" && id === "variation"
              ? {
                  ...o.source,
                  kind: "library",
                  ref: library.items[0]?.key || "",
                  label: library.items[0]?.title || "Library",
                }
              : o.source,
      };
    });
  }
  async function start() {
    setBusy(true);
    setError("");
    setNotice("");
    const fingerprint = JSON.stringify(options);
    if (requestRef.current?.fingerprint !== fingerprint)
      requestRef.current = { fingerprint, id: crypto.randomUUID() };
    try {
      await flushReasoning();
      const plan = (await api("/api/owner/control/plan/preview", {
        body: options,
      })) as { status: string; refusal_reasons?: string[] };
      if (plan.status === "refused" && plan.refusal_reasons?.length) {
        throw Error(plan.refusal_reasons.join("; "));
      }
      const r = await api("/api/owner/control/run", {
        body: { request_id: requestRef.current.id, options },
      });
      refreshKhipuFeed();
      setSelectedRun(r.id);
      setStartedRuns((old) =>
        [r, ...old.filter((v) => v.id !== r.id)].slice(0, 5),
      );
      requestRef.current = null;
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function savePreset() {
    setBusy(true);
    setError("");
    try {
      const saved = await api("/api/owner/control/presets", {
        body: {
          id: presets.some((p) => p.id === preset)
            ? preset
            : crypto.randomUUID(),
          name: name.trim(),
          options,
        },
      });
      refreshKhipuFeed();
      setPreset(saved.id);
      setNotice("Preset saved on this Mac.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function upload(file?: File) {
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const v = await uploadFile(file);
      sourcePatch({
        kind: "file",
        ref: v.path,
        label: file.name,
        start_seconds: 0,
      });
      library.refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function stopRun(id: string, message?: string) {
    try {
      await api("/api/owner/control/stop", { body: { id } });
      if (message) setNotice(message);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  const harnesses = useHarnesses();
  const [review, setReview] = useState("");
  const activeSteps: Options[] =
    target === "quick"
      ? [options]
      : target === "swarm"
        ? program.agents.flatMap((a) => a.steps)
        : target === "discovery"
          ? []
          : program.plan(target).steps;
  const hasDirect = activeSteps.some((o) => directRoles(o).length);
  const reviewKey = hasDirect
    ? JSON.stringify([
        target,
        activeSteps,
        target === "swarm"
          ? program.agents
          : target === "loop"
            ? program.plan("loop")
            : null,
      ])
    : "";
  const directBlocked = activeSteps
    .map((o) => {
      if (!directRoles(o).length) return "";
      if (directProblem(o)) return directProblem(o);
      for (const pin of [o.reasoning_harness, o.decision_harness]) {
        if (!pin) continue;
        const error = budgetProblem(
          harnesses?.allowances.find((a) => a.harness_id === pin.harness_id),
        );
        if (error) return error;
      }
      return "";
    })
    .find(Boolean);
  async function startTarget() {
    setReview("");

    setBusy(true);
    try {
      await api("/api/owner/transport/resume", { body: {} });
      await flushReasoning();
      await (mode === "discovery"
        ? discoveryRun.current?.()
        : target === "swarm"
          ? program.startSwarm()
          : mode === "run"
            ? start()
            : program.start(mode));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const quickBlocked =
    target === "quick" &&
    (!options.source.ref
      ? "Choose a signal in Quick Setup"
      : missing
        ? "The selected signal is not available right now"
        : !listeningReady
          ? catalog.loaded
            ? "Choose an available listening model"
            : "Loading listening models…"
          : "");
  // Chain and Swarm with nothing in them would only be refused after the click.
  const programBlocked =
    target === "chain" && !program.nodes.length
      ? "Add a step with Send to chain in Quick Setup"
      : target === "swarm" && !program.agents.length
        ? "Add at least one loop in Signals → Swarm"
        : "";
  const runReason = running
    ? "A run is in progress"
    : program.running
      ? "A chain, loop or Swarm is active"
      : quickBlocked || programBlocked || directBlocked;
  const runDisabled =
    busy ||
    program.busy ||
    !!running ||
    !!program.running ||
    !!quickBlocked ||
    !!programBlocked ||
    !!directBlocked;
  const generatorRange = catalog.generators?.find(
    (g) => g.id === options.generation_model,
  );
  const statusOf = (r: Run) => (
    <StatusChip
      active={active(r)}
      tone={
        r.status === "failed" || r.status === "needs_review"
          ? "alert"
          : undefined
      }
    >
      {r.status.replaceAll("_", " ")}
    </StatusChip>
  );
  const dashboardActive = usePanelActive();
  return (
    <main
      id={dashboardActive ? "main" : undefined}
      className="dashboard station-page"
    >
      <h1 className="sr-only">Listening Stack</h1>
      <div className="control-workspace">
        <div className="control-sections">
          <section
            id="listening-run"
            hidden={section !== "listening-run"}
            aria-labelledby="listening-run-title"
            className="control-run"
          >
            <PanelActivity.Provider
              value={dashboardActive && section === "listening-run"}
            >
              <SectionHeading id="listening-run-title" title="Quick Setup" />
              <EvalPresets />
              <div className="control-presets">
                <label>
                  Run preset
                  <select
                    value={preset}
                    onChange={(e) => applyPreset(e.target.value)}
                  >
                    <option value="">Custom run</option>
                    <optgroup label="Quick starts">
                      <option value="listen">Listen &amp; remember</option>
                      <option value="radio_listen">Radio → listening</option>
                      <option value="radio_sound">Radio → sound</option>
                      <option value="reason_sound">
                        Listen → reason → sound
                      </option>
                      <option value="variation">
                        Listen → sound variation
                      </option>
                    </optgroup>
                    {presets.length > 0 && (
                      <optgroup label="Saved on this Mac">
                        {presets.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name}
                          </option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                </label>
                <label>
                  Preset name
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    maxLength={80}
                    placeholder="Name this configuration"
                  />
                </label>
                <button
                  disabled={
                    busy ||
                    !listeningReady ||
                    !name.trim() ||
                    !options.source.ref
                  }
                  onClick={savePreset}
                >
                  Save preset
                </button>
              </div>
              {directRoles(options).length > 0 && (
                <small>
                  Saving a run preset includes the current source permissions.
                  Snapshots omit them.
                </small>
              )}
              <fieldset disabled={busy} className="control-config">
                <ApertureControl />
                <EffectivePlanPreview options={options} />
                {modelRoutingUI && <CurrentModels />}
                <legend className="sr-only">Quick Setup configuration</legend>
                <div className="control-grid">
                  <label>
                    Signal type
                    <select
                      value={sourceMode === 5 ? "swarm" : options.source.kind}
                      onChange={(e) =>
                        changeKind(e.target.value as Source["kind"] | "swarm")
                      }
                    >
                      <option value="library">Library</option>
                      <option value="file">Audio file</option>
                      <option value="radio">World radio</option>
                      <option value="microphone">
                        Mac microphone / interface
                      </option>
                      <option value="cosmic">Cosmic signal</option>
                      <option value="swarm">Swarm</option>
                    </select>
                  </label>
                  {sourceMode === 5 ? (
                    <p className="source-detail">
                      Swarm loops are configured in{" "}
                      <a href="#signals">Signals → Swarm</a>.
                    </p>
                  ) : (
                    <label>
                      {options.source.kind === "file"
                        ? "Upload audio"
                        : "Selected signal"}
                      {options.source.kind === "file" ? (
                        <>
                          <input
                            type="file"
                            accept="audio/*"
                            onChange={(e) => void upload(e.target.files?.[0])}
                          />
                          <small>
                            {options.source.ref
                              ? options.source.label
                              : "Choose an audio file"}
                          </small>
                        </>
                      ) : (
                        <select
                          value={options.source.ref}
                          onChange={(e) =>
                            sourcePatch({
                              ref: e.target.value,
                              label: choiceName(choices, e.target.value),
                            })
                          }
                        >
                          {!options.source.ref && (
                            <option value="">Choose a signal</option>
                          )}
                          {missing && options.source.ref && (
                            <option value={options.source.ref}>
                              {options.source.kind === "library" &&
                              library.loading
                                ? "Checking"
                                : "Unavailable"}{" "}
                              · {options.source.label}
                            </option>
                          )}
                          {choices.map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.name}
                            </option>
                          ))}
                        </select>
                      )}
                    </label>
                  )}
                  {options.source.kind === "library" &&
                    sourceMode !== 5 &&
                    library.total && (
                      <button type="button" onClick={expandLibrary}>
                        Show all {library.total.toLocaleString()} sounds
                      </button>
                    )}
                  {options.source.kind === "cosmic" && sourceMode !== 5 && (
                    <label>
                      Observation mode
                      <select
                        value={options.source.mode}
                        onChange={(e) =>
                          sourcePatch({
                            mode: e.target.value as "live" | "fixture",
                          })
                        }
                      >
                        <option value="live">Live</option>
                        <option value="fixture">Cached fixture</option>
                      </select>
                      <small>
                        Cosmic signals use the observation route; no audio model
                        or clip.
                      </small>
                    </label>
                  )}
                  <label>
                    Listening route
                    <select
                      value={options.source.route_preset}
                      disabled={options.source.kind === "cosmic"}
                      onChange={(e) =>
                        sourcePatch({ route_preset: e.target.value })
                      }
                    >
                      {routes.map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Retention policy
                    <select
                      value={
                        options.retention_mode ||
                        (options.memory === "record_audio"
                          ? "preserve"
                          : "do_not_preserve")
                      }
                      onChange={(e) => {
                        const mode = e.target.value as RetentionMode;
                        setOptions((o) => ({
                          ...o,
                          retention_mode: mode,
                          memory:
                            mode === "do_not_preserve"
                              ? "record"
                              : "record_audio",
                          generation:
                            mode === "do_not_preserve" &&
                            o.generation === "audio" &&
                            !o.generation_audio_keys.length
                              ? "listening"
                              : o.generation,
                        }));
                      }}
                    >
                      <option value="preserve">
                        Preserve audio (Auditum & Library)
                      </option>
                      <option value="temp_buffer">
                        Temporary buffer (TTL:{" "}
                        {Math.max(60, Math.round(2 * (options.duration || 10)))}
                        s)
                      </option>
                      <option value="do_not_preserve">
                        Do not preserve (Auditum metadata only)
                      </option>
                    </select>
                  </label>
                  <Toggle
                    disabled={!!options.reasoning_harness}
                    label="Reasoning"
                    shared
                    checked={options.reasoning}
                    onChange={(value) => patch("reasoning", value)}
                  />
                  <label>
                    Generation strategy
                    <select
                      value={options.generation}
                      onChange={(e) =>
                        patch(
                          "generation",
                          e.target.value as Options["generation"],
                        )
                      }
                    >
                      <option value="off">Off · listening only</option>
                      <option value="prompt">Prompt</option>
                      <option value="listening">
                        Sound from this listening
                      </option>
                      <option value="memory">Sound from all Memory</option>
                      <option
                        value="audio"
                        disabled={
                          options.memory === "record" ||
                          options.source.kind === "cosmic"
                        }
                      >
                        Variation of captured sound
                      </option>
                    </select>
                  </label>
                </div>
                <RunRoles />
                {!options.reasoning_harness && (
                  <fieldset
                    className="control-reasoning-context"
                    disabled={!options.reasoning}
                  >
                    <legend>Reasoning context</legend>
                    <div className="situated-contexts">
                      <Toggle
                        label="Sound evidence"
                        checked={options.reasoning_sound ?? true}
                        onChange={(value) => patch("reasoning_sound", value)}
                      />
                      <Toggle
                        label="Memory context"
                        checked={options.reasoning_context.includes("memory")}
                        onChange={(value) =>
                          patch(
                            "reasoning_context",
                            value
                              ? options.reasoning_context.includes("web")
                                ? "memory_web"
                                : "memory"
                              : options.reasoning_context.includes("web")
                                ? "web"
                                : "record",
                          )
                        }
                      />
                      <Toggle
                        label="Web search"
                        checked={options.reasoning_context.includes("web")}
                        onChange={(value) =>
                          patch(
                            "reasoning_context",
                            value
                              ? options.reasoning_context.includes("memory")
                                ? "memory_web"
                                : "web"
                              : options.reasoning_context.includes("memory")
                                ? "memory"
                                : "record",
                          )
                        }
                      />
                    </div>
                    {options.reasoning &&
                      options.provider_id === "local_structured" && (
                        <small>
                          Local inspection records the event without LLM
                          decisions. Choose an enabled provider under Models
                          &amp; run details for situated listening.
                        </small>
                      )}
                  </fieldset>
                )}
                {options.generation !== "off" && (
                  <label className="control-direction">
                    Generation direction
                    <textarea
                      rows={2}
                      value={options.direction}
                      onChange={(e) => patch("direction", e.target.value)}
                      maxLength={10000}
                      placeholder="Optional: textures, musical direction, transformation…"
                    />
                  </label>
                )}
                <details className="control-details">
                  <summary>Models &amp; run details</summary>
                  <div className="control-grid">
                    <ExternalPermissions
                      source={options.source}
                      value={options.source}
                      change={sourcePatch}
                    />
                    <label>
                      Listening model
                      <select
                        value={selectedListeningModel?.id || ""}
                        disabled={options.source.kind === "cosmic"}
                        onChange={(e) =>
                          sourcePatch(
                            listeningModelPatch(
                              models.find((m) => m.id === e.target.value),
                            ),
                          )
                        }
                      >
                        <option value="">Choose model</option>
                        {models.map((m) => {
                          const statusLabel = catalogueState(m);
                          return (
                            <option
                              key={m.id}
                              value={m.id}
                              disabled={!m.available}
                              title={m.unavailable_reason}
                            >
                              {m.name} · {statusLabel}
                            </option>
                          );
                        })}
                      </select>
                    </label>
                    {options.source.kind !== "cosmic" && (
                      <ListeningWindow
                        source={options.source}
                        onChange={sourcePatch}
                      />
                    )}
                    <label>
                      Clip start (seconds)
                      <input
                        type="number"
                        min={0}
                        max={86400}
                        step={0.1}
                        value={options.source.start_seconds}
                        disabled={
                          !["file", "library", "simulated"].includes(
                            options.source.kind,
                          )
                        }
                        onChange={(e) =>
                          sourcePatch({ start_seconds: Number(e.target.value) })
                        }
                      />
                    </label>
                    <label>
                      Listening modality
                      <select
                        value={options.source.listening_mode || ""}
                        disabled={options.source.kind === "cosmic"}
                        onChange={(e) =>
                          sourcePatch({
                            listening_mode: e.target.value || null,
                          })
                        }
                      >
                        <option value="">Use the route’s modalities</option>
                        {modalities.map((m) => (
                          <option key={m} value={m}>
                            {m.replaceAll("_", " ")}
                          </option>
                        ))}
                      </select>
                    </label>
                    {options.reasoning && !options.reasoning_harness && (
                      <>
                        <label>
                          Reasoning provider
                          <select
                            value={options.provider_id}
                            onChange={(e) =>
                              setOptions((o) => ({
                                ...o,
                                provider_id: e.target.value,
                                model_id: null,
                              }))
                            }
                          >
                            {providers
                              .filter((p) => p.enabled)
                              .map((p) => (
                                <option key={p.id} value={p.id}>
                                  {p.name}
                                </option>
                              ))}
                          </select>
                        </label>
                        <label>
                          Reasoning model
                          <select
                            value={options.model_id || ""}
                            onChange={(e) =>
                              patch("model_id", e.target.value || null)
                            }
                          >
                            <option value="">Provider default</option>
                            {reasoningModels.map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.name}
                              </option>
                            ))}
                          </select>
                          <small>
                            Saved rules and attention apply ·{" "}
                            <a href="/stack/reasoning">edit in Reasoning</a>
                          </small>
                        </label>
                      </>
                    )}
                    {options.generation !== "off" && (
                      <>
                        <label>
                          Generation model
                          <select
                            value={options.generation_model}
                            onChange={(e) =>
                              setOptions((o) =>
                                selectGenerator(
                                  o,
                                  e.target.value as GenerationModel,
                                  catalog.generators?.find(
                                    (g) => g.id === e.target.value,
                                  ),
                                ),
                              )
                            }
                          >
                            <GenerationModels />
                          </select>
                        </label>
                        <label>
                          Sound duration (seconds)
                          <input
                            type="number"
                            min={minimumDuration(
                              options.generation_model,
                              generatorRange,
                            )}
                            max={maximumDuration(
                              options.generation_model,
                              generatorRange,
                            )}
                            step={0.1}
                            value={options.duration}
                            onChange={(e) =>
                              patch(
                                "duration",
                                clampDuration(
                                  options.generation_model,
                                  Number(e.target.value),
                                  generatorRange,
                                ),
                              )
                            }
                          />
                        </label>
                        {options.generation === "audio" && (
                          <label>
                            Mutation · {Math.round(options.mutation * 100)}%
                            <input
                              type="range"
                              min={0}
                              max={1}
                              step={0.05}
                              value={options.mutation}
                              onChange={(e) =>
                                patch("mutation", Number(e.target.value))
                              }
                            />
                          </label>
                        )}
                      </>
                    )}
                  </div>
                </details>
              </fieldset>
              <EcologyControls value={options} onChange={setOptions} />
              <div className="control-actions">
                <button
                  disabled={
                    busy || !listeningReady || !options.source.ref || missing
                  }
                  onClick={program.send}
                >
                  Send to chain
                </button>
                {running && (
                  <button
                    disabled={running.status === "stopping"}
                    onClick={() =>
                      stopRun(
                        running.id,
                        "Stopping after the current owner action finishes.",
                      )
                    }
                  >
                    Stop after current step
                  </button>
                )}
                <span>
                  {options.source.kind === "cosmic"
                    ? "One live observation"
                    : `${options.source.seconds ?? 10}-second listening`}{" "}
                  · saved in Akousmata
                  {options.generation !== "off"
                    ? ` · ${options.duration}s generated sound`
                    : ""}
                </span>
              </div>
              {(catalog.error || library.error) && (
                <div className="control-actions">
                  <p role="status">{catalog.error || library.error}</p>
                  <button
                    onClick={() => {
                      catalog.refresh();
                      library.refresh();
                    }}
                  >
                    Reload options
                  </button>
                </div>
              )}
              <details
                className="compact-run-results"
                onToggle={(e) => setResultsOpen(e.currentTarget.open)}
              >
                <summary>
                  <span>Run results</span>
                  {run && (
                    <span className="run-summary">
                      {statusOf(run)}
                      <span>{run.options.source.label}</span>
                      <time dateTime={run.created_at}>
                        {new Date(run.created_at).toLocaleTimeString([], {
                          hour: "2-digit",
                          minute: "2-digit",
                        })}
                      </time>
                    </span>
                  )}
                </summary>
                <section
                  className="control-results"
                  aria-labelledby="run-results-title"
                >
                  <SectionHeading
                    id="run-results-title"
                    title="Run results"
                    level={3}
                    actions={
                      runs.length > 0 ? (
                        <label>
                          Saved run
                          <select
                            value={run?.id || ""}
                            onChange={(e) => setSelectedRun(e.target.value)}
                          >
                            {runs.map((r) => (
                              <option key={r.id} value={r.id}>
                                {new Date(r.created_at).toLocaleString()} ·{" "}
                                {r.options.source.label} ·{" "}
                                {r.status.replaceAll("_", " ")}
                              </option>
                            ))}
                          </select>
                        </label>
                      ) : undefined
                    }
                  />
                  {!run ? (
                    <p className="source-detail">
                      The listening summary, related reasoning and generated
                      sound appear here.
                    </p>
                  ) : (
                    <>
                      <ol
                        className="control-sequence"
                        aria-label="Run progress"
                      >
                        {[
                          "source",
                          "listening",
                          "memory",
                          ...(run.options.reasoning ||
                          run.options.decision?.enabled
                            ? ["reasoning"]
                            : []),
                          ...(run.options.generation !== "off"
                            ? ["generation"]
                            : []),
                        ].map((stage) => (
                          <li
                            key={stage}
                            data-state={
                              run.steps.some((s) => s.stage === stage)
                                ? "done"
                                : run.stage === stage
                                  ? "current"
                                  : "waiting"
                            }
                          >
                            {run.steps.some((s) => s.stage === stage)
                              ? "✓ "
                              : ""}
                            {stage}
                          </li>
                        ))}
                      </ol>
                      <p role="status">
                        {run.status.replaceAll("_", " ")}
                        {active(run) ? ` · ${run.stage}` : ""} ·{" "}
                        {run.options.source.label}
                      </p>
                      {run.error && <p role="alert">{run.error}</p>}
                      {!active(run) &&
                      run.results.generation_jobs?.length &&
                      run.status !== "complete" ? (
                        <button
                          onClick={async () => {
                            try {
                              const value = await api(
                                `/api/owner/control/runs/${run.id}/reconcile`,
                                {
                                  body: {},
                                },
                              );
                              setRunDetail(value);
                              refreshKhipuFeed();
                              setError("");
                            } catch (e) {
                              setError((e as Error).message);
                            }
                          }}
                        >
                          Refresh generated results
                        </button>
                      ) : null}
                      {run.cleanup_note && (
                        <p role="alert">{run.cleanup_note}</p>
                      )}
                      <div className="control-result-grid">
                        {run.results.record_id && (
                          <article>
                            <h3>Listening memory</h3>
                            <p>{run.results.summary || "Auditum saved."}</p>
                            <a href="/stack/memory">Open Memory ↗</a>
                            <small className="break mono">
                              {run.results.record_id}
                            </small>
                          </article>
                        )}
                        <StageSummary options={run.options} />
                        {run.results.direct_inquiries?.map((item) => (
                          <Operation
                            operation={item.operation}
                            key={item.operation}
                            label={"Inquiry · " + item.effective_model}
                          />
                        ))}
                        {run.results.reasoning_answer && (
                          <article>
                            <h3>Reasoning</h3>
                            <p>{run.results.reasoning_answer}</p>
                            <small>
                              {run.results.reasoner?.provider_id} ·{" "}
                              {run.results.reasoner?.model_id}
                            </small>
                            <a
                              href={
                                "/history?execution=run:" +
                                encodeURIComponent(run.id)
                              }
                            >
                              View this run’s reasoning path ↗
                            </a>
                          </article>
                        )}
                        {run.results.sounds?.map((s) => (
                          <article key={s.key}>
                            <h3>Generated sound</h3>
                            <p>{s.title}</p>
                            <audio
                              controls
                              preload="none"
                              src={"/api/owner/generation/audio/" + s.key}
                              aria-label={"Play " + s.title}
                            />
                            <p className="source-detail">
                              {s.model} · {s.duration}s · {s.parents.length}{" "}
                              audio parents · {s.memory_influences.length}{" "}
                              memory influences
                            </p>
                            <a href="/stack/generation">
                              Trace lineage in Stack ↗
                            </a>
                          </article>
                        ))}
                      </div>
                      {run.results.reasoning_chain && (
                        <ReasoningPath chain={run.results.reasoning_chain} />
                      )}
                      <details>
                        <summary>Run configuration &amp; receipts</summary>
                        <pre>{JSON.stringify(run, null, 2)}</pre>
                      </details>
                      <button
                        onClick={() => {
                          setOptions(run.options);
                          setPreset("");
                          setNotice(
                            "Configuration loaded. Press Run to start a new sequence.",
                          );
                        }}
                      >
                        Use this configuration
                      </button>
                    </>
                  )}
                </section>
              </details>
            </PanelActivity.Provider>
          </section>
          {modelRoutingUI && (
            <section
              id="models"
              hidden={section !== "models"}
              className="control-run"
              aria-labelledby="models-title"
            >
              <PanelActivity.Provider
                value={dashboardActive && section === "models"}
              >
                <SectionHeading
                  id="models-title"
                  title="Models"
                  status={
                    <StatusChip
                      active
                    >{`${catalog.models.length + catalog.providers.length + catalog.generators.length} selections`}</StatusChip>
                  }
                />
                {(section === "models" || visited.has("models")) && (
                  <Suspense fallback={<p role="status">Opening models…</p>}>
                    <ModelsPanel
                      agents={program.agents}
                      running={!!running || !!program.running}
                    />
                  </Suspense>
                )}
              </PanelActivity.Provider>
            </section>
          )}
          <section
            id="discovery"
            hidden={section !== "discovery"}
            className="control-run"
            aria-labelledby="discovery-title"
          >
            <PanelActivity.Provider
              value={dashboardActive && section === "discovery"}
            >
              <SectionHeading
                id="discovery-title"
                title="Discovery"
                status={
                  target === "discovery" ? (
                    <StatusChip active>Run target</StatusChip>
                  ) : undefined
                }
              />
              <DiscoveryPanel
                library={library}
                listening={{
                  model_id: options.source.model_id,
                  route_preset: options.source.route_preset,
                  listening_mode: options.source.listening_mode,
                }}
                onMemoryChange={onMemoryChange}
                onLibrarySelect={(key) => {
                  setSourceMode(4);
                  setOptions((o) => ({
                    ...o,
                    source: {
                      ...o.source,
                      kind: "library",
                      ref: key,
                      label:
                        library.items.find((s) => s.key === key)?.title ||
                        "Discovered sound",
                      start_seconds: 0,
                    },
                  }));
                  openStackSection("signals");
                }}
                registerDraft={(value, apply) => {
                  discoveryDraft.current = { value, apply };
                }}
                registerRun={(run) => {
                  discoveryRun.current = run;
                }}
                onSendToSwarm={(value) => {
                  program.addDiscovery(value);
                  setSourceMode(5);
                  setMode("run");
                  openStackSection("signals");
                }}
              />
            </PanelActivity.Provider>
          </section>
          <section
            id="chain"
            hidden={section !== "chain"}
            className="control-run"
            aria-labelledby="chain-title"
          >
            <PanelActivity.Provider
              value={dashboardActive && section === "chain"}
            >
              <SectionHeading
                id="chain-title"
                title="Chain"
                status={
                  target === "chain" ? (
                    <StatusChip active>Run target</StatusChip>
                  ) : undefined
                }
              />
              {program.chainSection}
            </PanelActivity.Provider>
          </section>
          <section
            id="loop"
            hidden={section !== "loop"}
            className="control-run"
            aria-labelledby="loop-title"
          >
            <PanelActivity.Provider
              value={dashboardActive && section === "loop"}
            >
              <SectionHeading
                id="loop-title"
                title="Loop"
                status={
                  target === "loop" ? (
                    <StatusChip active>Run target</StatusChip>
                  ) : undefined
                }
              />
              {program.loopSection}
            </PanelActivity.Provider>
          </section>
          <section
            id="modulation"
            hidden={section !== "modulation"}
            className="control-run"
            aria-labelledby="modulation-title"
          >
            <PanelActivity.Provider
              value={dashboardActive && section === "modulation"}
            >
              <SectionHeading
                id="modulation-title"
                title="Modulation"
                status={
                  <>
                    <StatusChip>
                      {modulationTarget === "loop"
                        ? "Applies to: Loop"
                        : `Applies to: Swarm · agent ${Number(modulationTarget) + 1}`}
                    </StatusChip>
                    <StatusChip active={boundModulation.value.enabled}>
                      {boundModulation.value.enabled
                        ? `Armed · ${boundModulation.value.routes.length} route${boundModulation.value.routes.length === 1 ? "" : "s"}`
                        : "Off"}
                    </StatusChip>
                  </>
                }
              />
              {(section === "modulation" || visited.has("modulation")) && (
                <Suspense fallback={<p role="status">Opening modulation…</p>}>
                  <ModulationPanel
                    modulation={boundModulation.value}
                    onChange={boundModulation.set}
                    catalog={catalog.modulation}
                    baseOptions={boundModulation.baseOptions}
                    permissions={boundModulation.permissions}
                    live={
                      (
                        feed.data as {
                          modulation?: Record<string, EngineSnapshot>;
                        } | null
                      )?.modulation ?? null
                    }
                    bound={modulationTarget}
                    busy={program.busy}
                  />
                </Suspense>
              )}
            </PanelActivity.Provider>
          </section>
          {children(program.swarmSection)}
        </div>
      </div>
      {review && review === reviewKey && !runDisabled && (
        <ConfirmDialog
          title={
            "Start " +
            targets.find(([id]) => id === target)?.[1] +
            " with external text?"
          }
          confirm="Start with external text"
          onCancel={() => setReview("")}
          onConfirm={() => void startTarget()}
        >
          <p>
            Each listed stage can submit questions, listening accounts, memory
            and possible speech content. Providers may retain text and charge
            quota. Admitted decisions may start more listening.
          </p>
          {target === "loop" && <p>{program.plan("loop").cycles} cycles</p>}
          {target === "swarm" && (
            <p>
              {program.agents
                .map((a) => a.name + " · " + a.cycles + " cycles")
                .join(" / ")}
            </p>
          )}
          <ReviewSteps steps={activeSteps} />
        </ConfirmDialog>
      )}
      <TransportToolbar
        status={
          <>
            {program.status}
            {syncStatus && <p role="status">{syncStatus}</p>}
            {connectionError && <p role="status">{connectionError}</p>}
            {error && <p role="alert">{error}</p>}
            {notice && <p role="status">{notice}</p>}
            {running && !program.running && (
              <p role="status">
                {running.stage} · {running.status}
              </p>
            )}
            {!syncStatus &&
              !program.hasState &&
              !connectionError &&
              !error &&
              !notice &&
              !running && (
                <p className="source-detail">
                  {hasDirect
                    ? "External text · review before starting"
                    : "Ready"}
                </p>
              )}
            {running && !program.running && (
              <button onClick={() => stopRun(running.id)}>
                Stop after current action
              </button>
            )}
          </>
        }
        capture={() => ({
          contract: "centaur/configuration/v1",
          target,
          options,
          chain: program.plan("chain"),
          loop: program.plan("loop"),
          swarm: program.agents,
          discovery: discoveryDraft.current?.value ?? null,
        })}
        load={(value: Configuration) => {
          const savedOptions = value.options as Partial<Options>;
          if (
            !savedOptions?.source ||
            ![...kinds, "simulated"].includes(savedOptions.source.kind)
          )
            throw Error(
              "This snapshot needs compatible shared source options.",
            );
          for (const draft of [
            value.chain,
            value.loop,
            ...(Array.isArray(value.swarm) ? value.swarm : []),
          ]) {
            if (draft && !isProgramPlan(draft))
              throw Error(
                "This snapshot contains an incompatible program draft.",
              );
          }
          if (
            savedOptions.generation_audio_keys &&
            !Array.isArray(savedOptions.generation_audio_keys)
          )
            throw Error(
              "This snapshot contains incompatible generation sources.",
            );
          setOptions({
            ...initial,
            ...savedOptions,
            source: { ...initial.source, ...savedOptions.source },
          });
          if (value.chain && isProgramPlan(value.chain))
            program.apply(value.chain);
          if (value.loop && isProgramPlan(value.loop))
            program.restoreLoop(value.loop);
          if (Array.isArray(value.swarm)) program.setAgents(value.swarm);
          if (value.discovery) discoveryDraft.current?.apply(value.discovery);
          chooseTarget(value.target as Target);
        }}
      >
        {section !== "inscriptions" && (
          <button
            className="control-run-button"
            disabled={runDisabled}
            onClick={() =>
              hasDirect ? setReview(reviewKey) : void startTarget()
            }
          >
            {busy || program.busy ? "Preparing…" : "Run"}
          </button>
        )}
        {section !== "inscriptions" && (
          <div className="run-target" role="radiogroup" aria-label="Run target">
            {targets.map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={target === value}
                onClick={() => chooseTarget(value)}
              >
                {label}
              </button>
            ))}
          </div>
        )}
        <Reason>
          {section === "inscriptions"
            ? "Inscriptions use their own explicit text provider and model."
            : runDisabled
              ? runReason
              : ""}
        </Reason>
      </TransportToolbar>
    </main>
  );
}
