import { useRef } from "react";

export const sourceModes = [
  "Audio files",
  "World radio",
  "Cosmic signals",
  "Microphone & interface",
  "Library",
  "Swarm",
  "Simulated signals",
];

export function SourceDial({
  value,
  onChange,
}: {
  value: number;
  onChange: (value: number) => void;
}) {
  const dragging = useRef(false);
  function point(event: React.PointerEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const x = event.clientX - box.left - box.width / 2;
    const y = event.clientY - box.top - box.height / 2;
    if (Math.hypot(x, y) < 16) return;
    const angle = ((Math.atan2(x, -y) * 180) / Math.PI + 360) % 360;
    onChange(
      Math.round(angle / (360 / sourceModes.length)) % sourceModes.length,
    );
  }
  return (
    <aside className="source-selector" aria-label="Signal selector">
      <div className="source-dial">
        <div
          className="dial-knob"
          role="slider"
          tabIndex={0}
          aria-label="Signal selection knob"
          aria-valuemin={0}
          aria-valuemax={sourceModes.length - 1}
          aria-valuenow={value}
          aria-valuetext={sourceModes[value]}
          aria-controls={`source-module-${value}`}
          onPointerDown={(event) => {
            if (event.button !== 0) return;
            dragging.current = true;
            event.currentTarget.focus();
            event.currentTarget.setPointerCapture(event.pointerId);
            point(event);
          }}
          onPointerMove={(event) => {
            if (dragging.current) point(event);
          }}
          onPointerUp={(event) => {
            dragging.current = false;
            if (event.currentTarget.hasPointerCapture(event.pointerId))
              event.currentTarget.releasePointerCapture(event.pointerId);
          }}
          onPointerCancel={() => {
            dragging.current = false;
          }}
          onLostPointerCapture={() => {
            dragging.current = false;
          }}
          onKeyDown={(event) => {
            let next: number | undefined;
            if (["ArrowRight", "ArrowUp", "Enter", " "].includes(event.key))
              next = (value + 1) % sourceModes.length;
            if (["ArrowLeft", "ArrowDown"].includes(event.key))
              next = (value + sourceModes.length - 1) % sourceModes.length;
            if (event.key === "Home") next = 0;
            if (event.key === "End") next = sourceModes.length - 1;
            if (next !== undefined) {
              event.preventDefault();
              onChange(next);
            }
          }}
        >
          <svg viewBox="0 0 160 160" aria-hidden="true">
            <g
              transform={`rotate(${value * (360 / sourceModes.length)} 80 80)`}
            >
              <line x1="80" y1="25" x2="80" y2="48" />
            </g>
            <circle cx="80" cy="80" r="5" />
          </svg>
        </div>
      </div>
      <div className="source-toolbar-details">
        <div className="dial-readout" aria-live="polite">
          <strong>{sourceModes[value]}</strong>
        </div>
        <div className="source-mode-buttons" aria-label="Source modes">
          {sourceModes.map((mode, index) => (
            <button
              key={mode}
              type="button"
              className="dial-option"
              data-position={index}
              aria-pressed={value === index}
              aria-controls={`source-module-${index}`}
              onClick={() => onChange(index)}
            >
              <span className="dial-point" aria-hidden="true" />
              {mode}
            </button>
          ))}
        </div>
      </div>
    </aside>
  );
}
