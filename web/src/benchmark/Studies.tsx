import { useEffect, useState } from "react";
import { usePrivateRead } from "../usePrivateRead";
import { benchmarkApi } from "./useBenchmark";
import { PrivateEvidence, useEvalAction } from "./PrivateEvidence";
import { label, readBenchmarkRoute, type ArtifactSelection } from "./state";
import type { DatasetSummary } from "./Datasets";
import CollectionPage, {
  usePage,
  pageParams,
  pagedUrl,
  type PageInfo,
  type PageControl,
} from "./CollectionPage";
import Comparison, { type ComparisonResult } from "./Comparison";
import { type ClassificationCoverage } from "./Classification";

type Arm = { id: string; name: string; deployment: string; condition: string };
type Matrix = {
  name: string;
  dataset_id: string;
  comparison_type: string;
  exercises: string[];
  arms: Arm[];
  seed: number;
};
type Plan = {
  configuration: Matrix;
  runnable: boolean;
  reasons: string[];
  maximum_cost_usd: number | null;
  arms: (Arm & { plan_sha256: string })[];
};
type Study = {
  id: string;
  sha256: string;
  body: Plan;
  campaigns?: Record<string, { id: string; status: string }>;
  worker_active?: boolean;
  stop_reason?: string | null;
  note?: string;
  preparation?: {
    status: "not_prepared" | "partial" | "prepared";
    retained: { arm_id: string; campaign_id: string }[];
    remaining: { arm_id: string; campaign_id: string }[];
    can_complete: boolean;
    expected: string;
    note: string;
  };
};
type Result = {
  id: string;
  operational_classification?: ClassificationCoverage;
  body: ComparisonResult["body"] & {
    configuration: { study_id: string };
    execution: {
      arm: string;
      sealed_passes: number;
      physical_model_calls: number;
      reported_cost_usd: number;
      process_wall_ms: number;
    }[];
    fart_classification: unknown;
    classification_note: string;
  };
};
type Evidence = {
  partial?: boolean;
  unavailable?: number;
  coverage?: string;
  evaluations: {
    id: string;
    selection: { campaign_id: string; trial_id: string };
    spec: { exercise: string; item_id: string; clip_id: string };
    reviews: {
      id: string;
      body: {
        reviewer: string;
        parents: string[];
        result: { score: number | null };
      };
    }[];
  }[];
  note: string;
};
type Choice = { evaluation_id: string; review_ids: string[] };
type Preview<T> = {
  sha256: string;
  plan: T;
  operational_classification?: ClassificationCoverage;
};
const subject = "khipu-conformance-v1";
const initial: Matrix = {
  name: "Dataset process study",
  dataset_id: "",
  comparison_type: "process",
  exercises: [],
  seed: 0,
  arms: [
    { id: "a", name: "Native", deployment: subject, condition: "native" },
    { id: "b", name: "Guided", deployment: subject, condition: "guided" },
  ],
};

type Navigation = {
  selection?: ArtifactSelection;
  datasetPage?: PageControl;
  studyPage?: PageControl;
  comparisonPage?: PageControl;
};
export default function Studies(navigation: Navigation = {}) {
  return (
    <PrivateEvidence>
      <StudyForm navigation={navigation} />
    </PrivateEvidence>
  );
}
function StudyForm({ navigation }: { navigation: Navigation }) {
  const { run, busy, error } = useEvalAction();
  const [matrix, setMatrix] = useState(initial);
  const [revision, setRevision] = useState(0);
  const datasetPage = usePage(navigation.datasetPage);
  const studyPage = usePage(navigation.studyPage);
  const comparisonPage = usePage(navigation.comparisonPage);
  const refresh = () => {
    studyPage.reset();
    comparisonPage.reset();
    setRevision((n) => n + 1);
  };
  const [deployments, setDeployments] = useState([{ id: subject }]);
  const [inspection, setInspection] = useState<unknown>(null);
  const [preview, setPreview] = useState<Preview<Plan> | null>(null);
  const [localSelected, setLocalSelected] = useState(
    () =>
      readBenchmarkRoute(window.location.pathname + window.location.search)
        .artifacts.study,
  );
  const selected = navigation.selection?.selected ?? localSelected;
  const setSelected = navigation.selection?.select ?? setLocalSelected;
  const [message, setMessage] = useState("");
  const change = (value: Partial<Matrix>) => {
    setMatrix((m) => ({ ...m, ...value }));
    setPreview(null);
  };
  const datasetUrl = pagedUrl("/collections/datasets", pageParams(datasetPage));
  const studiesUrl = pagedUrl(
    "/studies",
    pageParams(studyPage),
    pageParams(comparisonPage, "comparison_"),
  );
  const retained = usePrivateRead<{
    d: PageInfo & { rows: DatasetSummary[] };
    s: {
      studies: Study[];
      study_comparisons: Result[];
      unavailable: number;
      studies_page?: PageInfo;
      comparisons_page?: PageInfo;
    };
  }>({
    key: `eval:studies:${datasetUrl}:${studiesUrl}:${revision}:${datasetPage.revision}:${studyPage.revision}:${comparisonPage.revision}`,
    load: async (signal) => {
      const [d, s] = await Promise.all([
        benchmarkApi<PageInfo & { rows: DatasetSummary[] }>(datasetUrl, {
          signal,
          timeout: 25000,
        }),
        benchmarkApi<{
          studies: Study[];
          study_comparisons: Result[];
          unavailable: number;
          studies_page?: PageInfo;
          comparisons_page?: PageInfo;
        }>(studiesUrl, { signal, timeout: 25000 }),
      ]);
      return { d, s };
    },
  });
  const datasets = retained.value?.d.rows ?? [];
  const rows = retained.value?.s.studies ?? [];
  const results = retained.value?.s.study_comparisons ?? [];
  const unavailable = retained.value?.s.unavailable ?? 0;
  const readError = retained.error?.message ?? "";
  const pages = {
    datasets: retained.value?.d,
    studies: retained.value?.s.studies_page,
    comparisons: retained.value?.s.comparisons_page,
  };
  useEffect(() => {
    if (!retained.value) {
      setPreview(null);
      setInspection(null);
      setDeployments([{ id: subject }]);
    }
  }, [retained.value]);
  useEffect(() => {
    if (!preview && !inspection) return;
    const lease = setTimeout(() => {
      setPreview(null);
      setInspection(null);
      setDeployments([{ id: subject }]);
    }, 30000);
    return () => clearTimeout(lease);
  }, [preview, inspection]);
  const selectedDataset = datasets.find((d) => d.id === matrix.dataset_id);
  return (
    <section className="benchmark-studies" aria-label="Dataset studies">
      <h2>Studies</h2>
      <p>
        Freeze a dataset and a matrix of two to four arms. Compare models with
        one process, processes with one deployment, or whole configurations as
        systems. Only synthetic conformance arms can run locally; live owner
        qualification and spending admission remain unavailable.
      </p>
      <p>
        <a href="/eval?view=datasets">Prepare datasets and references</a> ·{" "}
        <a href="/eval?view=review">Review responses independently</a> ·{" "}
        <a href="/eval?view=data">Explore portable archives</a>
      </p>
      {(error || readError) && <p role="alert">{error || readError}</p>}
      {message && <p role="status">{message}</p>}
      {unavailable > 0 && (
        <p>{unavailable} study artifacts are unavailable or withheld.</p>
      )}
      <details open={!rows.length}>
        <summary>Design a study matrix</summary>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void run(async (signal) => {
              setPreview(null);
              const p = await benchmarkApi<Preview<Plan>>("/studies/preview", {
                body: matrix,
                signal,
              });
              if (!signal.aborted) setPreview(p);
            });
          }}
        >
          <CollectionPage
            title="study datasets"
            info={pages.datasets}
            change={(p) => {
              datasetPage.set(p);
              change({ dataset_id: "", exercises: [] });
            }}
            busy={busy}
          />
          <fieldset disabled={busy}>
            <label>
              Study name
              <input
                required
                maxLength={160}
                value={matrix.name}
                onChange={(e) => change({ name: e.target.value })}
              />
            </label>
            <label>
              Study dataset
              <select
                required
                value={matrix.dataset_id}
                onChange={(e) => {
                  const d = datasets.find((d) => d.id === e.target.value);
                  change({
                    dataset_id: e.target.value,
                    exercises: [...new Set(d?.body.exercises ?? [])],
                  });
                }}
              >
                <option value="">Choose a frozen dataset</option>
                {datasets.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.body.name} · {d.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Comparison type
              <select
                value={matrix.comparison_type}
                onChange={(e) => change({ comparison_type: e.target.value })}
              >
                {["process", "model", "system"].map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
            <label>
              Order seed
              <input
                type="number"
                min={0}
                max={2147483647}
                value={matrix.seed}
                onChange={(e) => change({ seed: Number(e.target.value) })}
              />
            </label>
            <fieldset>
              <legend>Study exercises</legend>
              {[...new Set(selectedDataset?.body.exercises ?? [])].map((ex) => (
                <label key={ex}>
                  <input
                    type="checkbox"
                    checked={matrix.exercises.includes(ex)}
                    onChange={(e) =>
                      change({
                        exercises: e.target.checked
                          ? [...matrix.exercises, ex]
                          : matrix.exercises.filter((x) => x !== ex),
                      })
                    }
                  />
                  {label(ex)}
                </label>
              ))}
            </fieldset>
            {matrix.arms.map((arm, index) => (
              <fieldset key={arm.id}>
                <legend>Arm {arm.id.toUpperCase()}</legend>
                <label>
                  Arm {arm.id} name
                  <input
                    required
                    maxLength={100}
                    value={arm.name}
                    onChange={(e) =>
                      change({
                        arms: matrix.arms.map((a, n) =>
                          n === index ? { ...a, name: e.target.value } : a,
                        ),
                      })
                    }
                  />
                </label>
                <label>
                  Arm {arm.id} deployment
                  <select
                    value={arm.deployment}
                    onChange={(e) =>
                      change({
                        arms: matrix.arms.map((a, n) =>
                          n === index
                            ? { ...a, deployment: e.target.value }
                            : a,
                        ),
                      })
                    }
                  >
                    {[
                      ...new Set([
                        ...deployments.map((d) => d.id),
                        arm.deployment,
                      ]),
                    ].map((id) => (
                      <option key={id}>{id}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Arm {arm.id} process
                  <select
                    value={arm.condition}
                    onChange={(e) =>
                      change({
                        arms: matrix.arms.map((a, n) =>
                          n === index ? { ...a, condition: e.target.value } : a,
                        ),
                      })
                    }
                  >
                    {["native", "guided", "instrumented"].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
              </fieldset>
            ))}
            <div className="benchmark-actions">
              <button
                type="button"
                disabled={matrix.arms.length >= 4}
                onClick={() =>
                  change({
                    arms: [
                      ...matrix.arms,
                      {
                        id: String.fromCharCode(97 + matrix.arms.length),
                        name: `Arm ${matrix.arms.length + 1}`,
                        deployment: subject,
                        condition: "instrumented",
                      },
                    ],
                  })
                }
              >
                Add arm
              </button>
              <button
                type="button"
                disabled={matrix.arms.length <= 2}
                onClick={() => change({ arms: matrix.arms.slice(0, -1) })}
              >
                Remove last arm
              </button>
              <button
                type="button"
                onClick={() =>
                  void run(async (signal) => {
                    setPreview(null);
                    const r = await benchmarkApi<{
                      deployments: { id: string }[];
                    }>("/study-deployments", { method: "POST", signal });
                    if (!signal.aborted) {
                      setDeployments(r.deployments);
                      setInspection(r);
                    }
                  })
                }
              >
                Inspect owner deployments
              </button>
              <button disabled={!matrix.dataset_id || !matrix.exercises.length}>
                Preview study matrix
              </button>
            </div>
          </fieldset>
        </form>
        {inspection !== null && (
          <details>
            <summary>Read-only owner advertisement · execution closed</summary>
            <pre>{JSON.stringify(inspection, null, 2)}</pre>
          </details>
        )}
        {preview && (
          <section aria-label="Matrix preview">
            <h3>Review matrix before freezing</h3>
            <p>
              {preview.plan.runnable
                ? "Synthetic execution available · maximum cost 0 USD"
                : "Plan only · live execution unavailable"}
            </p>
            <ul>
              {preview.plan.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
            <details>
              <summary>Exact matrix, inputs, prompts and configuration</summary>
              <pre>{JSON.stringify(preview.plan, null, 2)}</pre>
            </details>
            <p>Digest: {preview.sha256}</p>
            <button
              disabled={busy}
              onClick={() =>
                void run(async (signal) => {
                  const row = await benchmarkApi<Study>("/studies", {
                    body: { ...matrix, expected: preview.sha256 },
                    signal,
                  });
                  if (!signal.aborted) {
                    setSelected(row.id);
                    setPreview(null);
                    refresh();
                    setMessage(
                      "Study frozen. Execution requires a separate start.",
                    );
                  }
                })
              }
            >
              Freeze reviewed matrix
            </button>
          </section>
        )}
      </details>
      <CollectionPage
        title="studies"
        info={pages.studies}
        change={studyPage.set}
        busy={busy}
      />
      <CollectionPage
        title="study comparisons"
        info={pages.comparisons}
        change={comparisonPage.set}
        busy={busy}
      />
      <label>
        Frozen study
        <select
          value={selected}
          onChange={(e) => {
            setSelected(e.target.value);
            setMessage("");
          }}
        >
          <option value="">Choose a study</option>
          {selected && !rows.some((r) => r.id === selected) && (
            <option value={selected}>
              Selected study · {selected.slice(0, 12)}
            </option>
          )}
          {rows.map((s) => (
            <option key={s.id} value={s.id}>
              {s.body.configuration.name} · {s.id.slice(0, 8)}
            </option>
          ))}
        </select>
      </label>
      {selected && (
        <StudyDetail
          key={selected}
          id={selected}
          results={results.filter(
            (r) => r.body.configuration.study_id === selected,
          )}
          saved={() => refresh()}
        />
      )}
    </section>
  );
}
function StudyDetail({
  id,
  results,
  saved,
}: {
  id: string;
  results: Result[];
  saved: () => void;
}) {
  const { run, busy, error } = useEvalAction();
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [choices, setChoices] = useState<Choice[]>([]);
  const [preview, setPreview] = useState<Preview<Result["body"]> | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [exportPreview, setExportPreview] = useState<{
    expected: string;
    sha256: string;
  } | null>(null);
  const [message, setMessage] = useState("");
  const clearComparison = () => {
    setPreview(null);
    setResult(null);
    setExportPreview(null);
  };
  const detailRead = usePrivateRead<Study>({
    key: `eval:study:${id}`,
    interval: 5000,
    load: (signal) =>
      benchmarkApi<Study>(`/studies/${id}`, { signal, timeout: 25000 }),
  });
  const detail = detailRead.value;
  const readError = detailRead.error?.message ?? "";
  useEffect(() => {
    if (!detail) {
      setEvidence(null);
      setChoices([]);
      setPreview(null);
      setResult(null);
      setExportPreview(null);
    }
  }, [detail]);
  useEffect(() => {
    if (!evidence && !preview && !result && !exportPreview) return;
    const lease = setTimeout(() => {
      setEvidence(null);
      setChoices([]);
      setPreview(null);
      setResult(null);
      setExportPreview(null);
    }, 30000);
    return () => clearTimeout(lease);
  }, [evidence, preview, result, exportPreview]);
  const request = { study_id: id, arm_a: a, arm_b: b, choices };
  const cmp = result?.body ?? preview?.plan;
  return (
    <section aria-label="Frozen study detail">
      {(error || readError) && <p role="alert">{error || readError}</p>}
      {message && <p role="status">{message}</p>}
      {detail && (
        <>
          <h3>{detail.body.configuration.name}</h3>
          <p>
            {detail.body.configuration.comparison_type} study · {id}
          </p>
          <p>{detail.note}</p>
          {detail.stop_reason && <p role="status">{detail.stop_reason}</p>}
          {detail.preparation?.can_complete && (
            <section aria-label="Study preparation recovery">
              <h4>Preparation interrupted</h4>
              <p>
                Retained arms: {detail.preparation.retained.length} · Remaining
                arms: {detail.preparation.remaining.length}
              </p>
              <p>{detail.preparation.note}</p>
              <ul>
                {detail.preparation.remaining.map((arm) => (
                  <li key={arm.arm_id}>
                    {arm.arm_id}: {arm.campaign_id}
                  </li>
                ))}
              </ul>
              <button
                disabled={busy || detail.worker_active}
                onClick={() =>
                  void run(async (signal) => {
                    clearComparison();
                    await benchmarkApi<Study>(`/studies/${id}/prepare`, {
                      body: { expected: detail.preparation!.expected },
                      signal,
                    });
                    if (!signal.aborted) {
                      await detailRead.refresh();
                      setMessage(
                        "Preparation complete. No work was dispatched. Start the synthetic matrix when ready.",
                      );
                    }
                  })
                }
              >
                Complete preparation without starting
              </button>
            </section>
          )}
          <details>
            <summary>Frozen matrix provenance</summary>
            <pre>{JSON.stringify(detail.body, null, 2)}</pre>
          </details>
          <div
            className="benchmark-table-scroll"
            role="region"
            aria-label="Study arm activity"
            tabIndex={0}
          >
            <table>
              <caption>Frozen arms and execution state</caption>
              <thead>
                <tr>
                  <th>Arm</th>
                  <th>Deployment</th>
                  <th>Process</th>
                  <th>State</th>
                  <th>Campaign</th>
                </tr>
              </thead>
              <tbody>
                {detail.body.arms.map((arm) => (
                  <tr key={arm.id}>
                    <th scope="row">
                      {arm.name} ({arm.id})
                    </th>
                    <td>{arm.deployment}</td>
                    <td>{arm.condition}</td>
                    <td>
                      {detail.campaigns?.[arm.id]?.status ?? "Not started"}
                    </td>
                    <td>
                      {detail.campaigns?.[arm.id] ? (
                        <a
                          href={`/eval?view=runs&campaign=${detail.campaigns[arm.id].id}`}
                        >
                          {detail.campaigns[arm.id].id}
                        </a>
                      ) : (
                        "None"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <button
            disabled={
              busy ||
              !detail.body.runnable ||
              detail.preparation?.can_complete ||
              detail.worker_active ||
              (Object.keys(detail.campaigns ?? {}).length > 0 &&
                !Object.values(detail.campaigns ?? {}).some(
                  (c) => c.status === "frozen",
                ))
            }
            onClick={() =>
              void run(async (signal) => {
                clearComparison();
                await benchmarkApi<Study>(`/studies/${id}/start`, {
                  method: "POST",
                  signal,
                });
                if (!signal.aborted) {
                  await detailRead.refresh();
                  setMessage(
                    "Synthetic matrix started serially. Inspect Runs for pause, stop and reconciliation.",
                  );
                }
              })
            }
          >
            Start synthetic matrix
          </button>
          {!detail.body.runnable && <p>{detail.body.reasons.join(" · ")}</p>}
          <h3>Compare two settled arms</h3>
          <p>
            Missing judgments remain unassessable. Select the same references on
            both arms. Fart primary scores require a reviewed non-Fart baseline
            in each arm. Results disclose reviewer identities; use Review for
            independent judging.
          </p>
          {[
            { title: "Comparison arm A", value: a, set: setA },
            { title: "Comparison arm B", value: b, set: setB },
          ].map((x) => (
            <label key={x.title}>
              {x.title}
              <select
                value={x.value}
                onChange={(e) => {
                  x.set(e.target.value);
                  setChoices([]);
                  setEvidence(null);
                  clearComparison();
                }}
              >
                <option value="">Choose arm</option>
                {detail.body.arms.map((arm) => (
                  <option key={arm.id} value={arm.id}>
                    {arm.name} ({arm.id})
                  </option>
                ))}
              </select>
            </label>
          ))}
          <button
            disabled={busy || !a || !b || a === b}
            onClick={() =>
              void run(async (signal) => {
                setEvidence(null);
                setChoices([]);
                clearComparison();
                const value = await benchmarkApi<Evidence>(
                  `/studies/${id}/evidence`,
                  { signal },
                );
                if (!signal.aborted) setEvidence(value);
              })
            }
          >
            Load reviewed evidence
          </button>
          {evidence && (
            <section aria-label="Study review selection">
              <p>{evidence.note}</p>
              {evidence.partial && (
                <p role="alert">
                  Evidence discovery is partial: {evidence.unavailable}{" "}
                  unavailable or unchecked artifacts. {evidence.coverage}
                </p>
              )}
              {!evidence.evaluations.length && (
                <p>
                  No saved evaluations. Create them in Review, or preview
                  without grades to inspect execution coverage.
                </p>
              )}
              {evidence.evaluations
                .filter((ev) =>
                  [
                    detail.campaigns?.[a]?.id,
                    detail.campaigns?.[b]?.id,
                  ].includes(ev.selection.campaign_id),
                )
                .map((ev) => {
                  const chosen = choices.find((c) => c.evaluation_id === ev.id);
                  return (
                    <fieldset key={ev.id}>
                      <legend>
                        {label(ev.spec.exercise)} · {ev.spec.item_id} ·{" "}
                        {ev.id.slice(0, 8)}
                      </legend>
                      <small>
                        Campaign {ev.selection.campaign_id} · clip{" "}
                        {ev.spec.clip_id}
                      </small>
                      <label>
                        <input
                          type="checkbox"
                          checked={!!chosen}
                          onChange={(e) => {
                            clearComparison();
                            setChoices((c) =>
                              e.target.checked
                                ? [
                                    ...c,
                                    { evaluation_id: ev.id, review_ids: [] },
                                  ]
                                : c.filter((x) => x.evaluation_id !== ev.id),
                            );
                          }}
                        />
                        Include evaluation
                      </label>
                      {ev.reviews.map((r) => (
                        <label key={r.id}>
                          <input
                            type="checkbox"
                            disabled={
                              !chosen ||
                              (!chosen.review_ids.includes(r.id) &&
                                chosen.review_ids.length >= 2)
                            }
                            checked={chosen?.review_ids.includes(r.id) ?? false}
                            onChange={(e) => {
                              clearComparison();
                              setChoices((c) =>
                                c.map((x) =>
                                  x.evaluation_id === ev.id
                                    ? {
                                        ...x,
                                        review_ids: e.target.checked
                                          ? [...x.review_ids, r.id]
                                          : x.review_ids.filter(
                                              (v) => v !== r.id,
                                            ),
                                      }
                                    : x,
                                ),
                              );
                            }}
                          />
                          {r.body.reviewer} ·{" "}
                          {r.body.parents.length
                            ? "Adjudication"
                            : "Independent review"}{" "}
                          · {r.body.result.score ?? "Unassessable"} ·{" "}
                          {r.id.slice(0, 8)}
                        </label>
                      ))}
                    </fieldset>
                  );
                })}
            </section>
          )}
          <button
            disabled={busy || !a || !b || a === b}
            onClick={() =>
              void run(async (signal) => {
                clearComparison();
                const value = await benchmarkApi<Preview<Result["body"]>>(
                  "/study-comparisons/preview",
                  { body: request, signal },
                );
                if (!signal.aborted) setPreview(value);
              })
            }
          >
            Preview study comparison
          </button>
          {preview && (
            <button
              disabled={busy}
              onClick={() =>
                void run(async (signal) => {
                  const value = await benchmarkApi<Result>(
                    "/study-comparisons",
                    { body: { ...request, expected: preview.sha256 }, signal },
                  );
                  if (!signal.aborted) {
                    setPreview(null);
                    setResult(value);
                    saved();
                  }
                })
              }
            >
              Save reviewed study comparison
            </button>
          )}
        </>
      )}
      <label>
        Saved study comparison
        <select
          value={result?.id ?? ""}
          onChange={(e) => {
            const value = e.target.value;
            clearComparison();
            if (value)
              void run(async (signal) => {
                const row = await benchmarkApi<Result>(
                  `/study-comparisons/${value}`,
                  { signal },
                );
                if (!signal.aborted) setResult(row);
              });
          }}
        >
          <option value="">Choose a saved comparison</option>
          {results.map((r) => (
            <option key={r.id}>{r.id}</option>
          ))}
        </select>
      </label>
      {cmp && (
        <>
          <Comparison
            value={{
              body: cmp,
              operational_classification:
                result?.operational_classification ??
                preview?.operational_classification,
            }}
          />
          <div
            className="benchmark-table-scroll"
            role="region"
            aria-label="Study execution metrics"
            tabIndex={0}
          >
            <table>
              <caption>
                Execution activity · recorded process wall time is not model
                latency
              </caption>
              <thead>
                <tr>
                  <th>Arm</th>
                  <th>Sealed passes</th>
                  <th>Physical model calls</th>
                  <th>Reported cost USD</th>
                  <th>Process wall ms</th>
                </tr>
              </thead>
              <tbody>
                {cmp.execution.map((e) => (
                  <tr key={e.arm}>
                    <th scope="row">{e.arm}</th>
                    <td>{e.sealed_passes}</td>
                    <td>{e.physical_model_calls}</td>
                    <td>{e.reported_cost_usd}</td>
                    <td>{e.process_wall_ms.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <details>
            <summary>Historical v1 classification output</summary>
            <p>{cmp.classification_note}</p>
            <small>
              Preserved for replay. Missing judging may be represented as
              undetermined in this frozen output; use current operational
              coverage above.
            </small>
            <pre>{JSON.stringify(cmp.fart_classification, null, 2)}</pre>
          </details>
        </>
      )}
      {result && (
        <>
          <p>Saved comparison: {result.id}</p>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                setExportPreview(null);
                const p = await benchmarkApi<{
                  expected: string;
                  sha256: string;
                }>(`/study-comparisons/${result.id}/export/preview`, {
                  method: "POST",
                  signal,
                  timeout: 60000,
                });
                if (!signal.aborted) setExportPreview(p);
              })
            }
          >
            Preview portable study export
          </button>
        </>
      )}
      {exportPreview && result && (
        <section>
          <p>
            Export contains dataset audio, references, reviewer identities,
            responses and matrix evidence. All study arms must be settled. Keep
            private material local.
          </p>
          <details>
            <summary>Verified archive contents</summary>
            <pre>{JSON.stringify(exportPreview, null, 2)}</pre>
          </details>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const archive = await benchmarkApi<{ id: string }>(
                  `/study-comparisons/${result.id}/export?expected=${exportPreview.sha256}`,
                  { method: "POST", signal, timeout: 60000 },
                );
                if (!signal.aborted) {
                  setExportPreview(null);
                  setMessage(
                    `Study archive saved: ${archive.id}. Download or replay it in Data.`,
                  );
                }
              })
            }
          >
            Save portable study archive
          </button>
        </section>
      )}
    </section>
  );
}
