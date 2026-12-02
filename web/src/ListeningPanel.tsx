import { catalogueState } from "./catalogueState";
import { ListeningWindow } from "./ListeningWindow";
import { SpecialistEvidence } from "./SpecialistEvidence";
import { useEffect, useRef, useState } from "react";
import { useKhipu } from "./KhipuContext";
import { listeningModelPatch } from "./khipuSettings";
import { scoped } from "./api";
import type { ListeningSource } from "./listeningSource";
import { Help, Reason, StatusChip } from "./ui";

const title = (mode: string) =>
  mode
    .replace(/-listening$/, "")
    .replaceAll("-", " ")
    .replace(/^./, (c) => c.toUpperCase());
const api = scoped(
  "/api/owner/listening",
  "Oída could not complete this request",
);

export function ListeningPanel({
  source,
  connected,
  onMemoryChange,
}: {
  source: ListeningSource | null;
  connected: boolean;
  onMemoryChange: (recordId: string | null) => void;
}) {
  const {
    options: settings,
    setOptions: setSettings,
    flushReasoning,
    catalog,
  } = useKhipu();
  const ready_catalog = catalog.engine !== null;
  const modelId =
      catalog.models.find(
        (m) =>
          m.audio_model?.deployment_id ===
            settings.source.audio_model?.deployment_id &&
          settings.source.audio_model,
      )?.id ||
      settings.source.model_id ||
      "",
    route = settings.source.route_preset,
    modality = settings.source.listening_mode || "";
  const setModelId = (value: string) =>
    setSettings((o) => ({
      ...o,
      source: {
        ...o.source,
        ...listeningModelPatch(
          catalog.models.find((m) => m.id === value) ??
            (value ? { id: value } : undefined),
        ),
      },
    }));
  const setRoute = (value: string) =>
    setSettings((o) => ({
      ...o,
      source: { ...o.source, route_preset: value },
    }));
  const setModality = (value: string) =>
    setSettings((o) => ({
      ...o,
      source: { ...o.source, listening_mode: value || null },
    }));
  useEffect(() => {
    if (
      !settings.source.model_id &&
      !settings.source.audio_model &&
      catalog.models.length
    ) {
      const chosen =
        catalog.models.find((m) => m.available && m.loaded)?.id ||
        catalog.models.find((m) => m.available)?.id;
      if (chosen) setModelId(chosen);
    }
  }, [catalog.models, settings.source.model_id, settings.source.audio_model]);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<any>(null);
  const [inspect, setInspect] = useState(false);
  const [submitted, setSubmitted] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const cosmic = source?.kind === "cosmic";
  const preset = catalog.routes.find((p) => p.id === route);
  const measured = preset?.moss_passes.length === 0;
  const hasSpecialists = !cosmic && !!settings.source.specialist_tasks?.length;
  const model = catalog.models.find((m) => m.id === modelId);
  const chain = catalog.commands.find(
    (c) => c.command === preset?.akouo_command,
  );
  // Only Oída's registered capture sources carry consent. A station that exists
  // in the packaged catalogue is a candidate until the workspace manifest admits it.
  const radioReady =
    source?.kind !== "radio" ||
    catalog.radioSources.some(
      (s) => s.id === source.ref && s.consent === "granted",
    );
  const ready =
    connected &&
    ready_catalog &&
    !!source &&
    radioReady &&
    (cosmic ||
      !!(preset?.enabled_by_default && (measured || model?.available)));
  const reason = !connected
    ? ""
    : !ready_catalog
      ? catalog.loaded
        ? "Oída’s listening catalog is unavailable; reload options"
        : "Reading Oída’s model catalog…"
      : !source
        ? "Choose a source in Sources"
        : !radioReady
          ? "This station previews only; its capture is not configured in Oída"
          : !cosmic && !preset?.enabled_by_default
            ? "Choose an available listening route"
            : !cosmic && !measured && !model?.available
              ? "Choose an available audio model"
              : "";
  async function listen() {
    if (!ready || !source || busy) return;
    const controller = new AbortController();
    request.current = controller;
    const description = `${source.label} · ${cosmic ? `${source.mode} observation` : `${preset?.name} / ${modality ? title(modality) : "Route modalities"} / ${measured ? (hasSpecialists ? "DSP and selected specialists" : "DSP only") : model?.name}`}`;
    setSubmitted(description);
    setBusy(true);
    setError("");
    setResult(null);
    setInspect(false);
    const { getStartSeconds, ...selectedSource } = source;
    try {
      await flushReasoning();
      const value = await api("/run", {
        signal: controller.signal,
        timeout: 920000,
        limit: 2 * 1024 * 1024,
        body: {
          ...selectedSource,
          ...(settings.aperture ? { aperture: settings.aperture } : {}),
          start_seconds: getStartSeconds?.() ?? settings.source.start_seconds,
          seconds: settings.source.seconds ?? 10,
          live_end_seconds: settings.source.live_end_seconds ?? null,
          speech_vad: settings.source.speech_vad ?? true,
          speech_language: settings.source.speech_language ?? null,
          speech_alignment: settings.source.speech_alignment ?? false,
          retain_library_audio:
            settings.retention_mode === "preserve" ||
            settings.memory === "record_audio",
          retention_mode:
            settings.retention_mode ??
            (settings.memory === "record_audio"
              ? "preserve"
              : "do_not_preserve"),
          ...(settings.retention_mode === "temp_buffer" &&
          settings.buffer_ttl_seconds
            ? { buffer_ttl_seconds: settings.buffer_ttl_seconds }
            : {}),
          allow_external_audio: !!settings.source.allow_external_audio,
          model_id: !cosmic && !settings.source.audio_model ? modelId : null,
          ...(!cosmic && settings.source.audio_model
            ? { audio_model: settings.source.audio_model }
            : {}),
          route_preset: route,
          specialist_tasks: !cosmic
            ? settings.source.specialist_tasks || []
            : [],
          specialist_deployments: !cosmic
            ? Object.fromEntries(
                Object.entries(settings.source.specialist_deployments || {})
                  .filter(([task]) =>
                    (settings.source.specialist_tasks || []).includes(
                      task as "tag_events" | "track_beats" | "transcribe",
                    ),
                  )
                  .map(([task, deployment]) => [
                    task,
                    deployment?.deployment_id ?? null,
                  ]),
              )
            : {},
          listening_mode: !cosmic && modality ? modality : null,
        },
      });
      if (!controller.signal.aborted) {
        setResult(value);
        const response = value.result?.result ?? value.result;
        onMemoryChange(response?.akousma_id ?? null);
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        setError(e instanceof Error ? e.message : "Listening failed");
        onMemoryChange(null);
      }
    } finally {
      if (!controller.signal.aborted) {
        setBusy(false);
        catalog.refresh();
      }
    }
  }
  const payload = result?.result?.result ?? result?.result;
  const event = payload?.listening_event;
  const summary = event?.aggregate?.short_summary;
  const warnings: string[] = event?.aggregate?.warnings ?? [];
  const window = settings.source.seconds ?? 10;
  return (
    <div className="listening-console">
      {event?.listening_task_status?.map((task: any) => (
        <p key={task.task}>
          {task.task}: {task.status}
          {task.reason ? ` · ${task.reason}` : ""}
        </p>
      ))}
      <SpecialistEvidence lanes={event?.specialist_evidence || []} />
      <div className="listening-source">
        <div>
          <span className="source-number">SIGNAL FROM SOURCES</span>
          <h3>{source?.label ?? "No signal selected"}</h3>
          <small>
            {!source
              ? "Enable a source and select it on the dial."
              : cosmic
                ? `Cosmoaudition · ${source.mode === "fixture" ? "recorded fixture" : "live provider"} · observation`
                : source.kind === "radio"
                  ? `World radio · next ${window} s when you listen`
                  : source.kind === "microphone"
                    ? `Mac input · up to ${window} s from the buffer`
                    : `${source.kind === "simulated" ? "Designed" : source.kind === "library" ? "Library" : "Uploaded"} audio · ${window} s from the player position`}
          </small>
        </div>
        <a href="#signals">Change source ↑</a>
      </div>
      {!connected ? (
        <p className="unavailable">
          Connect the local Oída service to configure listening.
        </p>
      ) : (
        <>
          <div className="listening-engine">
            <StatusChip active={!!catalog.engine?.loaded_models.length}>
              {catalog.engine
                ? catalog.engine.loaded_models.length
                  ? "Model loaded"
                  : "No model loaded"
                : "Reading engine…"}
            </StatusChip>
            <small>
              {catalog.engine?.loaded_models.join(", ") ||
                "Models load on the Mac when listening starts"}
              {catalog.engine?.device &&
                ` · ${catalog.engine.device.toUpperCase()}`}
            </small>
            <button onClick={() => catalog.refresh()}>Refresh</button>
          </div>
          {catalog.error && <p role="alert">{catalog.error}</p>}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void listen();
            }}
          >
            {!cosmic && (
              <ListeningWindow
                source={settings.source}
                onChange={(value) =>
                  setSettings((o) => ({
                    ...o,
                    source: { ...o.source, ...value },
                  }))
                }
              />
            )}
            <div className="listening-options">
              {!cosmic &&
                (source?.kind === "file" ||
                  source?.kind === "library" ||
                  source?.kind === "simulated") && (
                  <label>
                    Start position (seconds)
                    <input
                      type="number"
                      min="0"
                      step="0.1"
                      value={settings.source.start_seconds}
                      onChange={(e) =>
                        setSettings((o) => ({
                          ...o,
                          source: {
                            ...o.source,
                            start_seconds: Number(e.target.value),
                          },
                        }))
                      }
                    />
                  </label>
                )}
              <label>
                <input
                  type="checkbox"
                  checked={!!settings.source.allow_external_audio}
                  onChange={(e) =>
                    setSettings((o) => ({
                      ...o,
                      source: {
                        ...o.source,
                        allow_external_audio: e.target.checked,
                      },
                    }))
                  }
                />
                Permit cloud audio for this source and its re-listenings
              </label>
              <label>
                Audio understanding model{" "}
                <small className="shared-chip">Shared</small>
                <select
                  value={modelId}
                  onChange={(e) => setModelId(e.target.value)}
                  disabled={!ready_catalog || cosmic || measured || busy}
                  aria-describedby="listening-model-detail"
                >
                  {!modelId && <option value="">No available model</option>}
                  {catalog.models.map((m) => {
                    const statusLabel = catalogueState(m);
                    return (
                      <option
                        key={m.id}
                        value={m.id}
                        title={m.unavailable_reason}
                        disabled={!m.available}
                      >
                        {m.name} · {statusLabel}
                      </option>
                    );
                  })}
                </select>
              </label>
              <label>
                Listening route <small className="shared-chip">Shared</small>
                <select
                  value={cosmic ? "observation" : route}
                  onChange={(e) => setRoute(e.target.value)}
                  disabled={!ready_catalog || cosmic || busy}
                  aria-describedby="listening-route-detail"
                >
                  {cosmic && (
                    <option value="observation">Structured observation</option>
                  )}
                  {catalog.routes.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                AKOÚŌ listening modality{" "}
                <small className="shared-chip">Shared</small>
                <select
                  value={cosmic ? "" : modality}
                  onChange={(e) => setModality(e.target.value)}
                  disabled={!ready_catalog || cosmic || busy}
                  aria-describedby="listening-modality-detail"
                >
                  <option value="">
                    {cosmic
                      ? "Observation contract"
                      : "Use the route’s modalities"}
                  </option>
                  {catalog.modalities.map((m) => (
                    <option key={m} value={m}>
                      {title(m)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {!cosmic && !!catalog.specialistTasks.length && (
              <fieldset disabled={busy} className="specialist-tasks">
                <legend>Additional evidence</legend>
                <div className="discovery-switches">
                  {catalog.specialistTasks.map((task) => (
                    <label
                      key={task.id}
                      className="source-check"
                      title={task.detail}
                    >
                      <input
                        type="checkbox"
                        checked={(
                          settings.source.specialist_tasks || []
                        ).includes(task.id)}
                        disabled={!task.available}
                        onChange={(e) =>
                          setSettings((o) => ({
                            ...o,
                            source: {
                              ...o.source,
                              specialist_deployments: Object.fromEntries(
                                Object.entries(
                                  o.source.specialist_deployments || {},
                                ).filter(
                                  ([id]) => e.target.checked || id !== task.id,
                                ),
                              ),
                              specialist_tasks: e.target.checked
                                ? [
                                    ...(o.source.specialist_tasks || []).filter(
                                      (id) => id !== task.id,
                                    ),
                                    task.id,
                                  ]
                                : (o.source.specialist_tasks || []).filter(
                                    (id) => id !== task.id,
                                  ),
                            },
                          }))
                        }
                      />
                      {task.name}
                    </label>
                  ))}
                </div>
                {(catalog.specialistTasks.some(
                  (task) => (task.deployments?.length ?? 0) > 1,
                ) ||
                  !!Object.keys(settings.source.specialist_deployments || {})
                    .length) && (
                  <div className="specialist-deployments">
                    {catalog.specialistTasks
                      .filter(
                        (task) =>
                          (task.deployments?.length ?? 0) > 0 &&
                          (settings.source.specialist_tasks || []).includes(
                            task.id,
                          ),
                      )
                      .map((task) => {
                        const deployments = task.deployments!;
                        const selected =
                          settings.source.specialist_deployments?.[task.id]
                            ?.deployment_id ??
                          deployments.find((d) => d.default)?.id;
                        return (
                          <label key={task.id}>
                            {task.name} deployment
                            <select
                              value={selected}
                              disabled={busy}
                              onChange={(e) => {
                                const picked = deployments.find(
                                  (d) => d.id === e.target.value,
                                );
                                const deployment = {
                                  provider_id: "oida_specialists" as const,
                                  model_id: task.id,
                                  deployment_id: e.target.value,
                                };
                                setSettings((o) => ({
                                  ...o,
                                  source: {
                                    ...o.source,
                                    specialist_deployments: {
                                      ...o.source.specialist_deployments,
                                      [task.id]: picked?.default
                                        ? null
                                        : deployment,
                                    },
                                  },
                                }));
                              }}
                            >
                              {deployments.map((deployment) => (
                                <option
                                  key={deployment.id}
                                  value={deployment.id}
                                  disabled={!deployment.available}
                                  title={deployment.detail}
                                >
                                  {deployment.id}
                                  {deployment.default ? " · default" : ""}
                                  {!deployment.available
                                    ? " · unavailable"
                                    : ""}
                                </option>
                              ))}
                            </select>
                          </label>
                        );
                      })}
                  </div>
                )}
              </fieldset>
            )}
            <Help summary="About the model, route and modality">
              <p id="listening-model-detail">
                {cosmic
                  ? "These data do not enter an audio model. Oída receives an attributed observation through its existing Cosmoaudition route."
                  : measured
                    ? hasSpecialists
                      ? "This route measures the signal with DSP and runs the selected specialists."
                      : "This route measures the signal with DSP. No audio model is invoked."
                    : model
                      ? model.description
                      : "Available models are read from Oída on this Mac."}
                {!cosmic && !measured && model && (
                  <>
                    {" "}
                    {model.size_gb
                      ? `${model.size_gb.toFixed(1)} GB weights · `
                      : ""}
                    {model.loaded
                      ? "Resident in memory."
                      : model.installed
                        ? "Installed locally; loads on first use."
                        : "Unavailable locally."}
                  </>
                )}
              </p>
              <p id="listening-route-detail">
                {cosmic
                  ? "Keeps source values, time, units, and provenance. No sonification or model-heard claim is produced."
                  : preset?.description}
                {!cosmic && preset && (
                  <>
                    {" "}
                    {preset.moss_passes.length
                      ? `Analysis passes: ${preset.moss_passes.join(", ")}.`
                      : "Measured signal only."}
                  </>
                )}
                {!cosmic &&
                  catalog.allRoutes.some(
                    (r) =>
                      !r.enabled_by_default &&
                      (r.id === "auto" || r.id === "auto-speech"),
                  ) && (
                    <>
                      {" "}
                      Automatic routing (<code>auto</code>) is hidden until a
                      routing decider is enabled in{" "}
                      <a href="/connections">Connections</a>.
                    </>
                  )}
              </p>
              <p id="listening-modality-detail">
                {cosmic
                  ? "The non-acoustic observation retains its own evidence limits."
                  : modality
                    ? `${title(modality)} interprets the evidence produced by the selected route.`
                    : chain?.summary}
                {!cosmic && !modality && chain && (
                  <> Route modalities: {chain.modes.map(title).join(" · ")}.</>
                )}
                {!cosmic &&
                  " Modalities guide interpretation; they do not change the input device or create missing evidence."}
              </p>
              {!cosmic && !!catalog.specialistTasks.length && (
                <p>
                  Specialists analyse the same excerpt locally. Event and beat
                  workers accept up to 10 seconds; longer requests retain an
                  explicit duration-limit result. Scores and timing remain
                  hypotheses.
                </p>
              )}
              <p>Each listen saves its Auditum record to private Memory.</p>
            </Help>
            <div className="listening-submit">
              <button type="submit" disabled={!ready || busy}>
                {busy ? "Listening…" : "Listen through Oída"}
              </button>
              <Reason>{!busy && !ready ? reason : ""}</Reason>
            </div>
          </form>
        </>
      )}
      {busy && (
        <div role="status">
          <p>Listening to {submitted}.</p>
          <small>
            Loading a model or running several passes can take a few minutes.
            You can move between sections while this completes.
          </small>
        </div>
      )}
      {error && (
        <div role="alert">
          <p>{error}</p>
          <small>{submitted}</small>
        </div>
      )}
      {result && (
        <div className="listening-result" role="status">
          <span className="source-number">
            {result.kind === "observation"
              ? "OBSERVATION RECEIVED"
              : "LISTENING RESULT"}
          </span>
          <h3>{result.source}</h3>
          <small>{submitted}</small>
          <p>
            {payload?.status ?? "Response received"}
            {event?.segment?.duration_ms != null &&
              ` · ${(event.segment.duration_ms / 1000).toFixed(1)} seconds`}
          </p>
          {payload?.akousma_id ? (
            <p>
              <a href="#memory">Auditum saved · View in Memory ↓</a>
            </p>
          ) : (
            <p role="alert">
              {payload?.shared_error ??
                "This result was not saved to Memory. Check the owner’s retention decision before retrying."}
            </p>
          )}
          {summary && (
            <>
              <h4>Listening interpretation</h4>
              <p>{summary}</p>
            </>
          )}
          {!!warnings.length && (
            <details>
              <summary>Evidence limits ({warnings.length})</summary>
              <ul>
                {warnings.map((warning, index) => (
                  <li key={index}>{warning}</li>
                ))}
              </ul>
            </details>
          )}
          <details
            open={inspect}
            onToggle={(e) => setInspect(e.currentTarget.open)}
          >
            <summary>Inspect listening evidence and receipt</summary>
            {inspect && <pre>{JSON.stringify(result, null, 2)}</pre>}
          </details>
        </div>
      )}
    </div>
  );
}
