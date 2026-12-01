import type { ReactNode } from "react";
import { clockText } from "../ui/format.ts";

export const SPEEDS = [1, 4, 16] as const;

export function TransportBar({
  picker,
  cursor,
  total,
  at,
  onCursor,
  playing,
  onPlaying,
  speed,
  onSpeed,
}: {
  picker?: ReactNode;
  cursor: number;
  total: number;
  at?: string;
  onCursor: (value: number) => void;
  playing: boolean;
  onPlaying: (value: boolean) => void;
  speed: number;
  onSpeed: (value: number) => void;
}) {
  const last = Math.max(total - 1, 0);
  return (
    <div className="transport" role="group" aria-label="Replay">
      {picker}
      <button
        type="button"
        onClick={() => onCursor(Math.max(cursor - 1, 0))}
        disabled={cursor <= 0}
        aria-label="Previous event"
      >
        ◀
      </button>
      <button
        type="button"
        className="transport-play"
        onClick={() => onPlaying(!playing)}
        disabled={total === 0}
        aria-pressed={playing}
      >
        {playing ? "Pause" : cursor >= last ? "Replay" : "Play"}
      </button>
      <button
        type="button"
        onClick={() => onCursor(Math.min(cursor + 1, last))}
        disabled={cursor >= last}
        aria-label="Next event"
      >
        ▶
      </button>
      <label className="scrub">
        <span className="visually-hidden">Position</span>
        <input
          type="range"
          min={0}
          max={last}
          value={Math.min(cursor, last)}
          onChange={(event) => onCursor(Number(event.target.value))}
          aria-valuetext={`Event ${cursor + 1} of ${total}, ${clockText(at)}`}
        />
      </label>
      <span className="position">
        {total ? cursor + 1 : 0} / {total} · {clockText(at)}
      </span>
      <label>
        <span className="visually-hidden">Speed</span>
        <select
          value={speed}
          onChange={(event) => onSpeed(Number(event.target.value))}
        >
          {SPEEDS.map((value) => (
            <option key={value} value={value}>
              {value}×
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        onClick={() => onCursor(last)}
        disabled={cursor >= last}
      >
        Show all
      </button>
    </div>
  );
}
