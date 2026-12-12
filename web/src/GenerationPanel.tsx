import { SpectralGeneration } from "./SpectralGeneration";
import { ResearchPanel } from "./ResearchPanel";
import { usePrivateRead } from "./usePrivateRead";
import { useEffect, useState } from "react";
import { useKhipu, useKhipuOption } from "./KhipuContext";
import {
  clampDuration,
  isSynth,
  maximumDuration,
  minimumDuration,
  selectGenerator,
  usesPlannerDefaults,
  type GenerationModel,
  type Options as RunOptions,
} from "./khipuSettings";
import { Toggle } from "./Toggle";
import {
  AudioJukebox,
  generationApi,
  type AudioLibraryState,
} from "./AudioLibrary";
import { Help, StatusChip } from "./ui";
import { useGenerationJobs } from "./useGenerationJobs";
import { GenerationJobs } from "./GenerationJobs";

export function GenerationPanel({
  library,
  connected,
  memoryVersion,
  latestRecord,
}: {
  library: AudioLibraryState;
  connected: boolean;
  memoryVersion: number;
  latestRecord: string | null;
}) {
  const [revision, setRevision] = useState(0);
  const {
    options: settings,
    setOptions: setSettings,
    generationMode: mode,
    catalog,
  } = useKhipu();
  const setMode = (value: string) =>
    setSettings((o) => ({
      ...o,
      generation: value as RunOptions["generation"],
    }));
  const optionsRead = usePrivateRead<any>({
    key: `generation:options:${revision}`,
    enabled: connected,
    load: (signal) => generationApi("/options", { signal }),
  });
  const options = optionsRead.value;
  const model = settings.generation_model;
  const generator =
    catalog.generators.find((m) => m.id === model) ??
    options?.generators?.find((m: any) => m.id === model);
  const setModel = (m: GenerationModel) => {
    const targetGenerator =
      catalog.generators.find((g) => g.id === m) ??
      options?.generators?.find((g: any) => g.id === m);
    setSettings((o) => selectGenerator(o, m, targetGenerator));
  };
  const [prompt, setPrompt] = useKhipuOption("direction");
  const [negative, setNegative] = useKhipuOption("generation_negative");
  const [duration, setDuration] = useKhipuOption("duration");
  const [steps, setSteps] = useKhipuOption("generation_steps");
  const [guidance, setGuidance] = useKhipuOption("generation_guidance");
  const [seed, setSeed] = useKhipuOption("generation_seed");
  const [mutation, setMutation] = useKhipuOption("mutation");
  const [selected, setSelected] = useKhipuOption("generation_audio_keys");
  const contextRead = usePrivateRead<any>({
    key: `generation:memory-context:${memoryVersion}`,
    enabled: mode === "memory" && connected,
    load: (signal) => generationApi("/memory-context", { signal }),
  });
  const context = contextRead.value;
  const contextError = contextRead.error?.message ?? "";
  const contextBusy = contextRead.loading;
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const { jobs, setJobs, active, retry } = useGenerationJobs(library.refresh);
  const synth = isSynth(model);
  const ace = model === "ace-turbo";
  const plannerDefaults = usesPlannerDefaults(model);
  const provider = options?.providers?.find(
    (p: any) => p.id === (generator?.provider ?? "stable_audio_mlx"),
  );
  const maxDuration = maximumDuration(model, generator);
  const minDuration = minimumDuration(model, generator);
  const edit = settings.generation_edit ?? "variation";
  const music = settings.generation_music ?? {};
  const synthesis = settings.generation_synthesis ?? {};
  const ranges = settings.generation_ranges ?? [[0, 1]];
  const changeMusic = (value: typeof music) =>
    setSettings((o) => ({
      ...o,
      generation_music: { ...o.generation_music, ...value },
    }));
  const changeSynthesis = (value: typeof synthesis) =>
    setSettings((o) => ({
      ...o,
      generation_synthesis: { ...o.generation_synthesis, ...value },
    }));
  useEffect(() => {
    setDuration((d) => clampDuration(model, d, generator));
  }, [model, maxDuration, minDuration]);
  async function control(action: string) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await generationApi(`/models/${action}`, {
        body: { model },
        timeout: 80000, // capability lookup (10 s) plus owner control (60 s)
      });
      if (result.status === "error") throw new Error(result.detail);
      setMessage(result.detail ?? "Gateway ready");
      setRevision((v) => v + 1);
    } catch (e) {
      setError(
        e instanceof Error &&
          (e.name === "TimeoutError" ||
            e.name === "AbortError" ||
            ("status" in e && e.status === 503))
          ? "Model control outcome is unknown. Check the owner and Khipu transport before retrying."
          : e instanceof Error
            ? e.message
            : "Gateway control failed",
      );
    } finally {
      setBusy(false);
    }
  }
  async function generate(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (mode === "listening" && !latestRecord)
        throw Error("Listen to a source first to use its record.");
      const result = await generationApi("/render", {
        body: {
          mode: mode === "listening" ? "memory" : mode,
          record_ids: mode === "listening" ? [latestRecord] : [],
          model,
          prompt,
          negative_prompt: plannerDefaults ? "" : negative,
          edit: mode === "audio" ? edit : "variation",
          inpaint_ranges: mode === "audio" && edit === "inpaint" ? ranges : [],
          synthesis: synth ? synthesis : {},
          music: ace ? music : {},
          duration,
          mutation,
          steps: plannerDefaults ? 8 : steps,
          cfg_scale: plannerDefaults ? 1 : guidance,
          seed,
          sound_keys: mode === "audio" ? selected : [],
        },
      });
      setJobs((current) => [...current.slice(-16), ...result.jobs]);
      setMessage(
        `${result.jobs.length} generation${result.jobs.length === 1 ? "" : "s"} queued${result.memory_count ? ` using ${result.memory_count} memories` : ""}.`,
      );
      if (result.errors?.length) setError(result.errors.join(". "));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Generation failed");
    } finally {
      setBusy(false);
    }
  }
  if (!connected)
    return (
      <p className="unavailable">
        Connect the local GERM gateway to generate sounds.
      </p>
    );
  const generateReason = !provider?.available
    ? (provider?.detail ?? "Generation provider unavailable")
    : mode === "memory" && (!context || contextBusy)
      ? "Reading listening memories…"
      : mode === "listening" && !latestRecord
        ? "Listen to a source first"
        : mode === "audio" && synth
          ? "Choose Prompt, Current listening or Memory for CPU synthesis"
          : mode === "audio" && !selected.length
            ? "Select up to four input sounds"
            : "";
  return (
    <div className="generation-workspace">
      <div className="generation-gateway">
        <label>
          Generation model <small className="shared-chip">Shared</small>
          <select
            value={model}
            onChange={(e) => setModel(e.target.value as GenerationModel)}
          >
            {(catalog.generators.length
              ? catalog.generators
              : (options?.generators ?? [])
            ).map((m: any) => (
              <option key={m.id} value={m.id} disabled={!m.available}>
                {m.name}
                {!m.available ? " · unavailable" : ""}
              </option>
            ))}
          </select>
        </label>
        <div className="generation-actions">
          <StatusChip active={!!provider?.available}>
            {provider?.available
              ? `Ready · ${provider.loaded_model ?? "no model prepared"}`
              : (provider?.detail ?? "Connecting…")}
          </StatusChip>
          <button
            disabled={
              busy ||
              active ||
              !provider?.available ||
              options?.runner?.outstanding > 0
            }
            onClick={() => control("load")}
          >
            Load model
          </button>
          <button
            disabled={
              busy ||
              active ||
              !provider?.available ||
              options?.runner?.outstanding > 0
            }
            onClick={() => control("reboot")}
          >
            Reboot gateway
          </button>
          <button disabled={busy} onClick={() => setRevision((v) => v + 1)}>
            Refresh
          </button>
        </div>
      </div>
      <Toggle
        label="Generation in runs"
        shared
        checked={settings.generation !== "off"}
        onChange={(enabled) =>
          setSettings((o) => ({ ...o, generation: enabled ? mode : "off" }))
        }
      />
      <form onSubmit={generate}>
        <fieldset className="generation-modes">
          <legend>Generate from</legend>
          {[
            ["prompt", "Prompt"],
            ["listening", "Current listening"],
            ["memory", "Memory"],
            ["audio", "Other sounds"],
          ].map(([value, label]) => (
            <label key={value}>
              <input
                type="radio"
                name="generation-mode"
                value={value}
                checked={mode === value}
                disabled={value === "audio" && synth}
                onChange={() => setMode(value)}
              />
              {label}
            </label>
          ))}
        </fieldset>
        {mode === "audio" && (
          <label>
            Audio operation
            <select
              value={edit}
              onChange={(e) =>
                setSettings((o) => ({
                  ...o,
                  generation_edit: e.target
                    .value as RunOptions["generation_edit"],
                }))
              }
            >
              {[
                ["variation", "Transform"],
                ["inpaint", "Inpaint interval"],
                ["continue", "Continue sound"],
              ].map(([value, label]) => (
                <option
                  key={value}
                  value={value}
                  disabled={!generator?.operations.includes(value)}
                >
                  {label}
                </option>
              ))}
            </select>
            {edit === "continue" && (
              <small>
                Duration is the total target length and must exceed the original
                sound.
              </small>
            )}
          </label>
        )}
        {mode === "audio" && edit === "inpaint" && (
          <div className="generation-parameters">
            {["Start", "End"].map((label, i) => (
              <label key={label}>
                {label} (seconds)
                <input
                  type="number"
                  min={0}
                  max={duration}
                  step={0.1}
                  value={ranges[0][i]}
                  onChange={(e) => {
                    if (!Number.isFinite(e.target.valueAsNumber)) return;
                    const range: [number, number] = [...ranges[0]];
                    range[i] = e.target.valueAsNumber;
                    setSettings((o) => ({ ...o, generation_ranges: [range] }));
                  }}
                />
              </label>
            ))}
            <small>
              Keep output duration equal to the source. Unedited regions may
              change; inspect the result.
            </small>
          </div>
        )}
        {mode === "audio" && (
          <section aria-label="Generation input sounds">
            <h3>Input sounds</h3>
            <small>
              Up to four sounds from the Library; each produces its own
              variation linked to its parent.
            </small>
            <AudioJukebox
              library={library}
              selected={selected}
              onSelect={setSelected}
              compact
            />
          </section>
        )}
        {mode === "listening" ? (
          <p className="source-detail">
            Uses the latest listening record:{" "}
            {latestRecord || "listen to a source first"}. Quick Setup uses the
            record created by that run.
          </p>
        ) : mode === "memory" ? (
          <div className="generation-context">
            {contextBusy && <p role="status">Reading listening memories…</p>}
            {contextError && <p role="alert">{contextError}</p>}
            {context && (
              <>
                <p>
                  {context.memory_influences.length} of {context.total_records}{" "}
                  Auditum records condition this composition; memory is read
                  again when you generate.
                </p>
                <details>
                  <summary>Inspect memory conditioning</summary>
                  <p>{context.prompt}</p>
                  <p>{context.policy}</p>
                  {context.excluded.map((item: any) => (
                    <p key={item.record_id}>
                      {item.record_id}: {item.reason}
                    </p>
                  ))}
                  <small>
                    Record links and source hashes stay with the generated
                    sound. Original Auditum records remain unchanged.
                  </small>
                </details>
              </>
            )}
          </div>
        ) : (
          <label>
            {mode === "audio"
              ? "Direction for the variation (optional)"
              : "Describe the sound"}
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              required={mode === "prompt" && !synth}
              maxLength={10000}
              placeholder="Rain on a metal roof, distant low resonance, slowly changing texture…"
            />
          </label>
        )}
        {(mode === "memory" || mode === "listening") && (
          <label>
            Generation direction (optional)
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              maxLength={10000}
              placeholder="Optional direction for the memory-conditioned sound"
            />
          </label>
        )}
        {synth && (
          <div className="generation-parameters">
            <label>
              Frequency (Hz)
              <input
                type="number"
                min={generator?.model === "physical-string" ? 40 : 0.1}
                max={generator?.model === "physical-string" ? 4000 : 90000}
                step="any"
                value={Number(synthesis.frequency ?? 220)}
                onChange={(e) => {
                  if (Number.isFinite(e.target.valueAsNumber))
                    changeSynthesis({ frequency: e.target.valueAsNumber });
                }}
              />
            </label>
            {generator?.model === "additive" && (
              <label>
                Harmonic partials (amplitude 1/n)
                <input
                  type="number"
                  min={1}
                  max={32}
                  step={1}
                  value={
                    Array.isArray(synthesis.partials)
                      ? synthesis.partials.length
                      : 1
                  }
                  onChange={(e) => {
                    const count = e.target.valueAsNumber;
                    if (Number.isInteger(count) && count >= 1 && count <= 32)
                      changeSynthesis({
                        partials: Array.from(
                          { length: count },
                          (_, i) => 1 / (i + 1),
                        ),
                      });
                  }}
                />
              </label>
            )}
            {generator?.model !== "physical-string" && (
              <label>
                Output sample rate
                <select
                  value={Number(synthesis.sample_rate ?? 44100)}
                  onChange={(e) =>
                    changeSynthesis({ sample_rate: Number(e.target.value) })
                  }
                >
                  {[44100, 48000, 96000, 192000].map((rate) => (
                    <option key={rate} value={rate}>
                      {rate} Hz
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label>
              Gain
              <input
                type="number"
                min={0}
                max={1}
                step={0.01}
                value={Number(synthesis.gain ?? 0.2)}
                onChange={(e) => {
                  if (Number.isFinite(e.target.valueAsNumber))
                    changeSynthesis({ gain: e.target.valueAsNumber });
                }}
              />
            </label>
            {Object.entries(
              generator?.model === "chirp"
                ? { end_frequency: 440 }
                : generator?.model === "band-noise"
                  ? { low_frequency: 100, high_frequency: 1000, components: 64 }
                  : generator?.model === "fm"
                    ? { mod_frequency: 1, mod_index: 1, sidebands: 16 }
                    : generator?.model === "pulse"
                      ? { harmonics: 16, duty: 0.5 }
                      : {},
            ).map(([key, fallback]) => (
              <label key={key}>
                {key.replaceAll("_", " ")}
                <input
                  type="number"
                  step="any"
                  value={Number(synthesis[key] ?? fallback)}
                  onChange={(e) => {
                    if (Number.isFinite(e.target.valueAsNumber))
                      changeSynthesis({ [key]: e.target.valueAsNumber });
                  }}
                />
              </label>
            ))}
            <small>
              These controls synthesize the sound. Prompt and memory text remain
              lineage context.
            </small>
          </div>
        )}
        {ace && (
          <div className="generation-parameters">
            <label>
              Tempo (BPM, optional)
              <input
                type="number"
                min={30}
                max={300}
                value={music.bpm ?? ""}
                onChange={(e) => {
                  if (!e.target.value) changeMusic({ bpm: undefined });
                  else if (Number.isFinite(e.target.valueAsNumber))
                    changeMusic({ bpm: e.target.valueAsNumber });
                }}
              />
            </label>
            <label>
              Key (optional)
              <input
                value={music.key ?? ""}
                maxLength={20}
                onChange={(e) => changeMusic({ key: e.target.value })}
              />
            </label>
            <label>
              Lyrics (optional)
              <textarea
                maxLength={4096}
                value={music.lyrics ?? ""}
                onChange={(e) => changeMusic({ lyrics: e.target.value })}
              />
            </label>
            <small>
              Turbo music generation · 8 steps · planner off. Empty lyrics
              produce instrumental music.
            </small>
          </div>
        )}
        <div className="generation-parameters">
          <label>
            Duration (seconds)
            <input
              type="number"
              min={minDuration}
              max={maxDuration}
              step={0.1}
              required
              value={duration}
              onChange={(e) => {
                if (Number.isFinite(e.target.valueAsNumber))
                  setDuration(e.target.valueAsNumber);
              }}
              onBlur={() =>
                setDuration((d) => clampDuration(model, d, generator))
              }
            />
          </label>
          {mode === "audio" && (
            <label>
              Mutation · {Math.round(mutation * 100)}%
              <input
                type="range"
                min={0}
                max={1}
                step={0.01}
                value={mutation}
                onChange={(e) => setMutation(Number(e.target.value))}
              />
              <small>
                Low preserves more of the source; high adds more noise before
                generation.
              </small>
            </label>
          )}
        </div>
        <details className="generation-advanced">
          <summary>Generation controls</summary>
          <div className="generation-parameters">
            <label>
              Steps
              <input
                type="number"
                min={1}
                max={250}
                required
                disabled={plannerDefaults}
                value={steps}
                onChange={(e) => {
                  if (Number.isFinite(e.target.valueAsNumber))
                    setSteps(e.target.valueAsNumber);
                }}
              />
            </label>
            <label>
              Guidance
              <input
                type="number"
                min={0}
                max={25}
                step={0.1}
                required
                disabled={plannerDefaults}
                value={guidance}
                onChange={(e) => {
                  if (Number.isFinite(e.target.valueAsNumber))
                    setGuidance(e.target.valueAsNumber);
                }}
              />
            </label>
            <label>
              Seed
              <input
                type="number"
                min={-1}
                max={4294967294}
                required
                value={seed}
                onChange={(e) => {
                  if (Number.isFinite(e.target.valueAsNumber))
                    setSeed(e.target.valueAsNumber);
                }}
              />
              <small>−1 chooses a random seed.</small>
            </label>
          </div>
          <label>
            Negative prompt
            <textarea
              disabled={plannerDefaults}
              value={negative}
              onChange={(e) => setNegative(e.target.value)}
              maxLength={10000}
              placeholder="Sounds or qualities to avoid"
            />
          </label>
        </details>
        <div className="listening-submit">
          <button
            className="generation-submit"
            disabled={busy || !!generateReason}
            type="submit"
          >
            {busy ? "Working…" : "Generate sound"}
          </button>
          {!busy && generateReason && (
            <p className="action-reason">{generateReason}</p>
          )}
        </div>
      </form>
      <SpectralGeneration />
      {message && <p role="status">{message}</p>}
      {(error || optionsRead.error) && (
        <p role="alert">{error || optionsRead.error?.message}</p>
      )}
      <GenerationJobs
        retry={retry}
        jobs={jobs}
        fallbackModel={model}
        setError={setError}
      />
      <Help summary="About generation">
        <p>
          {synth
            ? "CPU synthesis: frequency and gain control the local engine."
            : "Local model worker: weights load in a fresh process for each render."}{" "}
          Reboot resets the idle gateway without terminating the stack.
          Cultivate a sound from a description, listening memories or other
          sounds; output is saved by GERM in the shared Library with its
          lineage.
        </p>
      </Help>
      <ResearchPanel library={library} connected={connected} />
      <div className="generation-library">
        <h3>Generated sounds &amp; lineage</h3>
        <AudioJukebox
          library={library}
          selected={selected}
          onSelect={(keys) => {
            setSelected(keys);
            if (keys.length) setMode("audio");
          }}
          generatedOnly
        />
      </div>
    </div>
  );
}
