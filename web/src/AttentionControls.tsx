import { Toggle } from "./Toggle";
export type Attention = {
  follow_patterns: boolean;
  seek_contrast: boolean;
  trace_recurrence: boolean;
  widen_field: boolean;
};
export const defaultAttention: Attention = {
  follow_patterns: true,
  seek_contrast: false,
  trace_recurrence: true,
  widen_field: false,
};
export type Boundaries = {
  time_seconds: number;
  max_operations: number;
  scope: "source" | "library" | "discovery";
  stop_when_stagnant: boolean;
  patience: number;
  max_output_tokens: number;
  /** What the time window means for work already admitted. */
  deadline?: "admission" | "cancel";
};
export const defaultBoundaries: Boundaries = {
  time_seconds: 600,
  max_operations: 12,
  scope: "library",
  stop_when_stagnant: true,
  patience: 2,
  max_output_tokens: 2200,
  deadline: "admission",
};
export function AttentionControls({
  value,
  onChange,
}: {
  value: Attention;
  onChange: (v: Attention) => void;
}) {
  const items = [
    ["follow_patterns", "Follow patterns"],
    ["seek_contrast", "Seek contrast"],
    ["trace_recurrence", "Trace recurrence"],
    ["widen_field", "Widen the field"],
  ] as const;
  return (
    <div className="attention-switches">
      {items.map(([key, label]) => (
        <Toggle
          key={key}
          label={label}
          checked={value[key]}
          onChange={(on) => onChange({ ...value, [key]: on })}
        />
      ))}
    </div>
  );
}
export function BoundaryControls({
  value,
  onChange,
}: {
  value: Boundaries;
  onChange: (v: Boundaries) => void;
}) {
  function patch(v: Partial<Boundaries>) {
    onChange({ ...value, ...v });
  }
  return (
    <>
      <div className="boundary-grid">
        <label>
          Time window (minutes)
          <input
            type="number"
            min={1}
            max={240}
            value={value.time_seconds / 60}
            onChange={(e) =>
              patch({ time_seconds: Number(e.target.value) * 60 })
            }
          />
        </label>
        <label>
          Compute budget (operations)
          <input
            type="number"
            min={1}
            max={200}
            value={value.max_operations}
            onChange={(e) => patch({ max_operations: Number(e.target.value) })}
          />
        </label>
        <label>
          Source territory
          <select
            value={value.scope}
            onChange={(e) =>
              patch({ scope: e.target.value as Boundaries["scope"] })
            }
          >
            <option value="source">Original source only</option>
            <option value="library">Selected sources + Library</option>
            <option value="discovery">
              Selected sources + Discovery locations
            </option>
          </select>
        </label>
        <label>
          LLM output token cap
          <input
            type="number"
            min={256}
            max={4096}
            step={1}
            value={value.max_output_tokens}
            onChange={(e) =>
              patch({ max_output_tokens: Number(e.target.value) })
            }
          />
        </label>
        <label>
          When the time window ends
          <select
            value={value.deadline ?? "admission"}
            onChange={(e) =>
              patch({ deadline: e.target.value as Boundaries["deadline"] })
            }
          >
            <option value="admission">Admitted work finishes</option>
            <option value="cancel">Admitted listening stops</option>
          </select>
        </label>
        <Toggle
          label="Stop when no new relation appears"
          checked={value.stop_when_stagnant}
          onChange={(v) => patch({ stop_when_stagnant: v })}
        />
        <label>
          Patience (cycles)
          <input
            type="number"
            min={1}
            max={8}
            disabled={!value.stop_when_stagnant}
            value={value.patience}
            onChange={(e) => patch({ patience: Number(e.target.value) })}
          />
        </label>
      </div>
      <p className="source-detail">
        One operation admits a listening pipeline, reasoning decision, source
        search, or generation job. Time includes pauses. No new work starts
        after a limit.{" "}
        {value.deadline === "cancel"
          ? "The time window is also a deadline: a listening that cannot finish before it is stopped by Oída and its partial result discarded."
          : "Work already admitted can finish, so a run can end after its window."}
      </p>
    </>
  );
}
export function BudgetSummary({
  limits,
  cycles,
  generate,
}: {
  limits: Boundaries;
  cycles: number;
  generate: boolean;
}) {
  return (
    <p className="budget-summary">
      {limits.time_seconds / 60} min
      {limits.deadline === "cancel"
        ? " (a deadline)"
        : " (admission only)"} · {limits.max_operations} operations · {cycles}{" "}
      cycle{cycles === 1 ? "" : "s"} maximum ·{" "}
      {limits.scope === "source"
        ? "original source"
        : limits.scope === "library"
          ? "selected sources + Library"
          : "selected sources + permitted Discovery locations"}{" "}
      · generation {generate ? "permitted" : "off"}. Stops{" "}
      {limits.stop_when_stagnant
        ? `after ${limits.patience} cycles without a new evidenced relation, or at the first limit.`
        : "at the first limit."}
    </p>
  );
}
