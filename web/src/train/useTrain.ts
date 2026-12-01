import { scoped } from "../api";
import { usePrivateRead } from "../usePrivateRead";
import type { Snapshot, Status } from "./types";
export const trainApi = scoped(
  "/api/owner/train",
  "Train evidence is unavailable",
);
export function useTrain(revision: number) {
  return usePrivateRead<Snapshot>({
    key: `train:${revision}`,
    interval: 15000,
    load: async (signal) => {
      const [status, corpus] = await Promise.all([
        trainApi<Status>("/status", { signal }),
        trainApi<Snapshot["corpus"]>("/corpus", { signal }),
      ]);
      const records =
        status.storage.state === "ready"
          ? (
              await trainApi<{ rows: Snapshot["records"] }>("/records", {
                signal,
              })
            ).rows
          : [];
      return { status, corpus, records };
    },
  });
}
