import { usePrivateRead } from "../usePrivateRead";
import { scoped } from "../api";
import type { BenchmarkData } from "./types";

export const benchmarkApi = scoped(
  "/api/owner/benchmark",
  "Eval data is unavailable",
);

/** Reads complete before the next poll; the disclosure lease has its own clock. */
export function useBenchmark(query: string, revision: number, enabled = true) {
  const read = usePrivateRead<BenchmarkData>({
    key: `eval:activity:${query}:${revision}`,
    enabled,
    interval: 15000,
    load: (signal) =>
      benchmarkApi<BenchmarkData>(`/activity?${query}`, {
        signal,
        timeout: 25000,
      }),
  });
  return {
    data: read.value,
    error: read.error?.message ?? "",
    loading: read.loading,
  };
}
