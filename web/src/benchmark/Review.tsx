import { useEffect, useRef, useState } from "react";
import Judge from "./Judge";
import Audition from "./Audition";
import type { Task, Rubric } from "./reviewTypes";
import {
  reviewDrafts,
  dropReviewDraft,
  draftScope,
  clearReviewDrafts,
  type ReviewDraft,
} from "./reviewDrafts";
import { benchmarkApi } from "./useBenchmark";
import { label } from "./state";
import Comparison, { CohortMatrix, type ComparisonResult } from "./Comparison";

type Row = {
  id: string;
  created_at?: string;
  selection?: {
    campaign_id?: string;
    trial_id?: string;
    observation_id?: string;
  };
  dataset_id?: string;
  evidence_class?: string;
  item_id?: string;
  reviewer?: string;
  author?: string;
  evaluation_id?: string;
  parents?: string[];
  result?: { score: number | null; assessed_weight: number };
};
type Campaign = {
  configuration?: { suite: string };
  id: string;
  status: string;
  trials?: {
    id: string;
    exercise: string;
    condition: string;
    status: string;
    repetition: number;
  }[];
};
type Item = { id: string; exercise: string; asset_ids: string[] };
type Data = {
  campaigns: Campaign[];
  evaluations: Row[];
  references: Row[];
  reviews: Row[];
  comparisons: Row[];
  rubrics: Rubric[];
  items: Item[];
  unavailable: number;
  corpus_sha256?: string;
  unavailable_details: { kind: string; id: string | null; reason: string }[];
};
type Preview = {
  sha256: string;
  plan: { diagnostics: Record<string, unknown>; eligibility_reasons: string[] };
};
type Resolution = {
  status: string;
  score: number | null;
  result?: {
    assessed_weight: number;
    subtotal: number;
    penalty: number;
    components?: Record<string, number | null>;
    aci?: number | null;
  } | null;
};
const uid = () => crypto.randomUUID();
const number = (v: number | null) =>
  v === null ? "Unassessable" : v.toFixed(2);

export default function ReviewPage({
  compareOnly = false,
}: {
  compareOnly?: boolean;
}) {
  const [data, setData] = useState<Data | null>(null);
  const [section, setSection] = useState(compareOnly ? "compare" : "prepare");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const [campaign, setCampaign] = useState<Campaign | null>(null);
  const [trial, setTrial] = useState("");
  const [reference, setReference] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [task, setTask] = useState<Task | null>(null);
  const [restoreDraft, setRestoreDraft] = useState(false);
  const [reviewDetail, setReviewDetail] = useState<unknown>(null);
  const [draftRevision, setDraftRevision] = useState(0);
  const drafts = reviewDrafts();
  void draftRevision;
  function openTask(value: Task, restore = false) {
    setRestoreDraft(restore);
    setTask(value);
  }

  const [itemId, setItemId] = useState("");
  const [clipId, setClipId] = useState("");
  const [author, setAuthor] = useState("");
  const [assertions, setAssertions] = useState<Record<string, string>>({});
  const [source, setSource] = useState("");
  const [basis, setBasis] = useState("human_report");
  const [parents, setParents] = useState<string[]>([]);
  const [adjudication, setAdjudication] = useState("");
  const [referenceDetail, setReferenceDetail] = useState<{
    body: {
      author: string;
      assertions: { criterion: string; text: string; source: string }[];
    };
  } | null>(null);
  const [evaluationId, setEvaluationId] = useState("");
  const [reviewIds, setReviewIds] = useState<string[]>([]);
  const [resolution, setResolution] = useState<Resolution | null>(null);
  const [comparison, setComparison] = useState<ComparisonResult | null>(null);
  const [compareA, setCompareA] = useState("");
  const [compareB, setCompareB] = useState("");
  const [condition, setCondition] = useState("native");
  const [choices, setChoices] = useState<Record<string, string[]>>({});
  const controller = useRef<AbortController | null>(null);
  const blocked = useRef(false);
  const item = data?.items.find((i) => i.id === itemId);
  const rules = data?.rubrics.find((r) => r.exercise === item?.exercise);

  function invalidateDetails() {
    setTask(null);
    setPreview(null);
    setCampaign(null);
    setReferenceDetail(null);
    setResolution(null);
    setComparison(null);
    setReviewDetail(null);
  }

  useEffect(() => {
    // A visibility refresh can supersede an action between its start and cleanup.
    // That action's aborted finally block must not leave this new view busy.
    setBusy(false);
    const abort = new AbortController();
    controller.current = abort;
    const clear = () => {
      controller.current?.abort();
      setData(null);
      setTask(null);
      setPreview(null);
      setCampaign(null);
      setTrial("");
      setReference("");
      setAssertions({});
      setSource("");
      setAuthor("");
      setParents([]);
      setAdjudication("");
      setReferenceDetail(null);
      setEvaluationId("");
      setReviewIds([]);
      setResolution(null);
      setComparison(null);
      setReviewDetail(null);
      setChoices({});
      setBusy(false);
      setMessage("");
      setItemId("");
      setClipId("");
      setCompareA("");
      setCompareB("");
    };
    const workspace = () => {
      blocked.current = true;
      clearReviewDrafts();
      clear();
      setError("Workspace changed; review drafts discarded. Reopen Eval.");
    };
    const visibility = () => {
      if (document.visibilityState === "hidden") clear();
      else setEpoch((n) => n + 1);
    };
    const load = async () => {
      if (blocked.current || document.visibilityState === "hidden") return;
      try {
        const [cs, es, refs, rs, comparisons, rubrics, items] =
          await Promise.all([
            benchmarkApi<{
              campaigns: Campaign[];
              unavailable: number;
              unavailable_details?: { id: string | null; reason: string }[];
            }>("/campaigns", { signal: abort.signal }),
            benchmarkApi<{
              evaluations: Row[];
              unavailable: number;
              unavailable_details?: { id: string | null; reason: string }[];
            }>("/evaluations", { signal: abort.signal }),
            benchmarkApi<{
              references: Row[];
              unavailable: number;
              unavailable_details?: { id: string | null; reason: string }[];
            }>("/reference-annotations", { signal: abort.signal }),
            benchmarkApi<{
              reviews: Row[];
              unavailable: number;
              unavailable_details?: { id: string | null; reason: string }[];
            }>("/reviews", {
              signal: abort.signal,
            }),
            benchmarkApi<{
              comparisons: Row[];
              unavailable: number;
              unavailable_details?: { id: string | null; reason: string }[];
            }>("/comparisons", { signal: abort.signal }),
            benchmarkApi<{ rubrics: Rubric[] }>("/rubrics", {
              signal: abort.signal,
            }),
            benchmarkApi<{ items: Item[]; sha256?: string }>("/items", {
              signal: abort.signal,
            }),
          ]);
        if (!abort.signal.aborted)
          setData({
            campaigns: cs.campaigns,
            evaluations: es.evaluations,
            references: refs.references,
            reviews: rs.reviews,
            comparisons: comparisons.comparisons,
            rubrics: rubrics.rubrics,
            items: items.items,
            corpus_sha256: items.sha256,
            unavailable_details: [
              ["campaign", cs],
              ["evaluation", es],
              ["reference", refs],
              ["review", rs],
              ["comparison", comparisons],
            ].flatMap(([kind, value]) =>
              (
                (
                  value as {
                    unavailable_details?: {
                      id: string | null;
                      reason: string;
                    }[];
                  }
                ).unavailable_details ?? []
              ).map((v) => ({ ...v, kind: String(kind) })),
            ),
            unavailable:
              cs.unavailable +
              es.unavailable +
              refs.unavailable +
              rs.unavailable +
              comparisons.unavailable,
          });
      } catch (e) {
        if (!abort.signal.aborted) {
          invalidateDetails();
          setData(null);
          setError((e as Error).message);
        }
      }
    };
    window.addEventListener("khipu-workspace-change", workspace);
    document.addEventListener("visibilitychange", visibility);
    void load();
    return () => {
      abort.abort();
      controller.current?.abort();
      window.removeEventListener("khipu-workspace-change", workspace);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [epoch]);

  async function run(work: (signal: AbortSignal) => Promise<void>) {
    if (busy || blocked.current || document.visibilityState === "hidden")
      return;
    controller.current?.abort();
    const c = new AbortController();
    controller.current = c;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await work(c.signal);
    } catch (e) {
      if (!c.signal.aborted) {
        setError((e as Error).message);
        if (task) {
          // A rejected grade is not source revocation. Preserve the form only
          // when its original task still verifies; never silently replace it.
          try {
            const fresh = await benchmarkApi<Task>(
              `/evaluations/${task.id}/task`,
              {
                signal: c.signal,
              },
            );
            if (!c.signal.aborted && fresh.sha256 !== task.sha256)
              setTask(null);
          } catch {
            if (!c.signal.aborted) setTask(null);
          }
        } else invalidateDetails();
      }
    } finally {
      if (!c.signal.aborted) setBusy(false);
    }
  }
  async function send<T>(path: string, body: unknown, signal: AbortSignal) {
    return benchmarkApi<T>(path, {
      method: "POST",
      body,
      signal,
      timeout: 30000,
    });
  }
  const selection = {
    campaign_id: campaign?.id,
    trial_id: trial,
    reference_id: reference || null,
  };
  useEffect(() => {
    if (!task) return;
    const c = new AbortController();
    let checking = false;
    const invalidate = (message: string) => {
      c.abort();
      setTask(null);
      setError(message);
    };
    let lease = setTimeout(
      () =>
        invalidate(
          "Task verification expired. Resume the draft after checking sources.",
        ),
      30000,
    );
    const check = async () => {
      if (checking || c.signal.aborted) return;
      checking = true;
      try {
        const fresh = task.adjudication_reviews
          ? await send<Task>(
              `/evaluations/${task.id}/adjudication-preview`,
              {
                evaluation_id: task.id,
                review_ids: task.adjudication_reviews.map((r) => r.id),
              },
              c.signal,
            )
          : await benchmarkApi<Task>(`/evaluations/${task.id}/task`, {
              signal: c.signal,
              timeout: 25000,
            });
        if (c.signal.aborted) return;
        if (JSON.stringify(fresh) !== JSON.stringify(task))
          throw new Error(
            "Task evidence changed. Reopen a verified task; the draft cannot be submitted here.",
          );
        clearTimeout(lease);
        lease = setTimeout(
          () =>
            invalidate(
              "Task verification expired. Resume the draft after checking sources.",
            ),
          30000,
        );
      } catch (e) {
        if (!c.signal.aborted) invalidate((e as Error).message);
      } finally {
        checking = false;
      }
    };
    const timer = setInterval(() => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        void check();
    }, 15000);
    const onVis = () => {
      if (document.visibilityState !== "hidden") void check();
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVis);
    return () => {
      c.abort();
      clearTimeout(lease);
      clearInterval(timer);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVis);
    };
  }, [task]);

  async function resumeDraft(draft: ReviewDraft, signal: AbortSignal) {
    const scope = draftScope();
    const fresh = draft.parents.length
      ? await send<Task>(
          `/evaluations/${draft.id}/adjudication-preview`,
          { evaluation_id: draft.id, review_ids: draft.parents },
          signal,
        )
      : await benchmarkApi<Task>(`/evaluations/${draft.id}/task`, { signal });
    if (signal.aborted || scope !== draftScope()) return;
    if (
      fresh.sha256 !== draft.sha256 ||
      JSON.stringify(fresh.adjudication_reviews ?? []) !==
        draft.parentEvidence ||
      !reviewDrafts().some((d) => d.key === draft.key)
    )
      throw new Error(
        "Draft expired or task changed. Open a new task; old edits were not applied.",
      );
    openTask(fresh, true);
  }
  if (task)
    return (
      <>
        <p role="alert">{error}</p>
        <Judge
          key={task.id + task.sha256 + String(!!task.adjudication_reviews)}
          restore={restoreDraft}
          task={task}
          busy={busy}
          close={() => {
            setTask(null);
            setDraftRevision((n) => n + 1);
          }}
          submit={(body) =>
            void run(async (signal) => {
              await send("/reviews", body, signal);
              if (!signal.aborted) {
                dropReviewDraft(task);
                setTask(null);
                setMessage(
                  "Review saved. Evidence remains ineligible for model ranking.",
                );
                setEpoch((n) => n + 1);
              }
            })
          }
        />
      </>
    );
  return (
    <section className="benchmark-review" aria-label="Evaluation and review">
      <h2>{compareOnly ? "Compare campaigns" : "Evaluation and review"}</h2>
      <p>
        Human judging with explicit evidence. Synthetic fixtures cannot
        establish model quality. Automated judges are not qualified.
      </p>
      {!!drafts.length && (
        <aside aria-label="Review drafts">
          <h3>Review drafts in this tab</h3>
          <p>
            The ten most recent task drafts are retained for 30 minutes while
            this tab remains open. Sources are checked before resuming. Reload
            or workspace change discards drafts.
          </p>
          {drafts.map((d) => (
            <p key={d.key}>
              <button
                disabled={busy || blocked.current}
                onClick={() => void run((signal) => resumeDraft(d, signal))}
              >
                Resume {d.parents.length ? "adjudication" : "review"}{" "}
                {d.id.slice(0, 8)}
              </button>{" "}
              <button
                disabled={busy}
                onClick={() => {
                  dropReviewDraft(d);
                  setDraftRevision((n) => n + 1);
                }}
              >
                Discard draft {d.id.slice(0, 8)}
              </button>
            </p>
          ))}
        </aside>
      )}
      {!!data?.unavailable_details.length && (
        <details>
          <summary>
            Unavailable artifacts ({data.unavailable_details.length})
          </summary>
          {data.unavailable_details.map((v, i) => (
            <p key={i}>
              {label(v.kind)} {v.id?.slice(0, 8) ?? "Unknown"}: {v.reason}
            </p>
          ))}
        </details>
      )}
      <div className="benchmark-actions">
        {(compareOnly
          ? []
          : ["prepare", "references", "queue", "results", "compare"]
        ).map((s) => (
          <button
            key={s}
            aria-pressed={section === s}
            onClick={() => {
              setSection(s);
              setError("");
            }}
            disabled={busy}
          >
            {label(s)}
          </button>
        ))}
        <button
          disabled={busy}
          onClick={() => {
            invalidateDetails();
            setData(null);
            setEpoch((n) => n + 1);
          }}
        >
          Refresh review data
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {!data && <p>Loading evaluation evidence…</p>}
      {!!data?.unavailable && (
        <p>
          {data.unavailable} artifacts unavailable or invalidated by source
          changes.
        </p>
      )}
      {data && section === "prepare" && (
        <>
          <div className="benchmark-filters">
            <label>
              Campaign
              <select
                value={campaign?.id ?? ""}
                disabled={busy}
                onChange={(e) => {
                  setPreview(null);
                  setTrial("");
                  setCampaign(null);
                  if (e.target.value)
                    void run(async (signal) => {
                      const d = await benchmarkApi<Campaign>(
                        `/campaigns/${e.target.value}`,
                        { signal },
                      );
                      if (!signal.aborted) setCampaign(d);
                    });
                }}
              >
                <option value="">Choose campaign</option>
                {data.campaigns.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.id.slice(0, 12)} · {c.status}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Sealed response
              <select
                value={trial}
                onChange={(e) => {
                  setTrial(e.target.value);
                  setPreview(null);
                }}
              >
                <option value="">Choose response</option>
                {campaign?.trials
                  ?.filter((t) => t.status === "completed")
                  .map((t) => (
                    <option key={t.id} value={t.id}>
                      {label(t.exercise)} · {t.condition} · repetition{" "}
                      {t.repetition} · {t.id.slice(0, 8)}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Reference revision
              <select
                value={reference}
                onChange={(e) => {
                  setReference(e.target.value);
                  setPreview(null);
                }}
              >
                <option value="">
                  Default / no curated reference (no semantic gold)
                </option>
                {data.references.map((r) => (
                  <option value={r.id} key={r.id}>
                    {r.item_id} · {r.author} · {r.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            <button
              disabled={!trial || busy}
              onClick={() =>
                void run(async (signal) => {
                  const p = await send<Preview>(
                    "/evaluations/preview",
                    selection,
                    signal,
                  );
                  if (!signal.aborted) setPreview(p);
                })
              }
            >
              Preview evaluation
            </button>
          </div>
          {preview && (
            <>
              <h3>Diagnostics</h3>
              <dl className="benchmark-statuses">
                {Object.entries(preview.plan.diagnostics).map(([k, v]) => (
                  <div key={k}>
                    <dt>{label(k)}</dt>
                    <dd>{v === null ? "Not assessed" : String(v)}</dd>
                  </div>
                ))}
              </dl>
              <p>{preview.plan.eligibility_reasons.map(label).join(" · ")}</p>
              <button
                disabled={busy}
                onClick={() =>
                  void run(async (signal) => {
                    await send(
                      "/evaluations",
                      {
                        ...selection,
                        expected: preview.sha256,
                        idempotency_key: uid(),
                      },
                      signal,
                    );
                    if (!signal.aborted) {
                      setPreview(null);
                      setMessage(
                        "Evaluation frozen. An independent reviewer can open its blind task in Queue.",
                      );
                      setEpoch((n) => n + 1);
                    }
                  })
                }
              >
                Freeze evaluation
              </button>
            </>
          )}
        </>
      )}
      {data && section === "references" && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(async (signal) => {
              await send(
                "/reference-annotations",
                {
                  item_id: itemId,
                  author,
                  assertions: Object.entries(assertions)
                    .filter(([, text]) => text.trim())
                    .map(([criterion, text]) => ({
                      id: criterion,
                      criterion,
                      text,
                      clip_id: clipId,
                      basis,
                      source,
                    })),
                  parents,
                  adjudication,
                  idempotency_key: uid(),
                },
                signal,
              );
              if (!signal.aborted) {
                setMessage(
                  "Reference annotation saved as fixture evidence; semantic gold remains unavailable.",
                );
                setEpoch((n) => n + 1);
              }
            });
          }}
        >
          <h3>Reference annotation</h3>
          <details>
            <summary>Inspect retained annotations</summary>
            {data.references.map((r) => (
              <button
                type="button"
                disabled={busy}
                key={r.id}
                onClick={() =>
                  void run(async (signal) => {
                    const v = await benchmarkApi<
                      NonNullable<typeof referenceDetail>
                    >(`/reference-annotations/${r.id}`, { signal });
                    if (!signal.aborted) setReferenceDetail(v);
                  })
                }
              >
                {r.item_id} · {r.author} · {r.id.slice(0, 8)}
              </button>
            ))}
            {referenceDetail && (
              <div>
                <h4>{referenceDetail.body.author}</h4>
                {referenceDetail.body.assertions.map((a, i) => (
                  <p key={i}>
                    <strong>{label(a.criterion)}</strong>
                    <br />
                    {a.text}
                    <small>{a.source}</small>
                  </p>
                ))}
              </div>
            )}
          </details>
          <p>
            Record evidence independently of subject responses. Adjudication
            requires two independent annotations, or three for Acousmatic
            Contract, and a different curator.
          </p>
          <div className="benchmark-filters">
            <label>
              Item
              <select
                required
                value={itemId}
                onChange={(e) => {
                  setItemId(e.target.value);
                  setClipId("");
                  setAssertions({});
                  setParents([]);
                }}
              >
                <option value="">Choose item</option>
                {data.items.map((i) => (
                  <option key={i.id} value={i.id}>
                    {i.id} · {label(i.exercise)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Clip
              <select
                required
                value={clipId}
                onChange={(e) => {
                  setClipId(e.target.value);
                  setAssertions({});
                }}
              >
                <option value="">Choose clip</option>
                {item?.asset_ids.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
            <label>
              Curator
              <input
                required
                maxLength={100}
                value={author}
                onChange={(e) => setAuthor(e.target.value)}
              />
            </label>
            <label>
              Evidence basis
              <select value={basis} onChange={(e) => setBasis(e.target.value)}>
                {[
                  "human_report",
                  "measurement",
                  "source_record",
                  "synthetic_generator",
                ].map((s) => (
                  <option key={s} value={s}>
                    {label(s)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {itemId && clipId && data.corpus_sha256 && (
            <Audition
              path={`/audio/references/${encodeURIComponent(itemId)}/${encodeURIComponent(clipId)}?expected=${data.corpus_sha256}`}
            />
          )}
          <label>
            Source citation or measurement provenance
            <textarea
              required
              maxLength={2000}
              value={source}
              onChange={(e) => setSource(e.target.value)}
            />
          </label>
          {rules &&
            Object.entries(rules.criteria).map(([key, r]) => (
              <label key={key}>
                {label(key)}
                <small>
                  {r.reference_requirement}; leave empty if unavailable.
                </small>
                <textarea
                  maxLength={2000}
                  value={assertions[key] ?? ""}
                  onChange={(e) =>
                    setAssertions({ ...assertions, [key]: e.target.value })
                  }
                />
              </label>
            ))}
          <details>
            <summary>Adjudicate independent annotations</summary>
            {data.references
              .filter((r) => r.item_id === itemId && !r.parents?.length)
              .map((r) => (
                <label key={r.id} className="benchmark-choice">
                  <input
                    type="checkbox"
                    checked={parents.includes(r.id)}
                    onChange={(e) =>
                      setParents(
                        e.target.checked
                          ? [...parents, r.id]
                          : parents.filter((p) => p !== r.id),
                      )
                    }
                  />
                  {r.author} · {r.id.slice(0, 8)}
                </label>
              ))}
            <label>
              Adjudication rationale
              <textarea
                maxLength={2000}
                value={adjudication}
                onChange={(e) => setAdjudication(e.target.value)}
              />
            </label>
          </details>
          <button
            disabled={
              busy ||
              !clipId ||
              !Object.values(assertions).some((t) => t.trim())
            }
          >
            Save reference annotation
          </button>
        </form>
      )}
      {data && section === "queue" && (
        <>
          <h3>Blind task queue</h3>
          <p>
            Open a task only if you have not prepared it or seen its model
            identity. Task projection omits campaign metadata and prior scores.
          </p>
          {!data.evaluations.length && <p>No frozen evaluations.</p>}
          {data.evaluations.map((e) => (
            <p key={e.id}>
              <button
                disabled={busy}
                onClick={() =>
                  void run(async (signal) => {
                    const t = await benchmarkApi<Task>(
                      `/evaluations/${e.id}/task`,
                      { signal },
                    );
                    if (!signal.aborted) openTask(t);
                  })
                }
              >
                Open task {e.id.slice(0, 8)}
              </button>
            </p>
          ))}
        </>
      )}
      {data && section === "results" && (
        <>
          <h3>Review agreement</h3>
          <label>
            Evaluation
            <select
              value={evaluationId}
              onChange={(e) => {
                setReviewDetail(null);
                setEvaluationId(e.target.value);
                setReviewIds([]);
                setResolution(null);
              }}
            >
              <option value="">Choose evaluation</option>
              {data.evaluations.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.id} · {e.evidence_class ?? "fixture"}
                </option>
              ))}
            </select>
          </label>
          {data.reviews
            .filter((r) => r.evaluation_id === evaluationId)
            .map((r) => (
              <label key={r.id} className="benchmark-choice">
                <input
                  type="checkbox"
                  checked={reviewIds.includes(r.id)}
                  onChange={(e) => {
                    setResolution(null);
                    setReviewIds(
                      e.target.checked
                        ? [...reviewIds, r.id]
                        : reviewIds.filter((v) => v !== r.id),
                    );
                  }}
                />
                {r.reviewer} ·{" "}
                {r.parents?.length ? "adjudication" : "independent"} ·{" "}
                {number(r.result?.score ?? null)} · assessed{" "}
                {r.result?.assessed_weight ?? 0}%
              </label>
            ))}
          <details>
            <summary>Inspect saved review evidence (reveals scores)</summary>
            <p>
              Use after independent judging. These details include author,
              grades, penalties, claims and adjudication provenance.
            </p>
            {data.reviews
              .filter((r) => r.evaluation_id === evaluationId)
              .map((r) => (
                <button
                  key={r.id}
                  disabled={busy}
                  onClick={() =>
                    void run(async (signal) => {
                      setReviewDetail(null);
                      const value = await benchmarkApi(`/reviews/${r.id}`, {
                        signal,
                      });
                      if (!signal.aborted) setReviewDetail(value);
                    })
                  }
                >
                  Inspect review {r.id.slice(0, 8)}
                </button>
              ))}
            {reviewDetail !== null && (
              <pre aria-label="Saved review evidence">
                {JSON.stringify(reviewDetail, null, 2)}
              </pre>
            )}
          </details>
          <button
            disabled={busy || !evaluationId || reviewIds.length > 2}
            onClick={() =>
              void run(async (signal) => {
                const r = await send<Resolution>(
                  `/evaluations/${evaluationId}/resolve`,
                  { evaluation_id: evaluationId, review_ids: reviewIds },
                  signal,
                );
                if (!signal.aborted) setResolution(r);
              })
            }
          >
            Check agreement
          </button>
          <button
            disabled={busy || reviewIds.length !== 2}
            onClick={() =>
              void run(async (signal) => {
                const t = await send<Task>(
                  `/evaluations/${evaluationId}/adjudication-preview`,
                  { evaluation_id: evaluationId, review_ids: reviewIds },
                  signal,
                );
                if (!signal.aborted) openTask(t);
              })
            }
          >
            Open adjudication
          </button>
          {resolution && (
            <p>
              {label(resolution.status)} · {number(resolution.score)} · assessed{" "}
              {resolution.result?.assessed_weight ?? 0}% ·{" "}
              {data.evaluations.find((e) => e.id === evaluationId)
                ?.evidence_class ?? "fixture"}
              ; no model rank
            </p>
          )}
          {resolution?.result?.components && (
            <p>
              {Object.entries(resolution.result.components)
                .map(([k, v]) => `${label(k)}: ${number(v)}`)
                .join(" · ")}{" "}
              · ACI: {number(resolution.result.aci ?? null)}
            </p>
          )}
          <p>
            A single review remains provisional. Disagreement requires an
            additive review by a third adjudicator.
          </p>
        </>
      )}
      {data && section === "compare" && (
        <>
          <h3>Paired comparison</h3>
          <p>
            Canonical items only. Acousmatic clips stay within their matched
            set. Fart uses the same campaign’s Direct Raw deployment. Select two
            agreeing reviews or one adjudication for each response.
          </p>
          <div className="benchmark-filters">
            {(
              [
                ["A", compareA, setCompareA],
                ["B", compareB, setCompareB],
              ] as const
            ).map(([name, value, set]) => (
              <label key={name}>
                Campaign {name}
                <select
                  value={value}
                  onChange={(e) => {
                    set(e.target.value);
                    setChoices({});
                    setComparison(null);
                  }}
                >
                  <option value="">Choose campaign</option>
                  {data.campaigns
                    .filter(
                      (c) =>
                        (!c.configuration?.suite ||
                          c.configuration.suite === "builtin") &&
                        ["complete", "partial", "failed", "cancelled"].includes(
                          c.status,
                        ),
                    )
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.id.slice(0, 12)} · {c.status}
                      </option>
                    ))}
                </select>
              </label>
            ))}
            <label>
              Primary condition
              <select
                value={condition}
                onChange={(e) => {
                  setCondition(e.target.value);
                  setComparison(null);
                }}
              >
                <option>native</option>
                <option>guided</option>
                <option>instrumented</option>
              </select>
            </label>
          </div>
          <CohortMatrix a={compareA} b={compareB} />
          {data.evaluations
            .filter(
              (e) =>
                e.selection?.campaign_id &&
                [compareA, compareB].includes(e.selection.campaign_id),
            )
            .map((e) => (
              <fieldset key={e.id}>
                <legend>Evaluation {e.id.slice(0, 8)}</legend>
                <p>
                  Campaign {e.selection?.campaign_id?.slice(0, 12)} · response{" "}
                  {e.selection?.trial_id?.slice(0, 8)}
                </p>
                {data.reviews
                  .filter((r) => r.evaluation_id === e.id)
                  .map((r) => (
                    <label key={r.id} className="benchmark-choice">
                      <input
                        type="checkbox"
                        checked={(choices[e.id] ?? []).includes(r.id)}
                        onChange={(event) => {
                          setComparison(null);
                          setChoices({
                            ...choices,
                            [e.id]: event.target.checked
                              ? [...(choices[e.id] ?? []), r.id]
                              : (choices[e.id] ?? []).filter((v) => v !== r.id),
                          });
                        }}
                      />
                      {r.reviewer} · {number(r.result?.score ?? null)}
                    </label>
                  ))}
              </fieldset>
            ))}
          <button
            disabled={busy || !compareA || !compareB || compareA === compareB}
            onClick={() =>
              void run(async (signal) => {
                const r = await send<ComparisonResult>(
                  "/comparisons",
                  {
                    campaign_a: compareA,
                    campaign_b: compareB,
                    condition,
                    choices: Object.entries(choices)
                      .filter(([, ids]) => ids.length)
                      .map(([evaluation_id, review_ids]) => ({
                        evaluation_id,
                        review_ids,
                      })),
                    seed: 0,
                    idempotency_key: uid(),
                  },
                  signal,
                );
                if (!signal.aborted) {
                  setComparison(r);
                  setEpoch((n) => n + 1);
                }
              })
            }
          >
            Freeze paired comparison
          </button>
          {comparison && (
            <Comparison key={comparison.id ?? "preview"} value={comparison} />
          )}
          {data.comparisons.length > 0 && (
            <details>
              <summary>Saved comparisons</summary>
              {data.comparisons.map((c) => (
                <p key={c.id}>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void run(async (signal) => {
                        const r = await benchmarkApi<ComparisonResult>(
                          `/comparisons/${c.id}`,
                          { signal },
                        );
                        if (!signal.aborted) setComparison(r);
                      })
                    }
                  >
                    Open comparison {c.id.slice(0, 8)}
                  </button>
                </p>
              ))}
            </details>
          )}
        </>
      )}
    </section>
  );
}
