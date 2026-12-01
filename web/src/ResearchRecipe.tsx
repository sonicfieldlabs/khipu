import type { ResearchRecord } from "./researchContext";

export type RecipeDraft = {
  mode: "manual" | "selected_context_return" | "local_relisten_return";
  seconds: number;
  publicCalls: number;
  providerCalls: number;
  retainedKiB: number;
  outputTokens: number;
  queries: string;
  leadSlug: string;
  acousticEvent: string;
  acousticModel: string;
  acousticQuestion: string;
  start: number;
  end: number;
};
export const emptyRecipe = (): RecipeDraft => ({
  mode: "manual",
  seconds: 120,
  publicCalls: 5,
  providerCalls: 2,
  retainedKiB: 1024,
  outputTokens: 1200,
  queries: "",
  leadSlug: "",
  acousticEvent: "",
  acousticModel: "thinking",
  acousticQuestion: "",
  start: 0,
  end: 2,
});

export function recipeSelection(
  draft: RecipeDraft,
  anchor: ResearchRecord,
  hasPublic: boolean,
  hasLocal: boolean,
) {
  if (draft.mode === "manual") return undefined;
  const searches = draft.queries
    .split("\n")
    .map((q) => q.trim())
    .filter(Boolean)
    .map((query) => ({ query, families: ["lexicon"], locale: "en", limit: 5 }));
  const audio = anchor.acoustic_returns?.find(
    (a) => a.event_id === draft.acousticEvent,
  );
  const relisten =
    draft.mode === "local_relisten_return"
      ? {
          event_id: draft.acousticEvent,
          expected_audio_sha256: audio?.sha256 ?? "",
          model_id: draft.acousticModel,
          question: draft.acousticQuestion,
          start_s: draft.start,
          end_s: draft.end,
          context_policy: "independent",
        }
      : undefined;
  return {
    name: draft.mode,
    capabilities: [
      "reason",
      ...(hasPublic ? ["public_read"] : []),
      ...(hasLocal ? ["private_read"] : []),
      ...(searches.length ? ["public_search"] : []),
      ...(draft.leadSlug ? ["reference_leads"] : []),
      ...(relisten ? ["local_relisten"] : []),
    ],
    searches,
    ...(draft.leadSlug
      ? { leads: { slug: draft.leadSlug, limit: 5, locale: "en" } }
      : {}),
    ...(relisten ? { relisten } : {}),
    limits: {
      time_seconds: draft.seconds,
      max_steps: 5,
      public_calls: draft.publicCalls,
      provider_calls: draft.providerCalls,
      audio_calls: relisten ? 1 : 0,
      retained_bytes: draft.retainedKiB * 1024,
      output_tokens: draft.outputTokens,
    },
  };
}

export function RecipeFields({
  draft,
  onChange,
  anchor,
  hasLocal,
  provider,
}: {
  draft: RecipeDraft;
  onChange: (value: RecipeDraft) => void;
  anchor: ResearchRecord;
  hasLocal: boolean;
  provider?: string;
}) {
  const field = (key: keyof RecipeDraft, value: string | number) =>
    onChange({ ...draft, [key]: value });
  return (
    <section aria-label="Bounded research recipe" className="research-picker">
      <label>
        Workflow
        <select
          value={draft.mode}
          onChange={(e) => field("mode", e.target.value)}
        >
          <option value="manual">One manual reasoning return</option>
          <option value="selected_context_return">
            Bounded selected-context return
          </option>
          <option value="local_relisten_return">
            Bounded return with one local re-listen
          </option>
        </select>
      </label>
      {draft.mode !== "manual" && (
        <>
          <div className="research-controls">
            <label>
              Time limit (seconds)
              <input
                type="number"
                min={10}
                max={600}
                value={draft.seconds}
                onChange={(e) => field("seconds", Number(e.target.value))}
              />
            </label>
            <label>
              Public call limit
              <input
                type="number"
                min={0}
                max={9}
                value={draft.publicCalls}
                onChange={(e) => field("publicCalls", Number(e.target.value))}
              />
            </label>
            <label>
              Reasoner calls, including repair
              <input
                type="number"
                min={1}
                max={2}
                value={draft.providerCalls}
                onChange={(e) => field("providerCalls", Number(e.target.value))}
              />
            </label>
            <label>
              Retained result limit (KiB)
              <input
                type="number"
                min={16}
                max={1024}
                value={draft.retainedKiB}
                onChange={(e) => field("retainedKiB", Number(e.target.value))}
              />
            </label>
            <label>
              Output token limit per reasoner call
              <input
                type="number"
                min={256}
                max={2200}
                value={draft.outputTokens}
                onChange={(e) => field("outputTokens", Number(e.target.value))}
              />
            </label>
            {provider === "local_ecology" && draft.outputTokens < 2200 && (
              <p className="source-detail">
                The local reasoner usually writes 1,200 to 1,800 tokens for a
                retained account. Below 2,200 its answer can be cut off.
              </p>
            )}
          </div>
          <details>
            <summary>Optional public discovery steps</summary>
            <label>
              Public Lexicon topics, one per line (up to three)
              <textarea
                rows={3}
                maxLength={360}
                value={draft.queries}
                onChange={(e) => field("queries", e.target.value)}
              />
            </label>
            <label>
              One outgoing Lexicon lead page (slug)
              <input
                maxLength={200}
                value={draft.leadSlug}
                onChange={(e) => field("leadSlug", e.target.value)}
              />
            </label>
            <p className="source-detail">
              Discovery retains coverage and leads. It does not select sources,
              follow more pages or copy the listening question into a public
              query.
            </p>
            {hasLocal && (
              <p role="status">
                Complete public discovery before selecting private passages.
                Clear these discovery steps to use the current private
                selection.
              </p>
            )}
          </details>
          {draft.mode === "local_relisten_return" && (
            <fieldset>
              <legend>One independent acoustic return</legend>
              <label>
                Owner-linked acoustic event
                <select
                  value={draft.acousticEvent}
                  onChange={(e) => field("acousticEvent", e.target.value)}
                >
                  <option value="">Choose an available linked event</option>
                  {anchor.acoustic_returns?.map((a) => (
                    <option key={a.event_id} value={a.event_id}>
                      {a.event_id}
                    </option>
                  ))}
                </select>
              </label>
              {!anchor.acoustic_returns?.length && (
                <p role="status">
                  No linked audio metadata is available. The owner cannot
                  reconstruct audio from this retained account.
                </p>
              )}
              <label>
                Local acoustic model ID
                <input
                  maxLength={256}
                  value={draft.acousticModel}
                  onChange={(e) => field("acousticModel", e.target.value)}
                />
              </label>
              <label>
                Acoustic question
                <input
                  maxLength={1000}
                  value={draft.acousticQuestion}
                  onChange={(e) => field("acousticQuestion", e.target.value)}
                />
              </label>
              <div className="research-controls">
                <label>
                  Focus start (seconds)
                  <input
                    type="number"
                    min={0}
                    max={86400}
                    step="0.1"
                    value={draft.start}
                    onChange={(e) => field("start", Number(e.target.value))}
                  />
                </label>
                <label>
                  Focus end (seconds)
                  <input
                    type="number"
                    min={0}
                    max={86400}
                    step="0.1"
                    value={draft.end}
                    onChange={(e) => field("end", Number(e.target.value))}
                  />
                </label>
              </div>
              <p className="source-detail">
                The retained clip must already be at most 60 seconds. Focus does
                not crop the supplied audio. Only this question goes to the
                local audio model; selected theory text stays out of that pass.
                Its result and context can inform the later reasoning return.
              </p>
            </fieldset>
          )}
          <p className="source-detail">
            At most five fixed stages and five selected sources. The owner stops
            on missing or withheld context, budget, deadline, cancellation or
            fallback. The result-byte limit covers the new turn and its event
            projection; queue receipts are bounded separately. This does not
            connect an agent host.
          </p>
        </>
      )}
    </section>
  );
}

export function RecipeReceipt({ value }: { value: Record<string, any> }) {
  if (value.contract !== "oida/research-recipe-execution/v1")
    return <p>Recipe execution receipt unavailable or unsupported.</p>;
  return (
    <section aria-label="Recipe execution">
      <h4>Recipe execution · {value.status}</h4>
      <p>{String(value.name).replaceAll("_", " ")}</p>
      <dl className="facts">
        {["public_calls", "provider_calls", "audio_calls"].map((k) => (
          <div key={k}>
            <dt>{k.replaceAll("_", " ")}</dt>
            <dd>
              {value.used?.[k] ?? "unknown"} / {value.limits?.[k] ?? "unknown"}
            </dd>
          </div>
        ))}
      </dl>
      <ol>
        {value.steps?.map((s: any, i: number) => (
          <li key={i}>{String(s.name).replaceAll("_", " ")}</li>
        ))}
      </ol>
      {value.stop_reason && <p role="status">{value.stop_reason}</p>}
      <p className="source-detail">
        Calls are reservations made before dispatch, including uncertain
        outcomes. A started step is not proof it completed.{" "}
        {value.acoustic_context}
      </p>
      <details>
        <summary>Inspect recipe limits, coverage and receipt</summary>
        <pre>{JSON.stringify(value, null, 2)}</pre>
      </details>
    </section>
  );
}
