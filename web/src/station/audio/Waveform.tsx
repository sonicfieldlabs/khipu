import type { Peaks } from "./playback.ts";

/**
 * A waveform only from Khipu's derived peaks of a retained file. Without them the
 * space stays a dashed rule with the reason, never a decorative drawing.
 */
export function Waveform({
  peaks,
  reason,
  height = 34,
}: {
  peaks: Peaks | null;
  reason: string;
  height?: number;
}) {
  if (!peaks || peaks.state !== "derived" || !peaks.bins?.length)
    return (
      <div
        className="no-wave"
        role="img"
        aria-label={`No waveform: ${peaks?.reason ?? reason}`}
        title={peaks?.reason ?? reason}
      />
    );
  const bins = peaks.bins;
  const width = bins.length;
  const middle = height / 2;
  return (
    <>
      <svg
        className="wave"
        viewBox={`0 0 ${width} ${height}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={
          peaks.partial
            ? `Partial waveform: ${peaks.analyzed_start_seconds ?? 0} to ${peaks.analyzed_end_seconds} seconds of ${peaks.duration_seconds} seconds`
            : "Waveform derived from the retained audio (min and max per bin)"
        }
        data-partial={peaks.partial || undefined}
      >
        {peaks.partial && (
          <title>{`Partial waveform · first ${peaks.analyzed_end_seconds} seconds of ${peaks.duration_seconds} seconds`}</title>
        )}
        {bins.map(([low, high], index) => (
          <line
            key={index}
            x1={index + 0.5}
            x2={index + 0.5}
            y1={middle - high * middle}
            y2={middle - low * middle}
          />
        ))}
      </svg>
      {peaks.partial && (
        <small className="wave-extent">
          Partial waveform · first {peaks.analyzed_end_seconds} s of{" "}
          {peaks.duration_seconds} s
        </small>
      )}
    </>
  );
}
