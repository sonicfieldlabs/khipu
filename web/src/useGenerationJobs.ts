import { errorMessage } from "./readLifecycle";
import { useEffect, useRef, useState } from "react";
import { generationApi } from "./AudioLibrary";
import { workspaceStorageKey } from "./workspaceContext";
import { useStackVisible } from "./useKhipuFeed";
import { settledJob as terminal, type OwnerJob as Job } from "./ownerContracts";

const MAX_POLL_FAILURES = 5;

function retainedJobs(): Job[] {
  try {
    const storageKey = workspaceStorageKey("generation-jobs", "v1");
    if (!storageKey) return [];
    const ids = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    return Array.isArray(ids)
      ? ids
          .filter(
            (id) => typeof id === "string" && /^[A-Za-z0-9_-]{1,100}$/.test(id),
          )
          .slice(-20)
          .map((job_id) => ({ job_id, status: "checking" }))
      : [];
  } catch {
    return [];
  }
}

/** Owns retained IDs and completion-based polling, separate from the form. */
export function useGenerationJobs(
  refresh: () => void,
  setError: (value: string) => void,
) {
  const visible = useStackVisible();
  const [jobs, setJobs] = useState<Job[]>(retainedJobs);
  const failures = useRef(0);
  const [retryTick, setRetryTick] = useState(0);
  const active = jobs.some((job) => !terminal(job));
  useEffect(() => {
    try {
      const storageKey = workspaceStorageKey("generation-jobs", "v1");
      if (storageKey)
        localStorage.setItem(
          storageKey,
          JSON.stringify(jobs.map((j) => j.job_id).slice(-20)),
        );
    } catch {
      /* owner jobs remain durable */
    }
    if (!active || !visible || failures.current >= MAX_POLL_FAILURES) return;
    const delay = Math.min(2000 * 2 ** failures.current, 30_000);
    const c = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const updates = await Promise.all(
          jobs
            .filter((j) => !terminal(j))
            .map(async (job) => {
              try {
                return (await generationApi(`/jobs/${job.job_id}`, {
                  signal: c.signal,
                })) as Job;
              } catch (e) {
                if (e instanceof Error && e.message.includes("job not found"))
                  return {
                    ...job,
                    status: "error",
                    error:
                      "Job is no longer in the gateway. Finished audio remains in the library.",
                  };
                throw e;
              }
            }),
        );
        if (c.signal.aborted) return;
        failures.current = 0;
        setJobs((current) =>
          current.map(
            (job) => updates.find((j) => j.job_id === job.job_id) ?? job,
          ),
        );
        if (updates.some(terminal)) refresh();
      } catch (e) {
        if (!c.signal.aborted) {
          failures.current += 1;
          const detail = errorMessage(e, "Cannot read job status");
          setError(
            failures.current >= MAX_POLL_FAILURES
              ? `${detail} Stopped polling after ${MAX_POLL_FAILURES} failures; reload to retry.`
              : detail,
          );
          if (failures.current < MAX_POLL_FAILURES)
            setRetryTick((tick) => tick + 1);
        }
      }
    }, delay);
    return () => {
      c.abort();
      clearTimeout(timer);
    };
  }, [jobs, active, refresh, visible, retryTick]);
  return { jobs, setJobs, active };
}
