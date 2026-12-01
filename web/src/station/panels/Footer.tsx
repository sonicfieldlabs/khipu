import type { Framing } from "../framing.ts";
import { activePrograms, type StationState } from "../store/reduce.ts";

const STEPS = [
  { label: "Signals", families: ["signal"] },
  { label: "Listening", families: ["listening", "processing"] },
  { label: "Memory", families: ["memory", "reasoning"] },
  { label: "New sounds", families: ["sounding"] },
];

export function Footer({
  state,
  framing,
}: {
  state: StationState;
  framing: Framing;
}) {
  const family = state.latest?.family;
  const cycling = activePrograms(state).length > 0;
  return (
    <footer className="station-footer">
      <span className="credit">{framing.credit ?? ""}</span>
      <ol className="chain" aria-label="Where the latest run is">
        {STEPS.map((step) => (
          <li
            key={step.label}
            aria-current={
              family && step.families.includes(family) ? "step" : undefined
            }
          >
            {step.label}
          </li>
        ))}
        <li
          aria-current={cycling ? "step" : undefined}
          aria-label={
            cycling ? "A program is cycling" : "No program is cycling"
          }
        >
          ∞
        </li>
      </ol>
    </footer>
  );
}
