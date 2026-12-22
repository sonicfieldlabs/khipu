import type { Source } from "./khipuSettings";
import { externalFor, type Disclosure } from "./khipuSettings";

const labels = {
  audio: "Audio from this source",
  speech: "Voices and transcripts",
  text: "Questions and listening accounts",
  memory: "Retained memory and comparisons",
  web: "Web queries",
} as const;

export function ExternalPermissions({
  source,
  value,
  change,
}: {
  source: Pick<Source, "kind" | "ref">;
  value: Disclosure;
  change: (next: Disclosure) => void;
}) {
  if (!source.ref || source.kind === "cosmic") return null;
  const selected = externalFor(source, value);
  const grant = selected.external;
  return (
    <details className="control-details">
      <summary>External processing · {grant ? "custom" : "off"}</summary>
      <small>
        Applies to this source and its re-listenings. Raw audio may include
        voices, so it requires both audio and voice permission. Provider limits
        and source terms still apply.
      </small>
      {(Object.keys(labels) as (keyof typeof labels)[]).map((key) => (
        <label key={key}>
          <input
            type="checkbox"
            checked={
              key === "audio" ? !!selected.allow_external_audio : !!grant?.[key]
            }
            onChange={(e) => {
              const checked = e.target.checked;
              const next = { kind: source.kind, ref: source.ref, ...grant };
              let audio = !!selected.allow_external_audio;
              if (key === "audio") audio = checked;
              else next[key] = checked;
              change({
                allow_external_audio: audio,
                external:
                  audio || next.text || next.memory || next.speech || next.web
                    ? next
                    : null,
              });
            }}
          />
          {labels[key]}
        </label>
      ))}
    </details>
  );
}
