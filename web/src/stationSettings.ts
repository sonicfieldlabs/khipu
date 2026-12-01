import { request } from "./api";

export const STREAMS = [
  "signal",
  "listening",
  "processing",
  "reasoning",
  "routing",
  "memory",
  "graph",
  "sounding",
  "program",
  "swarm",
  "modulation",
  "transport",
] as const;
export const CONTENT = [
  ["record_summaries", "Record summaries"],
  ["tags", "Record tags"],
  ["source_labels", "Source labels"],
  ["decision_reasons", "Decision reasons"],
  ["program_names", "Program names"],
  ["sound_titles", "Sound titles"],
  [
    "persons_notes",
    "A person’s notes (their own words about a sound, shared with record summaries)",
  ],
  ["reports", "Reports on listening sessions (final ones)"],
] as const;
export const AUDIO = [
  ["generated", "Generated sounds"],
  [
    "input_excerpts",
    "Input excerpts (retained listening input, local research use)",
  ],
  [
    "research_samples",
    "Research samples (radio input Oída kept for opted-in stations; local only, expires, never packaged)",
  ],
] as const;

export type StationStatus = {
  enabled: boolean;
  epoch: string;
  high_water_offset: number;
  events: number;
  projector: {
    state: string;
    last_tick: string | null;
    last_error: string | null;
    events_written: number;
    owner_reads: string;
    owner_elapsed_ms?: number;
    last_owner_tick?: string | null;
  };
};

export type StationSettings = {
  revision: number;
  enabled: boolean;
  audience: string;
  streams: Record<string, boolean>;
  content: Record<string, boolean>;
  audio: Record<string, boolean>;
  pacing: { projector_active_seconds: number; projector_idle_seconds: number };
  unavailable: Record<string, string>;
  status: StationStatus;
};

const base = "/api/owner/station";

export const loadStation = (signal?: AbortSignal) =>
  request<StationSettings>(base + "/settings", {
    fallback: "Station settings are unavailable",
    signal,
  });

export const saveStation = (
  changes: Partial<
    Pick<
      StationSettings,
      "enabled" | "streams" | "content" | "audio" | "pacing"
    >
  >,
  expected_revision: number,
) =>
  request<StationSettings>(base + "/settings", {
    method: "PUT",
    body: { changes, expected_revision },
    fallback: "Station settings were not saved",
  });

export const previewStation = () =>
  request(base + "/preview", {
    limit: 2 * 1024 * 1024,
    fallback: "Preview unavailable",
  });

export const resetStationJournal = (expected_epoch: string) =>
  request<{ epoch: string }>(base + "/journal/reset", {
    body: { expected_epoch },
    fallback: "The journal was not reset",
  });

export type StationSessionRow = {
  key: string;
  kind: string;
  status?: string;
  started_at?: string;
};
export type StationPackageRow = {
  name: string;
  state: "verified" | "invalid" | "awaiting_verification";
  reason?: string;
  created_at?: string;
  session?: { key: string };
  counts?: Record<string, number>;
};

export const loadStationSessions = (signal?: AbortSignal) =>
  request<{ sessions: StationSessionRow[] }>(base + "/sessions", {
    limit: 4 * 1024 * 1024,
    fallback: "Sessions are unavailable",
    signal,
  });

export const loadStationPackages = (
  signal?: AbortSignal,
  verifyFiles = false,
) =>
  request<{ packages: StationPackageRow[] }>(
    base + `/packages${verifyFiles ? "?verify_files=true" : ""}`,
    {
      fallback: "Packages are unavailable",
      signal,
    },
  );

export const exportStationPackage = (session: string, include_audio: boolean) =>
  request<{ name: string; counts: Record<string, number>; files: number }>(
    base + "/packages",
    {
      body: { session, include_audio },
      timeout: 600000,
      fallback: "The package was not written",
    },
  );
