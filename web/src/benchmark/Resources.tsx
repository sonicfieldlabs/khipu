import { useEffect, useRef, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import Historical from "./Historical";
import { label } from "./state";

type Item = {
  id: string;
  exercise: string;
  split: string;
  asset_ids: string[];
  audio_available?: number;
  reference_available?: boolean;
};
type Suite = {
  key: string;
  file_sha256?: string;
  suite_id: string;
  suite_version: string;
  evidence_class: string;
  item_count: number;
  asset_count: number;
  items: Item[];
  run_id?: string;
  track?: string;
  score_version?: string;
  artifact_count?: number;
  counts?: Record<string, number>;
  checksum_coverage?: { verified: number; missing: number };
  declared_trial_count?: number | null;
  missing_responses?: number;
  artifacts?: { name: string; kind: string; sha256: string }[];
};
type Recipes = {
  version: string;
  sha256: string;
  exercises: {
    id: string;
    title: string;
    version: string;
    clips_per_item: number;
    duration_target_seconds: number[];
    variants: {
      id: string;
      conditions: string[];
      prompt_ref: string;
      primary: boolean;
    }[];
    guidance_ref: string | null;
  }[];
  prompts: Record<string, { text: string; sha256: string }>;
  conditions: Record<string, unknown>;
  input_policy: unknown;
};

export default function Resources({ view }: { view: "exercises" | "data" }) {
  const [recipes, setRecipes] = useState<Recipes | null>(null);
  const [suites, setSuites] = useState<Suite[]>([]);
  const [withheld, setWithheld] = useState(0);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<Suite | null>(null);
  const [reference, setReference] = useState<unknown>(null);
  const payload = useRef<string | null>(null);
  const action = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement | null>(null);
  const suspended = useRef(false);
  const evidenceEpoch = useRef(0);

  useEffect(() => {
    if (!preview) return;
    const timer = setTimeout(() => {
      payload.current = null;
      setPreview(null);
      setMessage(
        "Import review expired. Preview the package again to recheck access.",
      );
    }, 30000);
    return () => clearTimeout(timer);
  }, [preview]);

  useEffect(() => {
    let alive = true;
    let request: AbortController | null = null;
    let lease: ReturnType<typeof setTimeout> | undefined;
    suspended.current = false;
    const clear = () => {
      request?.abort();
      evidenceEpoch.current++;
      action.current?.abort();
      clearTimeout(lease);
      payload.current = null;
      setPreview(null);
      setReference(null);
      setSuites([]);
      setRecipes(null);
      setBusy(false);
      setMessage("");
      if (input.current) input.current.value = "";
    };
    const load = async () => {
      if (!alive || suspended.current || document.visibilityState === "hidden")
        return;
      request?.abort();
      const controller = new AbortController();
      evidenceEpoch.current++;
      request = controller;
      try {
        const [r, s] = await Promise.all([
          benchmarkApi<Recipes>("/exercises", {
            signal: controller.signal,
            timeout: 25000,
          }),
          benchmarkApi<{ suites: Suite[]; withheld: number }>("/suites", {
            signal: controller.signal,
            timeout: 25000,
          }),
        ]);
        if (!alive || controller.signal.aborted) return;
        setRecipes(r);
        setSuites(s.suites);
        setWithheld(s.withheld);
        setReference(null);
        setError("");
        clearTimeout(lease);
        lease = setTimeout(() => {
          setSuites([]);
          setReference(null);
          setError("Rechecking access to imported data…");
        }, 30000);
      } catch (e) {
        if (!alive || controller.signal.aborted) return;
        setSuites([]);
        setReference(null);
        setError((e as Error).message);
      }
    };
    const visibility = () => {
      if (document.visibilityState === "hidden") clear();
      else void load();
    };
    const workspace = () => {
      suspended.current = true;
      clear();
      setError("Workspace changed; reopening Eval…");
    };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("khipu-workspace-change", workspace);
    void load();
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden") void load();
    }, 15000);
    return () => {
      alive = false;
      request?.abort();
      action.current?.abort();
      clearTimeout(lease);
      clearInterval(timer);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("khipu-workspace-change", workspace);
    };
  }, [revision]);

  async function perform(work: (signal: AbortSignal) => Promise<void>) {
    if (suspended.current || document.visibilityState === "hidden") return;
    action.current?.abort();
    const controller = new AbortController();
    action.current = controller;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await work(controller.signal);
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  async function check(value: string, signal: AbortSignal) {
    payload.current = null;
    setPreview(null);
    const result = await benchmarkApi<Suite>("/import/preview", {
      rawBody: value,
      signal,
      timeout: 25000,
    });
    if (!signal.aborted) {
      payload.current = value;
      setPreview(result);
    }
  }
  return (
    <section
      aria-label={
        view === "exercises" ? "Exercise resources" : "Corpus and imports"
      }
    >
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {view === "exercises" && (
        <>
          <h2>Frozen exercises</h2>
          <p>
            Recipe v{recipes?.version ?? "…"} · controlled conformance runs and
            human review are available. Live model and scientific qualification
            remain gated.
          </p>
          {recipes?.exercises.map((e) => (
            <details key={e.id} className="benchmark-detail">
              <summary>
                {e.title} · {e.clips_per_item} clip
                {e.clips_per_item === 1 ? "" : "s"} ·{" "}
                {e.duration_target_seconds.join("–")} seconds each
              </summary>
              {e.variants.map((v) => (
                <section key={v.id}>
                  <h3>
                    {label(v.id)} · {v.primary ? "primary" : "diagnostic"}
                  </h3>
                  <p>{v.conditions.map(label).join(" · ")}</p>
                  <pre>{recipes.prompts[v.prompt_ref].text}</pre>
                  <small className="benchmark-hash">
                    Prompt SHA-256: {recipes.prompts[v.prompt_ref].sha256}
                  </small>
                </section>
              ))}
              {e.guidance_ref && (
                <details>
                  <summary>Guided instructions</summary>
                  <pre>{recipes.prompts[e.guidance_ref].text}</pre>
                </details>
              )}
            </details>
          ))}
          {recipes && (
            <details>
              <summary>Input policy and frozen pass procedures</summary>
              <pre>
                {JSON.stringify(
                  {
                    input_policy: recipes.input_policy,
                    conditions: recipes.conditions,
                    instrumented_observation:
                      recipes.prompts.instrumented_observation,
                    instrumented_synthesis:
                      recipes.prompts.instrumented_synthesis,
                    native_policy: recipes.prompts.native_policy,
                  },
                  null,
                  2,
                )}
              </pre>
              <small className="benchmark-hash">
                Recipe SHA-256: {recipes.sha256}
              </small>
            </details>
          )}
        </>
      )}
      <h2>Corpus membership</h2>
      <p>
        The bundled corpus contains four tasks and six synthetic CC0 clips.
        Acousmatic roles are simulated slots. These inputs test the system; they
        do not establish model quality.
      </p>
      {withheld > 0 && (
        <p>{withheld} imported packages withheld by current owner access.</p>
      )}
      {suites.map((s) => (
        <details key={s.key} className="benchmark-detail">
          <summary>
            {s.suite_id} · {s.suite_version} · {s.evidence_class} ·{" "}
            {s.item_count} items
          </summary>
          <p>
            {s.asset_count} declared assets
            {s.run_id ? ` · ${s.run_id} · ${label(s.track ?? "unknown")}` : ""}
            {s.score_version ? ` · original scoring: ${s.score_version}` : ""}
          </p>
          <div
            className="benchmark-table-scroll"
            tabIndex={0}
            role="region"
            aria-label="Corpus items"
          >
            <table>
              <thead>
                <tr>
                  <th>Item</th>
                  <th>Exercise</th>
                  <th>Split</th>
                  <th>Audio binding</th>
                  <th>Reference</th>
                </tr>
              </thead>
              <tbody>
                {s.items.map((i) => (
                  <tr key={i.id}>
                    <th scope="row">{i.id}</th>
                    <td>{label(i.exercise)}</td>
                    <td>{i.split}</td>
                    <td>
                      {i.audio_available ?? i.asset_ids.length} /{" "}
                      {i.asset_ids.length} files available
                    </td>
                    <td>
                      <button
                        disabled={busy || i.reference_available === false}
                        onClick={() =>
                          void perform(async (signal) => {
                            setReference(null);
                            const epoch = evidenceEpoch.current;
                            const value = await benchmarkApi(
                              `/references/${encodeURIComponent(s.key)}/${encodeURIComponent(i.id)}`,
                              { signal, timeout: 25000 },
                            );
                            if (
                              !signal.aborted &&
                              epoch === evidenceEpoch.current
                            )
                              setReference(value);
                          })
                        }
                      >
                        Inspect evaluator reference
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {s.artifacts && <Historical identifier={s.key} />}
          {s.artifacts && (
            <details>
              <summary>Historical provenance and file checksums</summary>
              <pre>
                {JSON.stringify(
                  {
                    counts: s.counts,
                    checksum_coverage: s.checksum_coverage,
                    artifacts: s.artifacts,
                  },
                  null,
                  2,
                )}
              </pre>
              <p>
                Original contracts and scores are retained. Signatures and
                scientific eligibility have not been verified. Imported evidence
                stays separate from current activity and new recipes.
              </p>
            </details>
          )}
          {s.key !== "builtin" && (
            <button
              disabled={busy}
              onClick={() =>
                void perform(async (signal) => {
                  await benchmarkApi(`/imports/${s.key}/forget`, {
                    method: "POST",
                    signal,
                  });
                  if (!signal.aborted) {
                    setRevision((n) => n + 1);
                    setMessage("Imported copy removed from this workspace.");
                  }
                })
              }
            >
              Remove imported copy
            </button>
          )}
        </details>
      ))}
      {reference !== null && (
        <section className="benchmark-detail" aria-label="Evaluator reference">
          <h3>Evaluator reference · excluded from subject inputs</h3>
          <button onClick={() => setReference(null)}>Close reference</button>
          <pre>{JSON.stringify(reference, null, 2)}</pre>
        </section>
      )}
      {view === "data" && (
        <section>
          <h2>Import historical AuditumSWE data</h2>
          <p>
            Select a portable import JSON (up to 32 MiB), then review its
            identity and coverage before saving. The example contains the
            original four-task fixture suite.
          </p>
          <div className="benchmark-actions">
            <label>
              Import package
              <input
                ref={input}
                type="file"
                accept="application/json,.json"
                disabled={busy}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  payload.current = null;
                  setPreview(null);
                  if (!file) return;
                  void perform(async (signal) => {
                    if (file.size > 32 * 1024 * 1024)
                      throw new Error("Import exceeds 32 MiB");
                    const text = new TextDecoder("utf-8", {
                      fatal: true,
                      ignoreBOM: true,
                    }).decode(await file.arrayBuffer());
                    if (!signal.aborted) await check(text, signal);
                  });
                }}
              />
            </label>
            <button
              disabled={busy}
              onClick={() =>
                void perform(async (signal) => {
                  payload.current = null;
                  setPreview(null);
                  const value = await benchmarkApi("/import/example", {
                    signal,
                  });
                  await check(JSON.stringify(value), signal);
                })
              }
            >
              Preview historical fixture
            </button>
          </div>
          {preview && (
            <section aria-label="Import preview">
              <h3>Ready for review</h3>
              <p>
                {preview.suite_id} · {preview.suite_version} ·{" "}
                {preview.item_count} items · {preview.asset_count} assets ·{" "}
                {preview.artifact_count} files · {preview.evidence_class}
              </p>
              <p>No model execution or quality scoring is enabled by import.</p>
              <small className="benchmark-hash">
                Package SHA-256: {preview.key}
              </small>
              <details>
                <summary>
                  Review membership, coverage and file checksums
                </summary>
                <pre>
                  {JSON.stringify(
                    {
                      run_id: preview.run_id,
                      track: preview.track,
                      score_version: preview.score_version,
                      counts: preview.counts,
                      declared_trial_count: preview.declared_trial_count,
                      missing_responses: preview.missing_responses,
                      checksum_coverage: preview.checksum_coverage,
                      items: preview.items,
                      artifacts: preview.artifacts,
                    },
                    null,
                    2,
                  )}
                </pre>
              </details>
              <div className="benchmark-actions">
                <button
                  disabled={busy}
                  onClick={() =>
                    void perform(async (signal) => {
                      const result = await benchmarkApi<{ state: string }>(
                        `/import?expected=${preview.key}${preview.file_sha256 ? `&file_sha256=${preview.file_sha256}` : ""}`,
                        { rawBody: payload.current ?? undefined, signal },
                      );
                      if (!signal.aborted) {
                        payload.current = null;
                        setPreview(null);
                        setRevision((n) => n + 1);
                        setMessage(label(result.state));
                      }
                    })
                  }
                >
                  Import reviewed package
                </button>
                <button
                  disabled={busy}
                  onClick={() => {
                    payload.current = null;
                    setPreview(null);
                  }}
                >
                  Discard preview
                </button>
              </div>
            </section>
          )}
        </section>
      )}
    </section>
  );
}
