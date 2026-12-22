import { Operation } from "./HarnessHistory";
import { openStackSection } from "./stackSections";
import { CircuitPath } from "./CircuitPanel";
import { useEffect, useState } from "react";
import { reasoningApi } from "./ReasoningPanel";
import { usePageVisible } from "./useKhipuFeed";
import {
  AttentionControls,
  BudgetSummary,
  defaultAttention,
  defaultBoundaries,
} from "./AttentionControls";
import { StatusChip } from "./ui";
export type ReasoningChain = {
  direct_settings?: unknown;
  direct_inquiries?: { operation: string; effective_model: string }[];
  id: string;
  status: string;
  origin: string;
  created_at: string;
  record_id: string;
  record_ids: string[];
  error?: string;
  decisions: any[];
  moves: any[];
  processing_review?: {
    description: string;
    source_key: string;
    sha256: string;
    operation: string;
    seconds: number;
    start: number;
    model: string;
    revision: string;
    count: number;
  };
  settings?: any;
  source?: any;
  parent_id?: string;
  budget?: any;
  comparisons?: any[];
  interventions?: any[];
  landmarks?: any[];
  stopping_reason?: string;
  /** T6/T9: which bounded evidence selection the decisions saw. */
  evidence_bundle?: { ref: string; sha256: string; items: number };
  parent_source?: { kind: string; ref: string; route_preset: string };
  generated_review_ids?: string[];
  comparison_manifest?: {
    contract: string;
    initial_record_id: string;
    source_sha256: string;
    source_interval: { start_seconds: number; seconds: number };
    passes: Array<{
      contract: string;
      step_id: string;
      perception_category?: string;
      requested?: any;
      actual?: any;
      actual_models?: Array<{ model_id: string; provider_id?: string } | null>;
      route: string;
      modality: string;
      context_policy: string;
      context_record_refs: string[];
      status: string;
      record_ref: string;
      latency_ms?: number;
      estimated_cost_usd?: number;
    }>;
    synthesis?: any;
  };
  synthesis_report?: any;
};
const live = (status: string) => ["running", "paused"].includes(status);
export function ReasoningPath({
  chain,
  cached = false,
  onOpenRecord,
}: {
  chain: ReasoningChain;
  cached?: boolean;
  onOpenRecord?: (id: string) => void;
}) {
  const [direction, setDirection] = useState(
    chain.settings?.attention || defaultAttention,
  );
  const [notice, setNotice] = useState("");
  const [problem, setProblem] = useState("");
  const [pending, setPending] = useState(false);
  const [synthesisReport, setSynthesisReport] = useState<any>(
    chain.synthesis_report || chain.comparison_manifest?.synthesis || null,
  );
  const [synthesizing, setSynthesizing] = useState(false);

  async function triggerSynthesis() {
    setSynthesizing(true);
    setProblem("");
    try {
      const res = await reasoningApi(`chains/${chain.id}/synthesize`, {
        method: "POST",
      });
      setSynthesisReport(res);
      setNotice("Comparative listening report synthesized successfully.");
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setSynthesizing(false);
    }
  }
  async function intervene(action: string) {
    setPending(true);
    setProblem("");
    try {
      const v = await reasoningApi("chains/" + chain.id + "/intervene", {
        body: {
          action,
          ...(["redirect", "fork"].includes(action)
            ? { attention: direction }
            : {}),
        },
      });
      setNotice(
        action === "fork"
          ? `Fork ${v.id} prepared. Select it in History and resume to start.`
          : action === "landmark"
            ? "Memory landmark preserved with its record digest."
            : `${action} requested for the next action boundary.`,
      );
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setPending(false);
    }
  }
  const record = (id: string) =>
    onOpenRecord ? (
      <button
        className="link-button mono break"
        onClick={() => onOpenRecord(id)}
      >
        {id}
      </button>
    ) : (
      <span className="mono break">{id}</span>
    );
  return (
    <article className="reasoning-path">
      <p>
        <StatusChip active={live(chain.status)}>{chain.status}</StatusChip>{" "}
        {chain.origin} · {chain.record_ids.length} listening record
        {chain.record_ids.length === 1 ? "" : "s"}
        {chain.budget &&
          ` · ${chain.budget.operations_used}/${chain.budget.limits.max_operations} operations · ${chain.budget.elapsed_seconds}s`}
      </p>
      {chain.direct_inquiries?.map((item) => (
        <Operation
          key={item.operation}
          operation={item.operation}
          label={"Inquiry · " + item.effective_model}
        />
      ))}
      {chain.decisions?.map(
        (d) =>
          d.direct?.operation && (
            <Operation
              key={d.direct.operation}
              operation={d.direct.operation}
              label={"Decision · " + d.direct.effective_model}
            />
          ),
      )}
      {chain.parent_id && (
        <small className="source-detail">
          Parent execution:{" "}
          <span className="mono break">{chain.parent_id}</span>
        </small>
      )}
      {chain.stopping_reason && <p>{chain.stopping_reason}</p>}
      {chain.error && <p role="status">{chain.error}</p>}
      {((chain.comparison_manifest?.passes?.length || 0) > 0 ||
        (chain.comparisons?.length || 0) > 0) && (
        <section
          className="comparison-register"
          aria-label="Comparative listening manifest"
        >
          <div className="section-heading">
            <h4>Comparative listening</h4>
            <small className="source-detail">
              Contradictions & omissions retained · No majority-vote truth label
            </small>
          </div>

          {chain.comparison_manifest?.passes && (
            <div className="manifest-passes-grid">
              {(
                [
                  "native_model",
                  "akouo_guided",
                  "specialist_transcription",
                ] as const
              ).map((cat) => {
                const catPasses = chain.comparison_manifest!.passes.filter(
                  (p) => (p.perception_category || "native_model") === cat,
                );
                if (catPasses.length === 0) return null;
                const catLabel =
                  cat === "native_model"
                    ? "Native-model perception"
                    : cat === "akouo_guided"
                      ? "AKOÚŌ-guided perception"
                      : "Specialist transcription";
                return (
                  <div key={cat} className="manifest-category-group">
                    <strong className="category-title">{catLabel}</strong>
                    {catPasses.map((p, idx) => (
                      <div key={idx} className="manifest-pass-card">
                        <div className="pass-header">
                          <span className="mono">Pass {p.step_id}</span>
                          <span className="badge">
                            {p.route} / {p.modality}
                          </span>
                          <span
                            className={`policy-badge policy-${p.context_policy}`}
                          >
                            {p.context_policy}
                          </span>
                        </div>
                        <p className="pass-model">
                          {p.actual_models?.length ? (
                            p.actual_models.map((model, i) => (
                              <span key={i}>
                                {i > 0 && " · "}
                                <strong>
                                  {model?.model_id?.split("/").pop() ||
                                    "Model unconfirmed"}
                                </strong>
                                {model?.provider_id &&
                                  " (" + model.provider_id + ")"}
                              </span>
                            ))
                          ) : p.actual?.model_id ? (
                            <strong>
                              {p.actual.model_id}
                              {p.actual.provider_id &&
                                " (" + p.actual.provider_id + ")"}
                            </strong>
                          ) : (
                            <>
                              Model unconfirmed
                              {p.requested?.model_id &&
                                " · requested " + p.requested.model_id}
                            </>
                          )}
                        </p>
                        <p className="mono break">
                          Record: {record(p.record_ref)}
                        </p>
                        {p.context_record_refs?.length > 0 && (
                          <small className="source-detail">
                            Context refs: {p.context_record_refs.join(", ")}
                          </small>
                        )}
                        <div className="pass-meta">
                          {p.latency_ms && <small>{p.latency_ms}ms</small>}
                          {p.estimated_cost_usd !== undefined && (
                            <small>${p.estimated_cost_usd.toFixed(4)}</small>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          )}

          {!chain.comparison_manifest?.passes &&
            chain.comparisons!.map((c, i) => (
              <div key={i}>
                <p>
                  <strong>{c.modality}</strong> ·{" "}
                  {c.model_id || "model not recorded"}
                </p>
                <p className="mono break">
                  {record(c.from_record_id)} → {record(c.record_id)}
                </p>
                <p>{c.reason}</p>
                <small>{c.basis}</small>
              </div>
            ))}

          <div className="synthesis-action-bar">
            <button
              type="button"
              className="button-secondary"
              disabled={synthesizing}
              onClick={triggerSynthesis}
            >
              {synthesizing
                ? "Synthesizing..."
                : "Synthesize comparison report"}
            </button>
            <small className="source-detail">
              Reasoning over reports — does not mutate underlying listening
              records
            </small>
          </div>

          {synthesisReport && (
            <div
              className="synthesis-report-container"
              role="region"
              aria-label="Synthesis report"
            >
              <div className="section-heading">
                <h5>Synthesis report</h5>
                <small className="badge">Reasoning over reports</small>
              </div>
              <div className="synthesis-summary">
                <p>{synthesisReport.summary}</p>
              </div>
              {synthesisReport.accounts?.map(
                (account: {
                  step_id: string;
                  record_ref: string;
                  summary: string | null;
                  status: string;
                }) => (
                  <div key={account.step_id} className="synthesis-block">
                    <strong>
                      {account.step_id} · {account.record_ref}
                    </strong>
                    <p>
                      {account.summary || "Account withheld or unavailable"}
                    </p>
                  </div>
                ),
              )}
              {synthesisReport.agreements?.length > 0 && (
                <div className="synthesis-block">
                  <strong>Agreements</strong>
                  <ul>
                    {synthesisReport.agreements.map((a: string, i: number) => (
                      <li key={i}>{a}</li>
                    ))}
                  </ul>
                </div>
              )}
              {synthesisReport.disagreements?.length > 0 && (
                <div className="synthesis-block">
                  <strong>Disagreements & variance (preserved)</strong>
                  <ul>
                    {synthesisReport.disagreements.map(
                      (d: string, i: number) => (
                        <li key={i}>{d}</li>
                      ),
                    )}
                  </ul>
                </div>
              )}
              {synthesisReport.omissions?.length > 0 && (
                <div className="synthesis-block">
                  <strong>Selective omissions</strong>
                  <ul>
                    {synthesisReport.omissions.map((o: string, i: number) => (
                      <li key={i}>{o}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </section>
      )}
      {(chain as { circuit?: unknown }).circuit ? (
        <CircuitPath chainId={chain.id} />
      ) : null}
      {chain.moves
        .filter((m) => !m.decision_id)
        .map((m, i) => (
          <p key={i}>
            Re-listening · {m.source?.route_preset} · {m.status} ·{" "}
            {m.record_id && record(m.record_id)}
          </p>
        ))}
      {chain.processing_review && (
        <section>
          <h4>Processing suggestion</h4>
          <p>{chain.processing_review.description}</p>
          <button
            type="button"
            onClick={() => {
              const r = chain.processing_review!;
              openStackSection(
                "analysis",
                "?" +
                  new URLSearchParams({
                    asset: "library:" + r.source_key,
                    expected: r.sha256,
                    operation: r.operation,
                    model: r.model,
                    revision: r.revision,
                    start: String(r.start),
                    seconds: String(r.seconds),
                    count: String(r.count),
                  }),
              );
            }}
          >
            Review in Analysis
          </button>
        </section>
      )}
      <h4>Attention events</h4>
      {chain.evidence_bundle && (
        <small className="source-detail">
          Evidence bundle {chain.evidence_bundle.ref} ·{" "}
          {chain.evidence_bundle.items} attributed items · sha256{" "}
          <span className="mono break">{chain.evidence_bundle.sha256}</span>
        </small>
      )}
      <ol className="reasoning-path-steps">
        {chain.decisions.map((d) => (
          <li key={d.id}>
            <div className="section-heading">
              <strong>{d.decision?.summary || d.error || d.status}</strong>
              <small>
                {d.provider_id} · {d.model_id || "no model"}
              </small>
            </div>
            <p>{record(d.record_id)}</p>
            <RoutingFacts decision={d} />
            {d.attention && (
              <small className="source-detail">
                Attention:{" "}
                {Object.entries(d.attention)
                  .filter(([, on]) => on)
                  .map(([key]) => key.replaceAll("_", " "))
                  .join(" · ") || "open"}
              </small>
            )}
            {d.compared_records?.length > 0 && (
              <small className="source-detail">
                Compared with{" "}
                {d.compared_records.map((r: any) => r.record_id).join(" · ")}
              </small>
            )}
            {d.decision?.findings?.length > 0 && (
              <ul>
                {d.decision.findings.map((f: any, i: number) => (
                  <li key={i}>
                    <strong>{f.kind}</strong> — {f.text}
                    <small className="mono break">
                      Evidence: {f.evidence_refs?.join(" · ")}
                    </small>
                  </li>
                ))}
              </ul>
            )}
            {d.decision?.next_move && (
              <p>
                <strong>Next move: {d.decision.next_move.action}</strong> ·{" "}
                {d.decision.next_move.reason}
              </p>
            )}
            {d.blockers?.map((v: string, i: number) => (
              <small className="source-detail" key={i}>
                {v}
              </small>
            ))}
            {chain.moves
              .filter((m) => m.decision_id === d.id)
              .map((m, i) => (
                <div className="reasoning-move" key={i}>
                  <p>
                    {m.action} · {m.status}
                    {m.detail ? " · " + m.detail : ""}
                  </p>
                  {m.record_id && <p>→ {record(m.record_id)}</p>}
                  {m.sounds?.map((s: any) => (
                    <audio
                      key={s.key}
                      controls
                      preload="none"
                      src={"/api/owner/generation/audio/" + s.key}
                    />
                  ))}
                </div>
              ))}
            <details>
              <summary>Evidence and decision receipt</summary>
              <pre>{JSON.stringify(d, null, 2)}</pre>
            </details>
          </li>
        ))}
      </ol>
      {!chain.decisions.length && (
        <p className="source-detail">
          {live(chain.status)
            ? "Waiting for the next attention event."
            : "No LLM attention event was requested or retained for this path."}
        </p>
      )}
      {!!chain.landmarks?.length && (
        <section>
          <h4>Memory landmarks</h4>
          {chain.landmarks.map((l) => (
            <p key={l.id}>
              {record(l.record_id)}
              <small className="mono break">SHA-256 {l.record_sha256}</small>
            </p>
          ))}
        </section>
      )}
      {!cached && (
        <details>
          <summary>Intervene in this attention path</summary>
          <AttentionControls value={direction} onChange={setDirection} />
          <div className="control-actions">
            {live(chain.status) && (
              <>
                <button
                  disabled={pending}
                  onClick={() =>
                    intervene(chain.status === "paused" ? "resume" : "pause")
                  }
                >
                  {chain.status === "paused" ? "Resume" : "Pause"}
                </button>
                <button
                  disabled={pending}
                  onClick={() => intervene("redirect")}
                >
                  Redirect attention
                </button>
              </>
            )}
            {chain.status === "ready" && (
              <>
                <BudgetSummary
                  limits={chain.settings?.boundaries || defaultBoundaries}
                  cycles={chain.settings?.rules?.max_steps || 3}
                  generate={chain.settings?.rules?.generate || false}
                />
                <button disabled={pending} onClick={() => intervene("resume")}>
                  Start fork
                </button>
              </>
            )}
            <button
              disabled={pending || !!chain.direct_settings}
              title={
                chain.direct_settings
                  ? "Start a fresh authorized run for direct models"
                  : undefined
              }
              onClick={() => intervene("fork")}
            >
              Fork path
            </button>
            <button disabled={pending} onClick={() => intervene("landmark")}>
              Preserve memory landmark
            </button>
            {live(chain.status) && (
              <button
                disabled={pending}
                onClick={() =>
                  void reasoningApi("chains/" + chain.id + "/stop", {
                    body: {},
                  }).catch((e) => setProblem((e as Error).message))
                }
              >
                Stop after current action
              </button>
            )}
          </div>
          {notice && <p role="status">{notice}</p>}
          {problem && <p role="alert">{problem}</p>}
        </details>
      )}
      {!!chain.interventions?.length && (
        <details>
          <summary>Operator interventions</summary>
          <pre>{JSON.stringify(chain.interventions, null, 2)}</pre>
        </details>
      )}
      <details>
        <summary>Path configuration</summary>
        {!cached && (
          <p>
            <a
              href={"/api/owner/reasoning/chains/" + chain.id}
              target="_blank"
              rel="noreferrer"
            >
              Full retained evidence and path (JSON) ↗
            </a>
          </p>
        )}
        <pre>
          {JSON.stringify(
            {
              id: chain.id,
              settings: chain.settings,
              record_ids: chain.record_ids,
            },
            null,
            2,
          )}
        </pre>
      </details>
    </article>
  );
}
export function ReasoningHistory({
  onOpenRecord,
}: {
  onOpenRecord: (id: string) => void;
}) {
  const visible = usePageVisible();
  const [chains, setChains] = useState<ReasoningChain[]>([]),
    [selected, setSelected] = useState(""),
    [detail, setDetail] = useState<ReasoningChain | null>(null),
    [page, setPage] = useState(0),
    [hasMore, setHasMore] = useState(false),
    [error, setError] = useState("");
  const record = new URLSearchParams(location.search).get("record");
  useEffect(() => {
    if (!visible) return;
    const c = new AbortController();
    const params = new URLSearchParams({
      limit: "25",
      offset: String(page * 25),
    });
    if (record) params.set("record", record);
    reasoningApi("chains?" + params, { signal: c.signal })
      .then((value) => {
        if (!c.signal.aborted) {
          setChains(value.chains);
          setHasMore(value.has_more);
          setError("");
        }
      })
      .catch((reason) => !c.signal.aborted && setError(reason.message));
    return () => c.abort();
  }, [visible, page, record]);
  const summary = chains.find((chain) => chain.id === selected) || chains[0];
  useEffect(() => {
    if (!visible || !summary) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const value = await reasoningApi(
          "chains/" + encodeURIComponent(summary.id),
          {
            signal: controller.signal,
          },
        );
        if (!controller.signal.aborted) {
          setDetail(value);
          setError("");
          if (live(value.status)) timer = setTimeout(read, 5000);
        }
      } catch (reason) {
        if (!controller.signal.aborted) {
          setDetail(null);
          setError((reason as Error).message);
        }
      }
    }
    setDetail(null);
    void read();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [summary?.id, visible]);
  return (
    <section
      className="history-stage"
      id="reasoning-paths"
      aria-labelledby="reasoning-paths-title"
    >
      <div className="section-heading">
        <h2 id="reasoning-paths-title">Attention paths</h2>
        {chains.length > 0 && (
          <label>
            Listening path
            <select
              value={summary?.id || ""}
              onChange={(e) => setSelected(e.target.value)}
            >
              {chains.map((c) => (
                <option key={c.id} value={c.id}>
                  {new Date(c.created_at).toLocaleString()} · {c.origin} ·{" "}
                  {c.status}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
      <div className="control-actions">
        <button
          disabled={!page}
          onClick={() => {
            setPage((value) => value - 1);
            setSelected("");
          }}
        >
          Previous paths
        </button>
        <span>Page {page + 1}</span>
        <button
          disabled={!hasMore}
          onClick={() => {
            setPage((value) => value + 1);
            setSelected("");
          }}
        >
          Next paths
        </button>
      </div>
      {detail ? (
        <ReasoningPath chain={detail} onOpenRecord={onOpenRecord} />
      ) : summary ? (
        <p role="status">Reading the selected attention path…</p>
      ) : (
        <p className="source-detail">
          No situated listening paths{record ? " for this record" : ""} yet.
          Each re-listening creates a new record and preserves its source link.
        </p>
      )}
    </section>
  );
}

/** T9: the routing facts one decision can state about itself — and nothing it
 * cannot. A rules-based decision names its rubric; a model decision names its
 * provider/model and its distribution when the provider produced one. No
 * free-text rationale is invented for a typed provider, and no hidden
 * perception trace is shown: attributed reasoning answers live in their own
 * receipts and stay separately inspectable. */
function RoutingFacts({ decision }: { decision: any }) {
  const facts: string[] = [];
  if (decision.basis) facts.push(`basis: ${decision.basis}`);
  if (decision.routing_basis) facts.push(`router: ${decision.routing_basis}`);
  if (decision.proposal?.actual_model)
    facts.push(`answered by ${decision.proposal.actual_model}`);
  if (decision.evidence_ref) facts.push(`evidence ${decision.evidence_ref}`);
  if (decision.fallback)
    facts.push(`fallback ${decision.fallback.from} → ${decision.fallback.to}`);
  if (!facts.length) return null;
  return (
    <small className="source-detail">
      {facts.join(" · ")}
      {decision.probabilities && (
        <span className="mono break">
          {" "}
          · distribution{" "}
          {Object.entries(decision.probabilities)
            .map(([key, value]) => `${key} ${Number(value).toFixed(2)}`)
            .join(", ")}
        </span>
      )}
    </small>
  );
}
