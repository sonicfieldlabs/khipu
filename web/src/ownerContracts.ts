/** Stable owner wire projections. Unknown statuses remain unsettled. */
export type OwnerJob = {
  job_id: string;
  status: string;
  model?: string;
  error?: string;
  metrics?: {
    execution_state?: string;
    receipt_ready?: boolean;
    elapsed_seconds?: number;
  };
};

export type ResearchArtifact = {
  file: string;
  kind: string;
  sha256: string;
  bytes: number;
};
export type ResearchReceipt = {
  job_id: string;
  tool: string;
  source_sound_id: string;
  source_key: string;
  profile: string;
  license: string;
  model_revision: string;
  seconds: number;
  analysis_view: Record<string, unknown>;
  details: { limitation: string; note_count?: number };
  artifacts: ResearchArtifact[];
};
export type ExecutionRow = {
  kind: string;
  id: string;
  key?: string;
  title?: string;
  status?: string;
  created_at?: string;
  count?: number;
};

/** Completion requires worker settlement and a durable receipt where declared. */
export function settledJob(job: OwnerJob): boolean {
  return !!(
    ["done", "error", "cancelled"].includes(job.status) &&
    !["admitted", "running", "cancellation_requested"].includes(
      job.metrics?.execution_state ?? "",
    ) &&
    (job.metrics?.execution_state !== "settled" || job.metrics?.receipt_ready)
  );
}
