import { Toggle } from "./Toggle";
import type { Options } from "./khipuSettings";
export function EcologyControls({
  value,
  onChange,
}: {
  value: Options;
  onChange: (v: Options) => void;
}) {
  return (
    <details>
      <summary>Recursive listening recipe</summary>
      <Toggle
        label="Share identical Library analyses within this execution"
        checked={!!value.share_analysis}
        onChange={(share_analysis) => onChange({ ...value, share_analysis })}
      />
      <label>
        Acoustic memory route
        <select
          value={value.acoustic_retrieval || "off"}
          onChange={(e) =>
            onChange({
              ...value,
              acoustic_retrieval: e.target
                .value as Options["acoustic_retrieval"],
            })
          }
        >
          <option value="off">Off</option>
          <option value="related">Related sounds</option>
          <option value="contrast">Contrast within retrieved sounds</option>
        </select>
      </label>
      <Toggle
        label="Review one generated sound after each run"
        checked={!!value.review_generation}
        onChange={(review_generation) =>
          onChange({ ...value, review_generation })
        }
      />
      <p className="source-detail">
        Uses the current specialists, model and bounded listening window. Shared
        analysis is one observation, not several witnesses. Generated reviews
        remain separate from source evidence. Acoustic search uses the existing
        index; unindexed sounds report unavailable.
      </p>
    </details>
  );
}
