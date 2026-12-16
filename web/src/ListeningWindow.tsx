import { useKhipu } from "./KhipuContext";
import { SpecialistControls, activeDeployment } from "./SpecialistControls";
import type { Source } from "./khipuSettings";

export function ListeningWindow({
  source,
  onChange,
}: {
  source: Source;
  onChange: (value: Partial<Source>) => void;
}) {
  const { catalog } = useKhipu();
  const speech = catalog.specialistTasks?.find((t) => t.id === "transcribe");
  const whisper =
    speech && activeDeployment(source, speech)?.adapter === "openai-whisper";
  const registered = catalog.radioSources.find(
    (s) => s.id === source.ref,
  )?.max_seconds;
  const maximum =
    source.kind === "microphone"
      ? 20
      : source.kind === "radio"
        ? Math.min(60, registered ?? 30)
        : 60;
  return (
    <fieldset className="listening-options">
      <legend>Listening window</legend>
      <p>
        Up to {maximum} seconds; source permissions and Covenant limits still
        apply.
      </p>
      <div role="group" aria-label="Window shortcuts">
        {[10, 20, 30].map((seconds) => (
          <button
            key={seconds}
            type="button"
            disabled={seconds > maximum}
            title={
              seconds > maximum
                ? `Available window is at most ${maximum} seconds`
                : undefined
            }
            onClick={() => onChange({ seconds })}
          >
            {seconds} s
          </button>
        ))}
      </div>
      <label>
        Duration (seconds)
        <input
          type="number"
          min="1"
          max={maximum}
          step="1"
          value={source.seconds ?? 10}
          onChange={(e) => onChange({ seconds: Number(e.target.value) })}
        />
      </label>
      {source.kind === "microphone" && (
        <label>
          Historical end (captured-audio seconds; blank uses latest)
          <input
            type="number"
            min="0"
            step="0.1"
            value={source.live_end_seconds ?? ""}
            onChange={(e) =>
              onChange({
                live_end_seconds:
                  e.target.value === "" ? null : Number(e.target.value),
              })
            }
          />
        </label>
      )}
      <SpecialistControls
        source={source}
        onChange={onChange}
        tasks={catalog.specialistTasks || []}
        limit={catalog.specialistLimit ?? 3}
      />
      {source.specialist_tasks?.includes("transcribe") && (
        <>
          <label>
            Speech language
            <select
              value={source.speech_language ?? ""}
              onChange={(e) =>
                onChange({
                  speech_language: (e.target.value ||
                    null) as Source["speech_language"],
                })
              }
            >
              <option value="">Detect automatically</option>
              {["English", "Spanish", "Portuguese"].map((language) => (
                <option key={language}>{language}</option>
              ))}
            </select>
          </label>
          {!whisper && (
            <>
              <label>
                <input
                  type="checkbox"
                  checked={source.speech_vad ?? true}
                  onChange={(e) => onChange({ speech_vad: e.target.checked })}
                />
                Speech detection before transcription
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={source.speech_alignment ?? false}
                  onChange={(e) =>
                    onChange({ speech_alignment: e.target.checked })
                  }
                />
                Align transcript words to audio
              </label>
              <p>
                Speech detection affects only transcription. Other listening
                evidence stays active.
              </p>
            </>
          )}
        </>
      )}
    </fieldset>
  );
}
