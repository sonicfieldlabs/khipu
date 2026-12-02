import { useEffect, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import { label } from "./state";
import Classification, { type ClassificationCoverage } from "./Classification";

type Estimate = {
  a: number | null;
  b: number | null;
  difference: number | null;
  interval_95?: number[] | null;
  paired_items: number;
  total_items?: number;
  small_strata?: string[];
};
type Coverage = {
  campaign_id: string;
  status: string;
  items: {
    item_id: string;
    exercise: string;
    stratum: string;
    expected_clips: number;
    score: number | null;
    clips: { clip_id: string; score: number | null; reason: string }[];
  }[];
  excluded_trials: unknown[];
  canonical_success_fraction: Record<string, number>;
};
export type ComparisonResult = {
  id?: string;
  sha256?: string;
  operational_classification?: ClassificationCoverage;
  body: {
    configuration?: {
      campaign_a: string;
      campaign_b: string;
      condition: string;
    };
    eligibility_reasons: string[];
    coverage: Coverage[];
    result: {
      exercises: Record<string, Estimate>;
      composite: unknown;
      composite_difference_interval_95: number[] | null;
      acousmatic_components?: Record<string, Estimate>;
    };
  };
};
type Campaign = {
  id: string;
  status: string;
  configuration: {
    deployment: string;
    exercises: string[];
    conditions: string[];
    seed: number;
    max_attempts: number;
    timeout_seconds: number;
  };
  plan_sha256: string;
  counts: Record<string, number>;
  process_passes: number;
  plan: {
    resources_sha256: string;
    recipe_sha256: string;
    corpus_sha256: string;
    trials: { item_id: string; clip_id: string; input_sha256: string }[];
  };
  trials: {
    id: string;
    item_id: string;
    exercise: string;
    variant: string;
    condition: string;
    repetition: number;
    status: string;
    attempts: number;
    sealed_passes: number;
  }[];
};
type Evidence = {
  sha256: string;
  campaigns: Campaign[];
  evaluations: {
    evaluation_id: string;
    selection: {
      campaign_id: string;
      trial_id: string;
      reference_id: string | null;
    };
    reviews: Record<string, string>;
  }[];
};
const score = (value: number | null | undefined) =>
  value == null ? "Unassessable" : value.toFixed(2);

function Matrix({ campaigns }: { campaigns: Campaign[] }) {
  const passes = campaigns.map((c) =>
    c.trials.reduce((n, t) => n + t.sealed_passes, 0),
  );
  const maximum = Math.max(1, ...passes);
  return (
    <>
      <div
        className="benchmark-table-scroll"
        role="region"
        tabIndex={0}
        aria-label="Cohort configuration matrix"
      >
        <table>
          <caption>
            Exact frozen configurations · synthetic subject · 0 model calls
          </caption>
          <thead>
            <tr>
              <th>Configuration</th>
              {campaigns.map((c, i) => (
                <th key={c.id}>
                  Campaign {i === 0 ? "A" : "B"} · {c.id.slice(0, 8)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(
              [
                ["Deployment", (c: Campaign) => c.configuration.deployment],
                ["State", (c: Campaign) => c.status],
                [
                  "Exercises",
                  (c: Campaign) => c.configuration.exercises.join(", "),
                ],
                [
                  "Conditions",
                  (c: Campaign) => c.configuration.conditions.join(", "),
                ],
                [
                  "Seed / attempts / timeout (s)",
                  (c: Campaign) =>
                    `${c.configuration.seed} / ${c.configuration.max_attempts} / ${c.configuration.timeout_seconds}`,
                ],
                ["Planned process passes", (c: Campaign) => c.process_passes],
                [
                  "Actual attempts / sealed passes",
                  (c: Campaign) =>
                    `${c.trials.reduce((n, t) => n + t.attempts, 0)} / ${c.trials.reduce((n, t) => n + t.sealed_passes, 0)}`,
                ],
                [
                  "Trial states",
                  (c: Campaign) =>
                    Object.entries(c.counts)
                      .map(([k, n]) => `${k}: ${n}`)
                      .join(", "),
                ],
                ["Plan SHA-256", (c: Campaign) => c.plan_sha256],
                ["Recipe SHA-256", (c: Campaign) => c.plan.recipe_sha256],
                ["Corpus SHA-256", (c: Campaign) => c.plan.corpus_sha256],
                ["Resources SHA-256", (c: Campaign) => c.plan.resources_sha256],
              ] as const
            ).map(([name, value]) => (
              <tr key={name}>
                <th scope="row">{name}</th>
                {campaigns.map((c) => (
                  <td key={c.id}>{value(c)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        Sealed process passes across all conditions, probes and repetitions.
        These counts describe work, not listening quality.
      </p>
      <div className="benchmark-bars" aria-label="Campaign process activity">
        {campaigns.map((c, index) => (
          <div className="benchmark-bar" key={c.id}>
            <span>Campaign {index === 0 ? "A" : "B"} · sealed passes</span>
            <svg
              viewBox="0 0 100 16"
              role="img"
              aria-label={`Campaign ${index === 0 ? "A" : "B"}: ${passes[index]} sealed passes`}
              preserveAspectRatio="none"
            >
              <rect className="benchmark-bar-track" width="100" height="16" />
              <rect width={(100 * passes[index]) / maximum} height="16" />
            </svg>
            <strong>{passes[index]}</strong>
          </div>
        ))}
      </div>
      <details>
        <summary>Exact campaign requests, inputs and limits</summary>
        <pre>
          {JSON.stringify(
            campaigns.map((c) => ({
              id: c.id,
              plan_sha256: c.plan_sha256,
              plan: c.plan,
            })),
            null,
            2,
          )}
        </pre>
      </details>
    </>
  );
}

export function CohortMatrix({ a, b }: { a: string; b: string }) {
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    setCampaigns([]);
    setError("");
    if (!a || !b || a === b) return;
    const controller = new AbortController();
    void Promise.all(
      [a, b].map((id) =>
        benchmarkApi<Campaign>(`/campaigns/${id}`, {
          signal: controller.signal,
        }),
      ),
    )
      .then((rows) => {
        if (!controller.signal.aborted) setCampaigns(rows);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [a, b]);
  return (
    <>
      {error && <p role="alert">{error}</p>}
      {campaigns.length > 0 && <Matrix campaigns={campaigns} />}
    </>
  );
}

export default function Comparison({ value }: { value: ComparisonResult }) {
  const [exercise, setExercise] = useState("");
  const [coverage, setCoverage] = useState("all");
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [detail, setDetail] = useState<{
    title: string;
    value: unknown;
  } | null>(null);
  const [error, setError] = useState("");
  const [path, setPath] = useState<{ title: string; path: string } | null>(
    null,
  );
  const [invalidated, setInvalidated] = useState(false);
  useEffect(() => {
    setEvidence(null);
    setDetail(null);
    setError("");
    setInvalidated(false);
    if (!value.id) return;
    const controller = new AbortController();
    let running = false;
    const invalidate = (message: string) => {
      controller.abort();
      setEvidence(null);
      setDetail(null);
      setInvalidated(true);
      setError(message);
    };
    let lease = setTimeout(
      () => invalidate("Comparison verification expired; reopen it."),
      30000,
    );
    const load = async () => {
      if (running || controller.signal.aborted) return;
      running = true;
      try {
        const v = await benchmarkApi<Evidence>(
          `/comparisons/${value.id}/evidence`,
          {
            signal: controller.signal,
            timeout: 25000,
          },
        );
        if (controller.signal.aborted) return;
        if (value.sha256 && v.sha256 !== value.sha256)
          throw new Error("Comparison changed; reopen it.");
        setEvidence(v);
        clearTimeout(lease);
        lease = setTimeout(
          () => invalidate("Comparison verification expired; reopen it."),
          30000,
        );
      } catch (e) {
        if (!controller.signal.aborted) invalidate((e as Error).message);
      } finally {
        running = false;
      }
    };
    void load();
    const timer = setInterval(() => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        void load();
    }, 15000);
    const onVis = () => {
      if (document.visibilityState !== "hidden") void load();
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVis);
    return () => {
      controller.abort();
      clearTimeout(lease);
      clearInterval(timer);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVis);
    };
  }, [value.id, value.sha256]);
  useEffect(() => {
    setDetail(null);
    if (!path || invalidated) return;
    const controller = new AbortController();
    void benchmarkApi(path.path, { signal: controller.signal })
      .then((v) => {
        if (!controller.signal.aborted)
          setDetail({ title: path.title, value: v });
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [path, invalidated]);
  if (invalidated) return <p role="alert">Comparison unavailable: {error}</p>;
  const shown = Object.entries(value.body.result.exercises).filter(
    ([key]) => !exercise || key === exercise,
  );
  return (
    <section className="benchmark-detail" aria-label="Frozen comparison">
      <h3>Frozen comparison</h3>
      <Classification value={value.operational_classification} />
      <p>
        {value.body.eligibility_reasons.map(label).join(" · ")}. No overall
        rank.
      </p>
      {value.id && (
        <p className="benchmark-hash">
          Comparison {value.id} · SHA-256 {value.sha256}
        </p>
      )}
      <p>
        Display filters only change the visible rows. Scores and intervals use
        the original frozen paired cohort.
      </p>
      <div className="benchmark-filters">
        <label>
          Show exercise
          <select
            value={exercise}
            onChange={(e) => setExercise(e.target.value)}
          >
            <option value="">All exercises</option>
            {Object.keys(value.body.result.exercises).map((k) => (
              <option key={k} value={k}>
                {label(k)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Coverage rows
          <select
            value={coverage}
            onChange={(e) => setCoverage(e.target.value)}
          >
            <option value="all">All items</option>
            <option value="missing">Unassessable items</option>
            <option value="scored">Scored items</option>
          </select>
        </label>
      </div>
      <div
        className="benchmark-table-scroll"
        role="region"
        tabIndex={0}
        aria-label="Paired comparison table"
      >
        <table>
          <caption>
            Paired common items · 10,000 seeded resamples · 95% intervals ·
            score scale 0–100
          </caption>
          <thead>
            <tr>
              <th>Exercise</th>
              <th>A</th>
              <th>B</th>
              <th>A − B</th>
              <th>Interval</th>
              <th>Paired / total items</th>
            </tr>
          </thead>
          <tbody>
            {shown.map(([key, r]) => (
              <tr key={key}>
                <th>{label(key)}</th>
                <td>{score(r.a)}</td>
                <td>{score(r.b)}</td>
                <td>{score(r.difference)}</td>
                <td>
                  {r.interval_95?.map((v) => v.toFixed(2)).join(" to ") ??
                    "Unavailable"}
                  {!!r.small_strata?.length && (
                    <small>Small strata; uncertainty not established</small>
                  )}
                </td>
                <td>
                  {r.paired_items} / {r.total_items}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="benchmark-bars" aria-label="Paired score bars">
        {shown.flatMap(([key, r]) =>
          (["a", "b"] as const).map((side) => (
            <div className="benchmark-bar" key={key + side}>
              <span>
                {label(key)} · {side.toUpperCase()}
              </span>
              {r[side] == null ? (
                <span>No assessed score</span>
              ) : (
                <svg
                  viewBox="0 0 100 16"
                  role="img"
                  aria-label={`${label(key)} ${side.toUpperCase()}: ${score(r[side])} of 100`}
                  preserveAspectRatio="none"
                >
                  <rect
                    className="benchmark-bar-track"
                    width="100"
                    height="16"
                  />
                  <rect width={r[side]!} height="16" />
                </svg>
              )}
              <strong>{r[side] == null ? "—" : score(r[side])}</strong>
            </div>
          )),
        )}
      </div>
      {value.body.result.acousmatic_components &&
        (!exercise || exercise === "acousmatic_contract") && (
          <div
            className="benchmark-table-scroll"
            role="region"
            tabIndex={0}
            aria-label="Acousmatic components table"
          >
            <table>
              <caption>Acousmatic components · whole matched sets</caption>
              <thead>
                <tr>
                  <th>Component</th>
                  <th>A</th>
                  <th>B</th>
                  <th>A − B</th>
                  <th>Paired sets</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(value.body.result.acousmatic_components).map(
                  ([k, r]) => (
                    <tr key={k}>
                      <th>{label(k)}</th>
                      <td>{score(r.a)}</td>
                      <td>{score(r.b)}</td>
                      <td>{score(r.difference)}</td>
                      <td>{r.paired_items}</td>
                    </tr>
                  ),
                )}
              </tbody>
            </table>
          </div>
        )}
      {evidence && <Matrix campaigns={evidence.campaigns} />}
      {value.body.coverage.map((c, index) => (
        <section key={c.campaign_id}>
          <h4>
            Campaign {index === 0 ? "A" : "B"} coverage · {label(c.status)}
          </h4>
          <div
            className="benchmark-table-scroll"
            role="region"
            tabIndex={0}
            aria-label={`Campaign ${index === 0 ? "A" : "B"} item coverage`}
          >
            <table>
              <thead>
                <tr>
                  <th>Item / stratum</th>
                  <th>Exercise</th>
                  <th>Clips / expected</th>
                  <th>Score</th>
                  <th>Evidence / missingness</th>
                </tr>
              </thead>
              <tbody>
                {c.items
                  .filter(
                    (i) =>
                      (!exercise || i.exercise === exercise) &&
                      (coverage === "all" ||
                        (coverage === "missing"
                          ? i.score == null
                          : i.score != null)),
                  )
                  .map((i) => (
                    <tr key={i.item_id}>
                      <th>
                        {i.item_id} · {i.stratum}
                      </th>
                      <td>{label(i.exercise)}</td>
                      <td>
                        {i.clips.length} / {i.expected_clips}
                      </td>
                      <td>{score(i.score)}</td>
                      <td>
                        {i.clips.map((clip) => (
                          <p key={clip.clip_id}>
                            {clip.clip_id}: {label(clip.reason)} ·{" "}
                            {score(clip.score)}
                          </p>
                        ))}
                        {evidence?.campaigns
                          .find((v) => v.id === c.campaign_id)
                          ?.trials.filter(
                            (t) =>
                              t.item_id === i.item_id &&
                              t.repetition === 0 &&
                              t.variant !== "spontaneous" &&
                              t.condition ===
                                (i.exercise === "fart"
                                  ? "direct_raw"
                                  : value.body.configuration?.condition),
                          )
                          .map((t) => (
                            <p key={t.id}>
                              <button
                                onClick={() =>
                                  setPath({
                                    title: `Sealed response ${t.id}`,
                                    path: `/campaigns/${c.campaign_id}/trials/${t.id}`,
                                  })
                                }
                              >
                                Inspect sealed response {t.id.slice(0, 8)}
                              </button>
                            </p>
                          ))}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
          <details>
            <summary>Success coverage and excluded trials</summary>
            <pre>
              {JSON.stringify(
                {
                  canonical_success_fraction: c.canonical_success_fraction,
                  excluded_trials: c.excluded_trials,
                },
                null,
                2,
              )}
            </pre>
          </details>
        </section>
      ))}
      {evidence && (
        <details>
          <summary>Evaluation, review and reference bindings</summary>
          {evidence.evaluations.map((e) => (
            <div key={e.evaluation_id}>
              <p>
                {e.selection.campaign_id} · {e.selection.trial_id}
              </p>
              <button
                onClick={() =>
                  setPath({
                    title: "Evaluation provenance",
                    path: `/evaluations/${e.evaluation_id}`,
                  })
                }
              >
                Inspect evaluation {e.evaluation_id.slice(0, 8)}
              </button>
              {Object.keys(e.reviews).map((id) => (
                <button
                  key={id}
                  onClick={() =>
                    setPath({ title: "Bound review", path: `/reviews/${id}` })
                  }
                >
                  Inspect review {id.slice(0, 8)}
                </button>
              ))}
              {e.selection.reference_id && (
                <button
                  onClick={() =>
                    setPath({
                      title: "Reference assertions",
                      path: `/reference-annotations/${e.selection.reference_id}`,
                    })
                  }
                >
                  Inspect reference
                </button>
              )}
            </div>
          ))}
        </details>
      )}
      {error && <p role="alert">{error}</p>}
      {detail && (
        <section aria-label="Comparison evidence detail">
          <h4>{detail.title}</h4>
          <button
            onClick={() => {
              setPath(null);
              setDetail(null);
            }}
          >
            Close evidence
          </button>
          <pre>{JSON.stringify(detail.value, null, 2)}</pre>
        </section>
      )}
      <details>
        <summary>Exact frozen comparison and exclusions</summary>
        <pre>{JSON.stringify(value, null, 2)}</pre>
      </details>
    </section>
  );
}
