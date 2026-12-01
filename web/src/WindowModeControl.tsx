import { defaultWindow, type WindowMode } from "./windowMode";
export type { WindowMode } from "./windowMode";
export function WindowModeControl({
  value,
  onChange,
  destination = "listening.seconds",
}: {
  destination?: string;
  value?: WindowMode;
  onChange: (v: WindowMode) => void;
}) {
  const w = value ?? defaultWindow;
  return (
    <fieldset className="listening-options">
      <legend>Window mode</legend>
      <label>
        Mode
        <select
          value={w.mode}
          onChange={(e) =>
            onChange({ ...w, mode: e.target.value as WindowMode["mode"] })
          }
        >
          <option value="fixed">Fixed</option>
          <option value="range">Range</option>
          <option value="listener_decides">Listener decides</option>
        </select>
      </label>
      {w.mode !== "fixed" && (
        <>
          {(["minimum", "maximum"] as const).map((k) => (
            <label key={k}>
              {k} seconds
              <input
                type="number"
                min="1"
                max="60"
                step="0.5"
                value={w[k]}
                onChange={(e) =>
                  onChange({ ...w, [k]: Number(e.target.value) })
                }
              />
            </label>
          ))}
          {w.mode === "range" ? (
            <>
              <label>
                Range seed
                <input
                  type="number"
                  min="0"
                  max="4294967294"
                  step="1"
                  value={w.seed}
                  onChange={(e) =>
                    onChange({ ...w, seed: Number(e.target.value) })
                  }
                />
              </label>
              <p>
                Seeded random → {destination} · {w.minimum}–{w.maximum} s. Added
                to the admitted modulation rack and recorded per window; remove
                explicit duration routes first.
              </p>
            </>
          ) : (
            <p>
              Enables adaptive windows within this range when situated reasoning
              is enabled. Suggestions apply at the next admitted boundary;
              signal, ring and budget limits still apply.
            </p>
          )}
        </>
      )}
    </fieldset>
  );
}
