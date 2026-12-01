import { useEffect, useState, type ReactNode } from "react";
import { scoped } from "./api";
import { usePrivateRead } from "./usePrivateRead";
import { ResearchSource } from "./ResearchSource";
import { RecipeReceipt } from "./ResearchRecipe";
import {
  checkedRecord,
  checkedSession,
  accountStatements,
  turnStatements,
  statementChanges,
  exposureState,
  type ResearchRecord,
  type ResearchSession,
  type ResearchTurn,
  type Statement,
} from "./researchContext";
import "./research.css";
export const researchApi = scoped(
  "/api/owner/research/local",
  "Research context is unavailable from this owner",
);

function Statements({
  values,
  onCitation,
}: {
  values: Statement[];
  onCitation: (ref: string) => void;
}) {
  return values.length ? (
    <ul className="research-statements">
      {values.map((item, i) => (
        <li key={i}>
          <small>{item.category}</small>
          <p>{item.text}</p>
          {item.refs.length > 0 && (
            <div className="research-refs">
              {item.refs.map((ref) => (
                <button
                  type="button"
                  className="link-button mono break"
                  key={ref}
                  onClick={() => onCitation(ref)}
                >
                  {ref}
                </button>
              ))}
            </div>
          )}
        </li>
      ))}
    </ul>
  ) : (
    <p className="source-detail">None in this text comparison.</p>
  );
}

export function ResearchSessionView({
  session,
  onDenied,
}: {
  session: ResearchSession;
  onDenied?: () => void;
}) {
  const [turnId, setTurnId] = useState("");
  const [baselineId, setBaselineId] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [sourceTurnId, setSourceTurnId] = useState("");
  const [missing, setMissing] = useState("");
  const turn =
    session.turns.find((t) => t.id === turnId) ?? session.turns.at(-1);
  const beforeIndex = turn ? session.turns.indexOf(turn) : 0;
  const earlier = session.turns.slice(0, beforeIndex);
  const baseline = earlier.find((t) => t.id === baselineId);
  const statements = baseline
    ? turnStatements(baseline)
    : accountStatements(session.initial_account);
  const changes = turn
    ? statementChanges(statements, turnStatements(turn))
    : null;
  const sources = turn?.research?.sources ?? [];
  const sourceTurn = session.turns.find((t) => t.id === sourceTurnId) ?? turn;
  const selected = sourceTurn?.research?.sources?.find(
    (s) => s.reference === sourceId,
  );
  useEffect(() => {
    setSourceId("");
    setMissing("");
  }, [turn?.id]);
  const cite = (ref: string, origin: ResearchTurn | undefined = turn) => {
    const id = ref.replace(/^context:/, "");
    if (origin?.research?.sources?.some((s) => s.reference === id)) {
      setSourceId(id);
      setSourceTurnId(origin.id);
      setMissing("");
    } else {
      setSourceId("");
      setMissing(
        "This citation has no supported retained source in this turn. No source text was reconstructed.",
      );
    }
  };
  return (
    <section
      className="research-session"
      aria-label="Initial and return accounts"
    >
      <div className="research-controls">
        <label>
          Return account
          <select
            value={turn?.id ?? ""}
            onChange={(e) => {
              setTurnId(e.target.value);
              setBaselineId("");
            }}
          >
            {session.turns.map((t, i) => (
              <option key={t.id} value={t.id}>
                Return {i + 1} · {new Date(t.created_at).toLocaleString()}
              </option>
            ))}
          </select>
        </label>
        <label>
          Compare with
          <select
            value={baseline?.id ?? ""}
            onChange={(e) => setBaselineId(e.target.value)}
          >
            <option value="">Initial retained account</option>
            {earlier.map((t, i) => (
              <option value={t.id} key={t.id}>
                Earlier return {i + 1}
              </option>
            ))}
          </select>
        </label>
      </div>
      {session.anchor_state === "changed" && (
        <p role="status">
          The canonical account changed since this conversation began. The
          initial snapshot below is retained; it has not been replaced by the
          current account.
        </p>
      )}
      <details open>
        <summary>
          {baseline ? "Earlier reasoning account" : "Initial retained account"}
        </summary>
        <p className="mono break">
          {baseline?.id ?? session.initial_account.reference}
        </p>
        <Statements
          values={statements}
          onCitation={(ref) => cite(ref, baseline)}
        />
      </details>
      {turn ? (
        <>
          <h4>Return account</h4>
          <p>{turn.question}</p>
          <p className="source-detail">
            {turn.reasoner?.provider_id ?? "unknown provider"} ·{" "}
            {turn.reasoner?.model_id ?? "model unspecified"} ·{" "}
            {turn.reasoner?.locality ?? "locality unknown"}
          </p>
          {turn.fallback?.used && (
            <p role="status">
              The selected provider (
              {turn.fallback.from_provider_id ?? "unknown"}) did not return a
              valid answer. This return came from the fallback (
              {turn.fallback.to_provider_id ?? "unknown"}).
            </p>
          )}
          <p className="source-detail">
            {turn.research?.comparison?.acoustic_access ??
              (turn.relisten
                ? "A retained re-listen receipt exists; inspect it separately."
                : "Reasoning about a retained account; no fresh acoustic pass is recorded here.")}
          </p>
          <Statements values={turnStatements(turn)} onCitation={cite} />
          <h4>Text changes</h4>
          <p className="source-detail">
            Exact statement matches only. A difference is not an improvement,
            dispute resolution or proof of causal influence.
          </p>
          <details>
            <summary>
              Unchanged statements · {changes?.unchanged.length}
            </summary>
            <Statements values={changes?.unchanged ?? []} onCitation={cite} />
          </details>
          <details>
            <summary>
              Only in the earlier account · {changes?.earlierOnly.length}
            </summary>
            <Statements
              values={changes?.earlierOnly ?? []}
              onCitation={(ref) => cite(ref, baseline)}
            />
          </details>
          <details>
            <summary>Only in this return · {changes?.laterOnly.length}</summary>
            <Statements values={changes?.laterOnly ?? []} onCitation={cite} />
          </details>
          <h4>Unresolved questions and uncertainty</h4>
          {turn.uncertainties?.length ? (
            <ul>
              {turn.uncertainties.map((text, i) => (
                <li key={i}>{text}</li>
              ))}
            </ul>
          ) : (
            <p className="source-detail">
              No explicit uncertainty list was retained; that does not establish
              certainty.
            </p>
          )}
          {!!turn.hypotheses?.length && (
            <details>
              <summary>Retained hypotheses</summary>
              <pre>{JSON.stringify(turn.hypotheses, null, 2)}</pre>
            </details>
          )}
          <h4>Research exposure</h4>
          {turn.research?.recipe_execution && (
            <RecipeReceipt value={turn.research.recipe_execution} />
          )}
          <p className="source-detail">
            Selected sources and prepared input are distinct. Prepared input
            does not prove reading, understanding or causal influence.
          </p>
          {sources.length ? (
            <ul className="research-sources">
              {sources.map((source, i) => (
                <li key={source.reference ?? i}>
                  <button
                    type="button"
                    aria-pressed={source.reference === sourceId}
                    onClick={() => {
                      setSourceId(source.reference ?? "");
                      setSourceTurnId(turn.id);
                      setMissing("");
                    }}
                  >
                    {source.research_reference?.record?.title ??
                      source.local_reference?.passage?.title ??
                      source.title ??
                      "Legacy contextual reference"}
                  </button>
                  <small>
                    {source.reference
                      ? exposureState(turn, source.reference, session.record_id)
                      : "Exposure unknown"}
                  </small>
                </li>
              ))}
            </ul>
          ) : (
            <p>No research sources were retained for this turn.</p>
          )}
          {!!turn.research?.retrieval_notes?.length && (
            <ul className="source-detail">
              {turn.research.retrieval_notes.map((text, i) => (
                <li key={i}>{text}</li>
              ))}
            </ul>
          )}
          {missing && <p role="status">{missing}</p>}
          {selected && (
            <ResearchSource
              key={selected.reference}
              source={selected}
              onDenied={onDenied}
            />
          )}
          <details>
            <summary>
              Inspect comparison, exposure and acoustic-return receipts
            </summary>
            <pre>
              {JSON.stringify(
                {
                  comparison: turn.research?.comparison ?? "Not recorded",
                  public_exposure: turn.research?.exposure ?? "Not recorded",
                  local_exposure:
                    turn.research?.local_exposure ?? "Not recorded",
                  relisten: turn.relisten ?? "No acoustic return receipt",
                  public_retrieval: turn.research?.public_retrieval ?? [],
                },
                null,
                2,
              )}
            </pre>
          </details>
        </>
      ) : (
        <p>No reasoning returns have been retained in this conversation.</p>
      )}
    </section>
  );
}

export function AccountResearch({
  recordId,
  revision = 0,
  controls,
}: {
  recordId: string;
  revision?: number;
  controls?: (
    session: ResearchSession | null,
    anchor: ResearchRecord,
  ) => ReactNode;
}) {
  const [sessionId, setSessionId] = useState("");
  const [relationsOpen, setRelationsOpen] = useState(false);
  const [cursor, setCursor] = useState("");
  const anchor = usePrivateRead<ResearchRecord>({
    key: `research-record:${recordId}:${revision}`,
    load: async (signal) =>
      checkedRecord(
        await researchApi("/records/" + encodeURIComponent(recordId), {
          signal,
        }),
        recordId,
      ),
  });
  const currentId = anchor.value?.sessions.some((s) => s.id === sessionId)
    ? sessionId
    : (anchor.value?.sessions[0]?.id ?? "");
  const session = usePrivateRead<ResearchSession>({
    key: `research-session:${recordId}:${currentId}:${revision}`,
    enabled: !!anchor.value && !!currentId,
    load: async (signal) =>
      checkedSession(
        await researchApi("/sessions/" + encodeURIComponent(currentId), {
          signal,
        }),
        recordId,
        currentId,
      ),
  });
  const relations = usePrivateRead<Record<string, any>>({
    key: `research-relations:${recordId}:${cursor}`,
    enabled: !!anchor.value && relationsOpen,
    load: async (signal) => {
      const v = await researchApi(
        "/relations/" +
          encodeURIComponent(recordId) +
          (cursor ? "?" + new URLSearchParams({ cursor }) : ""),
        { signal },
      );
      if (v.contract !== "akousmata/listening-relations/v1")
        throw new Error("Unsupported listening relationship view");
      return v;
    },
  });
  const error = anchor.error ?? session.error;
  return (
    <section
      className="account-research"
      aria-label="Research accounts and sources"
    >
      {anchor.loading && !anchor.value && (
        <p role="status">Checking retained account access…</p>
      )}
      {error && <p role="alert">{error.message}</p>}
      {anchor.value && (
        <>
          <a href={`/stack/reasoning?record=${encodeURIComponent(recordId)}`}>
            Use this account in Research context ↗
          </a>
          {anchor.value.sessions.length ? (
            <label>
              Research conversation
              <select
                value={currentId}
                onChange={(e) => setSessionId(e.target.value)}
              >
                {anchor.value.sessions.map((s, i) => (
                  <option key={s.id} value={s.id}>
                    Conversation {i + 1} · {s.turn_count} return
                    {s.turn_count === 1 ? "" : "s"}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <>
              <h4>Current retained account</h4>
              <Statements
                values={accountStatements(anchor.value.initial_account)}
                onCitation={() => {}}
              />
              <p>
                No permitted research conversations were returned for this
                account. A withheld conversation is not listed.
              </p>
            </>
          )}
          {anchor.value.has_more && (
            <p className="source-detail">
              Only the newest 25 conversations are shown. Older conversations
              may exist.
            </p>
          )}
          {controls?.(session.value, anchor.value)}
          {session.value && (
            <ResearchSessionView
              key={session.value.id}
              session={session.value}
              onDenied={() => void session.refresh().catch(() => {})}
            />
          )}
          <button
            type="button"
            onClick={() => setRelationsOpen((v) => !v)}
            aria-expanded={relationsOpen}
          >
            {relationsOpen ? "Close" : "Read"} canonical listening relations
          </button>
          {relationsOpen && (
            <div>
              {relations.loading && !relations.value && (
                <p role="status">Checking canonical relations…</p>
              )}
              {relations.error && (
                <>
                  <p role="alert">{relations.error.message}</p>
                  <button type="button" onClick={() => setCursor("")}>
                    Restart relation view
                  </button>
                </>
              )}
              {relations.value && (
                <>
                  <p className="source-detail">
                    Owner-declared relationships. Trace availability does not
                    independently establish causality.
                  </p>
                  <ul>
                    {(relations.value.nodes ?? []).map((n: any) => (
                      <li key={n.id}>
                        <span className="mono break">{n.id}</span> ·{" "}
                        {n.status ?? "unknown"}
                      </li>
                    ))}
                  </ul>
                  <ul>
                    {(relations.value.edges ?? []).map(
                      (edge: any, i: number) => (
                        <li key={i}>
                          {String(edge.kind).replaceAll("_", " ")}
                          <p className="mono break">
                            {edge.source} → {edge.target}
                          </p>
                          <small>{edge.basis}</small>
                        </li>
                      ),
                    )}
                  </ul>
                  {!(relations.value.edges ?? []).length && (
                    <p>No relation edges returned on this page.</p>
                  )}
                  <details>
                    <summary>
                      Inspect declared relations and unresolved evidence
                    </summary>
                    <pre>{JSON.stringify(relations.value, null, 2)}</pre>
                  </details>
                  {relations.value.next_cursor && (
                    <button
                      type="button"
                      onClick={() => setCursor(relations.value!.next_cursor)}
                    >
                      Next relation page
                    </button>
                  )}
                  {cursor && (
                    <button type="button" onClick={() => setCursor("")}>
                      Newest relation page
                    </button>
                  )}
                </>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
