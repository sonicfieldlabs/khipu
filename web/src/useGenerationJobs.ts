import { errorMessage } from "./readLifecycle";
import { useEffect, useRef, useState } from "react";
import { generationApi } from "./AudioLibrary";
import { workspaceStorageKey } from "./workspaceContext";
import { useStackVisible } from "./useKhipuFeed";
import { settledJob as terminal, type OwnerJob as Job } from "./ownerContracts";

const MAX_POLL_FAILURES = 5;
const pendingJob = (job: Job) =>
  !terminal(job) && job.status !== "needs_review";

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
export function useGenerationJobs(refresh: () => void) {
  const visible = useStackVisible();
  const onSettled = useRef(refresh);
  onSettled.current = refresh;
  const [jobs, setJobs] = useState<Job[]>(retainedJobs);
  const retries = useRef(new Map<string, { count: number; due: number }>());

  const active = jobs.some(pendingJob);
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
    const pending = jobs.filter(pendingJob);
    const schedule = retries.current;
    for (const id of schedule.keys()) {
      if (!pending.some((j) => j.job_id === id)) schedule.delete(id);
    }
    if (!active || !visible) return;
    const now = Date.now();
    for (const job of pending) {
      if (!schedule.has(job.job_id))
        schedule.set(job.job_id, { count: 0, due: now + 2000 });
    }
    const due = Math.min(...pending.map((j) => schedule.get(j.job_id)!.due));
    if (!Number.isFinite(due)) return;
    const c = new AbortController();
    const timer = window.setTimeout(
      async () => {
        const ready = pending.filter(
          (j) => schedule.get(j.job_id)!.due <= Math.max(due, Date.now()),
        );
        const results = await Promise.allSettled(
          ready.map(async (job) => {
            const value = (await generationApi(`/jobs/${job.job_id}`, {
              signal: c.signal,
            })) as Job;
            if (value.job_id !== job.job_id)
              throw new Error("Job status belongs to another request");
            return value;
          }),
        );
        if (c.signal.aborted) return;
        const updates = new Map<string, Job>();
        results.forEach((result, index) => {
          const job = ready[index];
          const id = job.job_id;
          if (result.status === "fulfilled") {
            const value = result.value;
            const review =
              ["interrupted", "unknown"].includes(
                value.metrics?.execution_state ?? "",
              ) || value.status === "needs_review";
            schedule.set(id, {
              count: 0,
              due: review ? Infinity : Date.now() + 2000,
            });
            updates.set(
              id,
              review
                ? {
                    ...value,
                    status: "needs_review",
                    error: "Check this job in Monitor before retrying.",
                  }
                : value,
            );
          } else {
            const count = (schedule.get(id)?.count ?? 0) + 1;
            const paused = count >= MAX_POLL_FAILURES;
            schedule.set(id, {
              count,
              due: paused
                ? Infinity
                : Date.now() + Math.min(2000 * 2 ** count, 30000),
            });
            const detail = errorMessage(
              result.reason,
              "Cannot read job status",
            );
            const error = paused
              ? `${detail} Automatic checks paused for this job.`
              : detail;
            updates.set(id, { ...job, error });
          }
        });
        setJobs((current) =>
          current.map((job) => updates.get(job.job_id) ?? job),
        );
        if (Array.from(updates.values()).some(terminal)) onSettled.current();
      },
      Math.max(0, due - now),
    );
    return () => {
      c.abort();
      clearTimeout(timer);
    };
  }, [jobs, active, visible]);
  const retry = (id: string) => {
    if (!jobs.some((job) => job.job_id === id && pendingJob(job))) return;
    retries.current.set(id, { count: 0, due: Date.now() });
    setJobs((old) =>
      old.map((job) =>
        job.job_id === id ? { ...job, error: undefined } : job,
      ),
    );
  };
  return { jobs, setJobs, active, retry };
}
