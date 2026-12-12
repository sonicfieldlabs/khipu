import { generationApi } from "./AudioLibrary";
import { settledJob as terminal, type OwnerJob } from "./ownerContracts";
import { errorMessage } from "./readLifecycle";
export function GenerationJobs({
  jobs,
  retry,
  fallbackModel,
  setError,
}: {
  jobs: OwnerJob[];
  retry: (id: string) => void;
  fallbackModel: string;
  setError: (value: string) => void;
}) {
  return (
    <>
      {jobs.length > 0 && (
        <div className="generation-jobs" aria-live="polite">
          <h3>Generation jobs</h3>
          {jobs
            .slice()
            .reverse()
            .map((job) => (
              <div key={job.job_id}>
                <span>
                  {job.model ?? fallbackModel} · {job.status}
                  {job.metrics?.elapsed_seconds
                    ? ` · ${Math.round(job.metrics.elapsed_seconds)} s`
                    : ""}
                </span>
                {!terminal(job) && job.status !== "needs_review" && (
                  <button
                    onClick={async () => {
                      try {
                        await generationApi(`/jobs/${job.job_id}/cancel`, {
                          body: {},
                        });
                      } catch (e) {
                        setError(errorMessage(e, "Cancellation failed"));
                      }
                    }}
                  >
                    Cancel generation
                  </button>
                )}
                {job.error && <p role="alert">{job.error}</p>}
                {job.error &&
                  !terminal(job) &&
                  job.status !== "needs_review" && (
                    <button type="button" onClick={() => retry(job.job_id)}>
                      Check job again
                    </button>
                  )}
              </div>
            ))}
        </div>
      )}
    </>
  );
}
