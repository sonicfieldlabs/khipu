export type Card = {
  akousma_id: string;
  harness_id?: string;
  provider_id?: string;
  model_id?: string;
  created_at: string;
  summary: string;
  duration_seconds: number | null;
  listening_count: number;
  distinct_listener_count: number;
  auditum_contract: string;
  listener_types: string[];
  source_type: string;
  origin: string;
};
export function memoryCards(value: unknown): Card[] {
  if (
    !Array.isArray(value) ||
    !value.every(
      (r) =>
        r &&
        [
          "akousma_id",
          "created_at",
          "summary",
          "auditum_contract",
          "source_type",
          "origin",
        ].every((k) => typeof r[k] === "string") &&
        Array.isArray(r.listener_types) &&
        r.listener_types.every((v: unknown) => typeof v === "string") &&
        [r.listening_count, r.distinct_listener_count].every(
          (v) => Number.isInteger(v) && v >= 0,
        ) &&
        (r.duration_seconds === null ||
          (typeof r.duration_seconds === "number" &&
            Number.isFinite(r.duration_seconds) &&
            r.duration_seconds >= 0)),
    )
  ) {
    throw Error(
      "Memory returned invalid record metadata. Retry the memory service.",
    );
  }
  return value;
}
