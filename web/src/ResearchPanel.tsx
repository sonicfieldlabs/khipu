import { ResearchArtifacts } from "./ResearchArtifacts";
export { ResearchArtifacts } from "./ResearchArtifacts";
import {
  settledJob as settled,
  type OwnerJob as Job,
  type ResearchReceipt as Receipt,
} from "./ownerContracts";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import {
  generationApi,
  soundLabel,
  type AudioLibraryState,
} from "./AudioLibrary";
import { usePrivateRead } from "./usePrivateRead";
import { workspaceContext, workspaceStorageKey } from "./workspaceContext";
import { isStackPath, sectionFromPath } from "./stackSections";

const validJobId = (id: unknown): id is string =>
  typeof id === "string" &&
  /^(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/.test(id);
const subscribeView = (change: () => void) => {
  document.addEventListener("visibilitychange", change);
  window.addEventListener("popstate", change);
  window.addEventListener("khipu-workspace-change", change);
  return () => {
    document.removeEventListener("visibilitychange", change);
    window.removeEventListener("popstate", change);
    window.removeEventListener("khipu-workspace-change", change);
  };
};
const workspaceIdentity = () => {
  const workspace = workspaceContext();
  return workspace ? `${workspace.id}:${workspace.generation}` : "legacy";
};
const researchVisible = () =>
  document.visibilityState !== "hidden" &&
  isStackPath(location.pathname) &&
  sectionFromPath(location.pathname) === "generation";
function retainedJobId() {
  try {
    const key = workspaceStorageKey("research-job", "v1");
    const id = key ? localStorage.getItem(key) : null;
    return validJobId(id) ? id : null;
  } catch {
    return null;
  }
}

type Tool = {
  id: string;
  name: string;
  profile: string;
  available: boolean;
  reason?: string;
  license?: string;
};
export function ResearchHistory() {
  const retained = usePrivateRead<{
    jobs: Receipt[];
    instruments?: {
      instruments: { id: string; status: string; claim: string }[];
    };
  }>({
    key: "research-history",
    load: (signal) => generationApi("/research/options", { signal }),
  });
  const receipts = retained.value?.jobs ?? [];
  const error = retained.error?.message;
  return (
    <section>
      <h2>Research instruments &amp; artifacts</h2>
      <p>
        Retained GERM jobs linked to their original Library sounds. Symbolic
        interpretations and neural transformations remain separate.
      </p>
      {retained.value?.instruments?.instruments?.map((instrument) => (
        <p key={instrument.id}>
          <strong>{instrument.id}</strong>:{" "}
          {instrument.status.replaceAll("_", " ")}
          <br />
          {instrument.claim}
        </p>
      ))}
      {error ? (
        <p role="alert">{error}</p>
      ) : (
        <ResearchArtifacts receipts={receipts} />
      )}
    </section>
  );
}

export function ResearchPanel({
  library,
  connected,
}: {
  library: AudioLibraryState;
  connected: boolean;
}) {
  const workspace = useSyncExternalStore(subscribeView, workspaceIdentity);
  const visible = useSyncExternalStore(subscribeView, researchVisible);
  const enabled = connected && visible;
  const options = usePrivateRead<{ tools: Tool[]; jobs: Receipt[] }>({
    key: "research-options",
    enabled,
    load: (signal) => generationApi("/research/options", { signal }),
  });
  const tools = options.value?.tools ?? [];
  const receipts = options.value?.jobs ?? [];
  const [tool, setTool] = useState("basic-pitch"),
    [key, setKey] = useState(""),
    [seconds, setSeconds] = useState(10),
    [start, setStart] = useState(0),
    [profile, setProfile] = useState("general"),
    [scale, setScale] = useState(1),
    [bias, setBias] = useState(0),
    [seed, setSeed] = useState(0);
  // Only the owner identity survives disclosure closure, never status/error metadata.
  const [identity, setIdentity] = useState(() => ({
    workspace,
    id: retainedJobId(),
  }));
  const jobId = identity.workspace === workspace ? identity.id : null;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const mounted = useRef(true);
  const completed = useRef<string | null>(null);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    setIdentity({ workspace, id: retainedJobId() });
    setBusy(false);
    setError("");
    setUncertain(false);
    completed.current = null;
  }, [workspace]);
  useEffect(() => {
    if (!enabled) setError("");
  }, [enabled]);
  const status = usePrivateRead<Job>({
    key: `research-job:${jobId}`,
    enabled: enabled && !!jobId,
    interval: (job) => (job && settled(job) ? 10000 : 1500),
    load: async (signal) => {
      const next: Job = await generationApi(`/jobs/${jobId}`, { signal });
      if (next.job_id !== jobId)
        throw new Error("Research job identity changed");
      return next;
    },
  });
  const job = status.value;
  const refreshLibrary = useRef(library.refresh);
  refreshLibrary.current = library.refresh;
  useEffect(() => {
    if (!job || !settled(job) || completed.current === job.job_id) return;
    completed.current = job.job_id;
    try {
      const storageKey = workspaceStorageKey("research-job", "v1");
      if (storageKey && localStorage.getItem(storageKey) === job.job_id)
        localStorage.removeItem(storageKey);
    } catch {}
    void options.refresh().catch(() => {});
    refreshLibrary.current();
  }, [job, options.refresh]);
  const selected = tools.find((t) => t.id === tool),
    running = !!jobId && (!job || !settled(job)),
    sound = library.items.find((s) => s.key === key);
  return (
    <section className="generation-library">
      <h3>Research instruments</h3>
      <p>
        Offline transformations and symbolic listening. Choose one Library sound
        and a bounded interval; existing generation settings stay separate.
      </p>
      <form
        className="research-form"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!enabled || busy || running || uncertain) return;
          const submittedWorkspace = workspace;
          const storageKey = workspaceStorageKey("research-job", "v1");
          setBusy(true);
          setError("");
          try {
            // Hiding a view does not cancel an owner job. Retain only its ID if
            // the reply arrives after navigation, and re-read display metadata.
            const value = await generationApi("/research/run", {
              body: {
                tool,
                key,
                seconds,
                start_seconds: start,
                profile,
                seed,
                latent_scale: tool === "rave-guitar" ? scale : 1,
                latent_bias: tool === "rave-guitar" ? bias : 0,
              },
            });
            if (workspaceIdentity() !== submittedWorkspace) return;
            if (!validJobId(value.job_id))
              throw new Error("Missing owner job identity");
            if (storageKey) {
              try {
                localStorage.setItem(storageKey, value.job_id);
              } catch {}
            }
            if (mounted.current) setIdentity({ workspace, id: value.job_id });
          } catch {
            if (mounted.current && workspaceIdentity() === submittedWorkspace)
              setUncertain(true);
          } finally {
            if (mounted.current && workspaceIdentity() === submittedWorkspace)
              setBusy(false);
          }
        }}
      >
        <label>
          Instrument
          <select value={tool} onChange={(e) => setTool(e.target.value)}>
            {tools.length ? (
              tools.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                  {t.available ? "" : " · unavailable"}
                </option>
              ))
            ) : (
              <option value="basic-pitch">Basic Pitch</option>
            )}
          </select>
        </label>
        <label>
          Library source
          <select value={key} onChange={(e) => setKey(e.target.value)}>
            <option value="">Select a sound</option>
            {library.items.map((s) => (
              <option key={s.key} value={s.key}>
                {soundLabel(s)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Use profile
          <select value={profile} onChange={(e) => setProfile(e.target.value)}>
            <option value="general">General</option>
            <option value="noncommercial_research">
              Noncommercial research
            </option>
          </select>
        </label>
        <label>
          Start · seconds
          <input
            type="number"
            min="0"
            max="86400"
            step="0.1"
            value={start}
            onChange={(e) => setStart(Number(e.target.value))}
            required
          />
        </label>
        <label>
          Duration · seconds
          <input
            type="number"
            min="0.1"
            max="30"
            step="0.1"
            value={seconds}
            onChange={(e) => setSeconds(Number(e.target.value))}
            required
          />
        </label>
        {tool === "rave-guitar" && (
          <>
            <label>
              Latent scale
              <input
                type="number"
                min="0"
                max="2"
                step="0.05"
                value={scale}
                onChange={(e) => setScale(Number(e.target.value))}
              />
            </label>
            <label>
              Latent offset
              <input
                type="number"
                min="-1"
                max="1"
                step="0.05"
                value={bias}
                onChange={(e) => setBias(Number(e.target.value))}
              />
            </label>
            <label>
              Seed
              <input
                type="number"
                min="0"
                max="4294967294"
                value={seed}
                onChange={(e) => setSeed(Number(e.target.value))}
              />
            </label>
            <p>
              IIL guitar checkpoint · CC BY-NC 4.0. Requires the noncommercial
              research profile. Produces a guitar-domain timbre transformation,
              not separated stems.
            </p>
          </>
        )}
        {selected && !selected.available && <p>{selected.reason}</p>}
        <button
          disabled={
            !enabled ||
            busy ||
            uncertain ||
            Boolean(running) ||
            !selected?.available ||
            !sound ||
            (sound.duration !== null && start + seconds > sound.duration) ||
            (selected?.profile === "noncommercial_research" &&
              profile !== "noncommercial_research")
          }
        >
          Run research instrument
        </button>
      </form>
      {enabled && jobId && (
        <p role="status">
          {job?.status ?? "Status unavailable"} · {jobId.slice(0, 8)}
          {job?.error && ` · ${job.error}`}{" "}
          {running && (
            <button
              disabled={busy}
              onClick={async () => {
                const requestedWorkspace = workspace;
                setBusy(true);
                try {
                  await generationApi(`/jobs/${jobId}/cancel`, { body: {} });
                  if (
                    mounted.current &&
                    workspaceIdentity() === requestedWorkspace
                  ) {
                    void status.refresh().catch(() => {});
                  }
                } catch {
                  if (
                    mounted.current &&
                    researchVisible() &&
                    workspaceIdentity() === requestedWorkspace
                  )
                    setError(
                      "Cancellation could not be confirmed. Check the owner job status.",
                    );
                } finally {
                  if (
                    mounted.current &&
                    workspaceIdentity() === requestedWorkspace
                  )
                    setBusy(false);
                }
              }}
            >
              Cancel research job
            </button>
          )}
        </p>
      )}
      {enabled && uncertain && (
        <p role="alert">
          Research submission outcome is unknown. Check the owner jobs and
          transport before retrying. Leaving this view does not cancel owner
          work.
        </p>
      )}
      {enabled && (error || options.error || status.error) && (
        <p role="alert">
          {error || options.error?.message || status.error?.message}
        </p>
      )}
      <ResearchArtifacts receipts={receipts} />
      <details>
        <summary>Further research candidates</summary>
        <p>
          Demucs separation, Music Flamingo, SheetSage2 and YuE2 have not passed
          local admission and cannot be selected.
        </p>
      </details>
    </section>
  );
}
