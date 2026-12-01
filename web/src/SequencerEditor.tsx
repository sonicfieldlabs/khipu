import { useRef, useState } from "react";
import { sequencerValue } from "./modulation";
import type { SequencerSourceSpec } from "./modulation";

const VIEW = { width: 640, height: 96, pad: 6 };

/**
 * The drawn sequence and the drawn envelope are the same model: bars are values,
 * `once & hold` plus `linear` interpolation over seconds is an envelope. The SVG
 * is fully keyboard-operable and announces every focused step.
 */
export function SequencerEditor({
  spec,
  onChange,
}: {
  spec: SequencerSourceSpec;
  onChange: (patch: Partial<SequencerSourceSpec>) => void;
}) {
  const [focus, setFocus] = useState(0);
  const [announcement, setAnnouncement] = useState("");
  const dragging = useRef(false);
  const surface = useRef<SVGSVGElement | null>(null);
  const values = spec.values;
  const count = values.length;
  const stepWidth = VIEW.width / count;
  const inSteps = spec.step_length_steps != null;

  const announce = (index: number, value: number) =>
    setAnnouncement(`Step ${index + 1} · ${value.toFixed(2)}`);

  function setValues(next: number[], index: number) {
    onChange({ values: next });
    announce(index, next[index]);
  }

  function stepFromEvent(event: React.PointerEvent<SVGSVGElement>) {
    const box = surface.current?.getBoundingClientRect();
    if (!box) return null;
    const x = ((event.clientX - box.left) / box.width) * VIEW.width;
    const y = ((event.clientY - box.top) / box.height) * VIEW.height;
    const index = Math.max(0, Math.min(count - 1, Math.floor(x / stepWidth)));
    return { index, value: Math.max(0, Math.min(1, 1 - y / VIEW.height)) };
  }

  function onPointer(event: React.PointerEvent<SVGSVGElement>) {
    const target = stepFromEvent(event);
    if (!target) return;
    const next = [...values];
    next[target.index] = Math.round(target.value * 100) / 100;
    setValues(next, target.index);
    if (focus !== target.index) setFocus(target.index);
  }

  function onKeyDown(event: React.KeyboardEvent<SVGSVGElement>) {
    if (event.key === "ArrowLeft" && focus > 0) {
      setFocus(focus - 1);
      announce(focus - 1, values[focus - 1]);
      event.preventDefault();
    } else if (event.key === "ArrowRight" && focus < count - 1) {
      setFocus(focus + 1);
      announce(focus + 1, values[focus + 1]);
      event.preventDefault();
    } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      const amount =
        (event.key === "ArrowUp" ? 1 : -1) * (event.shiftKey ? 0.01 : 0.05);
      const next = [...values];
      next[focus] =
        Math.round(Math.max(0, Math.min(1, next[focus] + amount)) * 100) / 100;
      setValues(next, focus);
      event.preventDefault();
    } else if (/^[0-9]$/.test(event.key)) {
      const next = [...values];
      next[focus] = Number(event.key) / 10;
      setValues(next, focus);
      event.preventDefault();
    }
  }

  // The drawn curve is the model, not a second implementation of it: the same
  // evaluator the engine samples decides every point, so swing, ping-pong and
  // once-and-hold are shown exactly as they will run.
  const interpolated: string[] = [];
  if (spec.interpolate !== "none") {
    const span = count * (inSteps ? 1 : (spec.step_length_seconds ?? 1));
    for (let pixel = 0; pixel <= VIEW.width; pixel += 4) {
      const position = (pixel / VIEW.width) * span;
      const sampled = sequencerValue(
        spec,
        inSteps ? 0 : position,
        inSteps ? position : 0,
      );
      if (sampled.value == null) continue;
      const y =
        VIEW.height - VIEW.pad - sampled.value * (VIEW.height - 2 * VIEW.pad);
      interpolated.push(`${pixel},${y.toFixed(1)}`);
    }
  }

  return (
    <div className="seq-editor">
      <svg
        ref={surface}
        className="seq-surface"
        viewBox={`0 0 ${VIEW.width} ${VIEW.height}`}
        role="application"
        tabIndex={0}
        aria-label={`Sequencer with ${count} steps; step ${focus + 1} focused`}
        onPointerDown={(event) => {
          dragging.current = true;
          event.currentTarget.setPointerCapture(event.pointerId);
          onPointer(event);
        }}
        onPointerMove={(event) => {
          if (dragging.current) onPointer(event);
        }}
        onPointerUp={(event) => {
          dragging.current = false;
          if (event.currentTarget.hasPointerCapture(event.pointerId))
            event.currentTarget.releasePointerCapture(event.pointerId);
        }}
        onPointerCancel={() => (dragging.current = false)}
        onKeyDown={onKeyDown}
      >
        {values.map((value, index) => (
          <g key={index}>
            <rect
              x={index * stepWidth + 1}
              y={VIEW.height - VIEW.pad - value * (VIEW.height - 2 * VIEW.pad)}
              width={Math.max(2, stepWidth - 2)}
              height={Math.max(1, value * (VIEW.height - 2 * VIEW.pad))}
              className="seq-bar"
              data-focus={index === focus}
            />
            <rect
              x={index * stepWidth}
              y={0}
              width={stepWidth}
              height={VIEW.height}
              className="seq-hit"
            />
          </g>
        ))}
        {interpolated.length > 0 && (
          <polyline
            points={interpolated.join(" ")}
            fill="none"
            className="seq-curve"
          />
        )}
      </svg>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      <small>
        Click or drag to draw. Keyboard: ← → move, ↑ ↓ change (Shift for fine),
        0–9 set tenths.
      </small>
      <div className="control-grid">
        <label>
          Steps
          <input
            type="number"
            min={1}
            max={64}
            value={count}
            onChange={(event) => {
              const target = Math.max(
                1,
                Math.min(64, Number(event.target.value) || 1),
              );
              const next = Array.from(
                { length: target },
                (_, index) => values[index] ?? values[count - 1] ?? 0.5,
              );
              onChange({ values: next });
            }}
          />
        </label>
        <label>
          Step length
          <span className="seq-length">
            <input
              type="number"
              min={0.25}
              max={inSteps ? 64 : 86400}
              step={0.25}
              value={
                inSteps
                  ? (spec.step_length_steps ?? 1)
                  : (spec.step_length_seconds ?? "")
              }
              onChange={(event) =>
                onChange(
                  inSteps
                    ? { step_length_steps: Number(event.target.value) }
                    : { step_length_seconds: Number(event.target.value) },
                )
              }
            />
            <select
              aria-label="Step length unit"
              value={inSteps ? "steps" : "seconds"}
              onChange={(event) =>
                onChange(
                  event.target.value === "steps"
                    ? { step_length_steps: 1, step_length_seconds: null }
                    : { step_length_steps: null, step_length_seconds: 5 },
                )
              }
            >
              <option value="steps">steps</option>
              <option value="seconds">seconds</option>
            </select>
          </span>
        </label>
        <label>
          Loop
          <select
            value={spec.loop}
            onChange={(event) =>
              onChange({
                loop: event.target.value as SequencerSourceSpec["loop"],
              })
            }
          >
            <option value="forward">Forward</option>
            <option value="pingpong">Ping-pong</option>
            <option value="once_hold">Once &amp; hold (envelope)</option>
          </select>
        </label>
        <label>
          Interpolate
          <select
            value={spec.interpolate}
            onChange={(event) =>
              onChange({
                interpolate: event.target
                  .value as SequencerSourceSpec["interpolate"],
              })
            }
          >
            <option value="none">None</option>
            <option value="linear">Linear</option>
            <option value="smooth">Smooth</option>
          </select>
        </label>
        {inSteps && (
          <label>
            Swing · {Math.round(spec.swing * 100)}%
            <input
              type="range"
              min={0}
              max={0.5}
              step={0.05}
              value={spec.swing}
              onChange={(event) =>
                onChange({ swing: Number(event.target.value) })
              }
            />
          </label>
        )}
      </div>
    </div>
  );
}
