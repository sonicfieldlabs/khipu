import { scoped } from "../api";

export type Device = { id: string; label: string };
export type Chunk = {
  sequence: number;
  duration: number;
  sample_rate: number;
  channels: number;
  rms_dbfs: number | null;
};
export type Input = {
  id: string;
  device: Device;
  session_id: string;
  state: string;
  active: boolean;
  error: string | null;
  chunks: Chunk[];
  source_type?: string;
};

export const SOURCES_BASE = "/api/owner/sources";
const sourcesApi = scoped(SOURCES_BASE, "The source request failed");

export const callSource = <T = unknown>(
  path: string,
  body?: object,
  signal?: AbortSignal,
) =>
  sourcesApi<T>(path, {
    body,
    signal,
    timeout: 75000,
    limit: 2 * 1024 * 1024,
  });

export const sourceErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "The source is unavailable";
