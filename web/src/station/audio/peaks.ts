/** Pure admission of retained waveform summaries, shared by delivery and playback. */
export interface Peaks {
  state: "derived" | "unavailable";
  bins?: [number, number][];
  duration_seconds?: number;
  analyzed_start_seconds?: number;
  analyzed_end_seconds?: number;
  partial?: boolean;
  reason?: string;
}

export function validatePeaks(value: unknown): Peaks {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    throw new Error("Malformed waveform");
  const row = value as Record<string, unknown>;
  if (
    row.state === "unavailable" &&
    (row.reason === undefined || typeof row.reason === "string")
  )
    return { state: "unavailable", reason: row.reason as string | undefined };
  if (
    row.state !== "derived" ||
    !Array.isArray(row.bins) ||
    !row.bins.length ||
    row.bins.length > 4096 ||
    !row.bins.every(
      (bin) =>
        Array.isArray(bin) &&
        bin.length === 2 &&
        bin.every(
          (n) =>
            typeof n === "number" && Number.isFinite(n) && n >= -1 && n <= 1,
        ) &&
        bin[0] <= bin[1],
    )
  )
    throw new Error("Malformed waveform bins");
  for (const key of [
    "duration_seconds",
    "analyzed_start_seconds",
    "analyzed_end_seconds",
  ])
    if (
      row[key] !== undefined &&
      !(
        typeof row[key] === "number" &&
        Number.isFinite(row[key]) &&
        row[key] >= 0
      )
    )
      throw new Error("Malformed waveform extent");
  if (row.partial !== undefined && typeof row.partial !== "boolean")
    throw new Error("Malformed waveform partial flag");
  if (
    row.partial === true &&
    !(
      typeof row.analyzed_start_seconds === "number" &&
      typeof row.analyzed_end_seconds === "number" &&
      typeof row.duration_seconds === "number" &&
      row.analyzed_start_seconds <= row.analyzed_end_seconds &&
      row.analyzed_end_seconds <= row.duration_seconds
    )
  )
    throw new Error("Missing partial waveform extent");
  return row as unknown as Peaks;
}

/**
 * Where a sound's bytes and peaks come from: Khipu, or a package on disk. The panels
 * ask the backend in their context and do not know which one it is.
 */
