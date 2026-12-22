import { externalFor } from "./khipuSettings";
import { usePrivateAction, usePrivateResult } from "./usePrivateRead";
import { listen, audioUrl, type OnMemory, type Source } from "./analysisApi";
import { useKhipu } from "./KhipuContext";
import { SpecialistEvidence } from "./SpecialistEvidence";

export function Audition({
  source,
  start = 0,
  seconds,
  label,
  onMemoryChange,
  parent,
}: {
  source: Source;
  start?: number;
  seconds: number;
  label: string;
  onMemoryChange: OnMemory;
  parent?: string;
}) {
  const { options, flushReasoning } = useKhipu();
  const action = usePrivateAction(),
    receipt = usePrivateResult<any>();
  const settings = options.source;
  const at = Math.min(60, seconds);
  const event = receipt.value?.listening_event;
  function run() {
    receipt.clear();
    void action.run(async (signal) => {
      await flushReasoning();
      signal.throwIfAborted();
      const value = await listen("/run", {
        signal,
        timeout: 920000,
        body: {
          kind: "library",
          label,
          ref: source.key,
          expected_source_sha256: source.sha256,
          start_seconds: start,
          seconds: at,
          route_preset: settings.route_preset,
          model_id: settings.audio_model ? null : settings.model_id,
          audio_model: settings.audio_model,
          listening_mode: settings.listening_mode,
          specialist_tasks: settings.specialist_tasks,
          specialist_deployments: settings.specialist_deployments,
          speech_language: settings.speech_language,
          speech_vad: settings.speech_vad,
          speech_task: settings.speech_task,
          speech_alignment: settings.speech_alignment,
          retention_mode:
            options.retention_mode ??
            (options.memory === "record_audio"
              ? "preserve"
              : "do_not_preserve"),
          buffer_ttl_seconds: options.buffer_ttl_seconds,
          ...externalFor({ kind: "library", ref: source.key }, settings),
          ...(parent
            ? {
                declared_lineage: {
                  parent_akousma_ids: [parent],
                  operation: "processing",
                  relations: [
                    { type: "variant_of", target_akousma_id: parent },
                  ],
                },
              }
            : {}),
        },
      });
      signal.throwIfAborted();
      const response = value.result?.result ?? value.result;
      receipt.retain(response);
      onMemoryChange(response?.akousma_id ?? null);
    });
  }
  return (
    <article>
      <h4>
        {label} · {start.toFixed(2)}–{(start + at).toFixed(2)} s
      </h4>
      <audio
        key={source.key}
        aria-label={"Play " + label}
        controls
        preload="none"
        src={audioUrl(source) + "#t=" + start + "," + (start + at)}
        onTimeUpdate={(e) => {
          if (
            e.currentTarget.currentTime >= start + at &&
            !e.currentTarget.paused
          )
            e.currentTarget.pause();
        }}
      />
      <button
        type="button"
        disabled={
          action.busy || !at || start < 0 || start + at > source.duration + 1e-8
        }
        onClick={run}
      >
        {action.busy ? "Listening…" : "Listen · " + settings.route_preset}
      </button>
      {action.error && <p role="alert">{action.error}</p>}
      {receipt.value && (
        <>
          <p className="break">
            {receipt.value.outcome} {receipt.value.akousma_id}
          </p>
          <p>{event?.aggregate?.short_summary}</p>
          <SpecialistEvidence
            disagreements={event?.disagreements}
            lanes={event?.specialist_evidence ?? []}
            audioKey={source.key}
            original
          />
        </>
      )}
    </article>
  );
}
