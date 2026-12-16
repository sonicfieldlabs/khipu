import { scoped } from "./api";
import type { AudioLibraryState } from "./AudioLibrary";
import type { SpecialistDeployment } from "./catalog";
export const api = scoped("/api/owner/analysis", "Analysis unavailable");
export const listen = scoped("/api/owner/listening", "Listening unavailable");
export type Source = {
  key: string;
  sha256: string;
  duration: number;
  sound_id: string;
};
export type Offer = Source & {
  depth: number;
  remaining: Record<string, number>;
  worker_seconds: number;
  cost_per_output_mib: number;
};
export type Model = {
  operation: string;
  model: string;
  revision: string;
  available: boolean;
  simulated?: boolean;
  labels?: string[];
  license?: string;
  commercial_ok?: boolean;
  measured_peak_memory_mib?: number;
  max_input_seconds?: number;
};
export type Catalog = {
  evaluations: { id: string; deployments: SpecialistDeployment[] }[];
  processing: Model[];
  handoff: boolean;
  processing_error?: string;
};
export type Group = {
  id: string;
  status: string;
  request: {
    start: number;
    seconds: number;
    model: string;
    operation: string;
    source_record_id?: string;
  };
  original: Source;
  outputs: (Source & { role: string })[];
};
export type Props = {
  library: AudioLibraryState;
  onMemoryChange: (id: string | null) => void;
};

export type OnMemory = Props["onMemoryChange"];
export function audioUrl(source: Source) {
  return (
    "/api/owner/generation/audio/" + source.key + "?sha256=" + source.sha256
  );
}
