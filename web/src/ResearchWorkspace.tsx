import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ApiError, scoped } from "./api";
import {
  emptyRecipe,
  RecipeFields,
  RecipeReceipt,
  recipeSelection,
} from "./ResearchRecipe";
import { AccountResearch, researchApi } from "./ResearchAccount";
import { ResearchSource } from "./ResearchSource";
import {
  usePrivateAction,
  usePrivateRead,
  usePrivateResult,
} from "./usePrivateRead";
import { usePanelActive } from "./PanelActivity";
import { useLocalControls } from "./useLocalControls";
import { workspaceContext } from "./workspaceContext";
import {
  checkedDiscovery,
  sourceData,
  sourceKey,
  publicSelection,
  validRecordId,
  type ResearchSource as Source,
  type ResearchRecord,
  type ResearchSession,
  type DiscoveryResult,
} from "./researchContext";
import { Help } from "./ui";

const publicApi = scoped(
  "/api/owner/sonicfield",
  "Public Sonic Field research is unavailable",
);
const optionsApi = scoped(
  "/api/owner/reasoning/",
  "Research provider options are unavailable",
);
const subscribe = (fn: () => void) => {
  window.addEventListener("khipu-workspace-change", fn);
  return () => window.removeEventListener("khipu-workspace-change", fn);
};
const scopeIdentity = () => {
  const v = workspaceContext();
  return v ? `${v.id}:${v.generation}` : "legacy";
};
const families = [
  "lexicon",
  "library",
  "journal",
  "people",
  "tools",
  "links",
  "works",
  "radar",
  "calendar",
];
const sourceFromPublic = (ref: Record<string, any>): Source => ({
  kind: "sonicfield",
  reference: ref.reference_ref,
  research_reference: ref,
});

function SourcePicker({
  onSelect,
  selectedSources,
  onInvalidate,
  full,
}: {
  onSelect: (source: Source) => void;
  selectedSources: Source[];
  onInvalidate: (keys: string[]) => void;
  full: boolean;
}) {
  const [family, setFamily] = useState("lexicon");
  const [query, setQuery] = useState("");
  const [url, setUrl] = useState("");
  const [localOpen, setLocalOpen] = useState(false);
  const [passageId, setPassageId] = useState("");
  const result = usePrivateResult<DiscoveryResult>();
  const passage = usePrivateResult<Source>();
  const action = usePrivateAction();
  const related = usePrivateResult<DiscoveryResult>();
  const catalog = usePrivateRead<{
    passages: { passage: Record<string, any>; terms_revision: string }[];
  }>({
    key: "research-local-catalog",
    enabled: localOpen,
    load: (signal) => researchApi("/catalog", { signal, limit: 1024 * 1024 }),
  });
  const selected = catalog.value?.passages.find(
    (p) => p.passage.passage_id === passageId,
  );
  useEffect(() => {
    if (catalog.value) {
      const invalid = selectedSources.filter(
        (s) =>
          s.kind === "local_passage" &&
          !catalog.value!.passages.some(
            (p) =>
              p.passage.passage_id === s.local_reference?.passage.passage_id &&
              p.terms_revision === s.local_reference?.selection.terms_revision,
          ),
      );
      if (invalid.length) onInvalidate(invalid.map(sourceKey));
    }
    if (
      passage.value &&
      catalog.value &&
      !catalog.value.passages.some(
        (p) =>
          p.passage.passage_id ===
            passage.value?.local_reference?.passage.passage_id &&
          p.terms_revision ===
            passage.value?.local_reference?.selection.terms_revision,
      )
    )
      passage.clear();
  }, [
    catalog.value,
    passage.value,
    passage.clear,
    selectedSources,
    onInvalidate,
  ]);
  const retrieve = (kind: "search" | "page", cursor?: string) =>
    void action.run(async (signal) => {
      result.clear();
      const body =
        kind === "search"
          ? {
              query,
              families: [family],
              limit: 5,
              ...(cursor ? { cursor } : {}),
            }
          : { url, family };
      const response = checkedDiscovery(
        await publicApi("/" + kind, { body, signal }),
      );
      signal.throwIfAborted();
      result.retain(response);
    });
  const discovery = result.value?.discovery;
  const data = discovery?.data;
  return (
    <section className="research-picker" aria-label="Select research sources">
      <h4>Public Sonic Field sources</h4>
      <div className="research-controls">
        <label>
          Source family
          <select
            value={family}
            onChange={(e) => {
              setFamily(e.target.value);
              result.clear();
            }}
          >
            {families.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </label>
        <label>
          Public search terms
          <input
            value={query}
            maxLength={120}
            onChange={(e) => {
              setQuery(e.target.value);
              result.clear();
            }}
          />
        </label>
        <button
          type="button"
          disabled={!query.trim() || action.busy}
          onClick={() => retrieve("search")}
        >
          Search public sources
        </button>
      </div>
      <small className="source-detail">
        Only the terms you enter are sent to Discovery. Avoid private audio
        descriptions or passage text.
      </small>
      <div className="research-controls">
        <label>
          Exact Sonic Field page
          <input
            type="url"
            value={url}
            placeholder="https://sonicfield.org/wiki/…"
            onChange={(e) => setUrl(e.target.value)}
          />
        </label>
        <button
          type="button"
          disabled={!url || action.busy}
          onClick={() => retrieve("page")}
        >
          Read exact page
        </button>
      </div>
      {action.busy && <p role="status">Reading selected sources…</p>}
      {action.error && <p role="alert">{action.error}</p>}
      {result.value && (
        <div className="research-results">
          <p role="status">Retrieval · {result.value.outcome}</p>
          {!discovery?.ok && (
            <p role="alert">
              {discovery?.error?.message ?? "Retrieval unavailable."}
            </p>
          )}
          {data?.partial && (
            <p role="status">
              Partial coverage. Some selected candidates were not available.
            </p>
          )}
          {result.value.references.map((ref) => (
            <details key={ref.reference_ref}>
              <summary>
                {ref.record.title} · {ref.record.content.kind}
              </summary>
              <ResearchSource source={sourceFromPublic(ref)} />
              <button
                type="button"
                disabled={full}
                onClick={() => onSelect(sourceFromPublic(ref))}
              >
                Select this public source
              </button>
              {ref.record.identity.family === "lexicon" && (
                <button
                  type="button"
                  disabled={action.busy}
                  onClick={() =>
                    void action.run(async (signal) => {
                      related.clear();
                      const v = checkedDiscovery(
                        await publicApi("/relations", {
                          body: {
                            slug: ref.record.identity.slug,
                            locale: ref.record.requestedLocale,
                            limit: 5,
                          },
                          signal,
                        }),
                      );
                      signal.throwIfAborted();
                      related.retain(v);
                    })
                  }
                >
                  Read outgoing reference leads
                </button>
              )}
            </details>
          ))}
          {discovery?.ok && !result.value.references.length && (
            <p>
              No sources returned in this bounded read. This does not establish
              absence.
            </p>
          )}
          {data?.coverage && (
            <details>
              <summary>Inspect coverage and retrieval limits</summary>
              <pre>{JSON.stringify(data.coverage, null, 2)}</pre>
            </details>
          )}
          {data?.hasMore && data?.nextCursor && (
            <button
              type="button"
              disabled={action.busy}
              onClick={() => retrieve("search", data.nextCursor)}
            >
              Next bounded page
            </button>
          )}
          {data?.continuationStopReason && <p>{data.continuationStopReason}</p>}
        </div>
      )}
      {related.value && (
        <section aria-label="Outgoing reference leads">
          <h5>Outgoing links · {related.value.outcome}</h5>
          <p className="source-detail">
            Links are research leads, not evidence of influence. Target detail
            requires a separate read.
          </p>
          {related.value.discovery.error && (
            <p role="alert">{related.value.discovery.error.message}</p>
          )}
          {(related.value.discovery.data?.relations ?? []).map((edge: any) => (
            <button
              type="button"
              key={edge.target.identity.id}
              disabled={action.busy}
              onClick={() =>
                void action.run(async (signal) => {
                  result.clear();
                  const value = checkedDiscovery(
                    await publicApi("/record", {
                      body: {
                        family: "lexicon",
                        slug: edge.target.identity.slug,
                        expectedId: edge.target.identity.id,
                        locale: edge.target.requestedLocale,
                      },
                      signal,
                    }),
                  );
                  signal.throwIfAborted();
                  result.retain(value);
                  related.clear();
                })
              }
            >
              Read {edge.target.title}
            </button>
          ))}
          <details>
            <summary>Inspect outgoing coverage</summary>
            <pre>
              {JSON.stringify(
                related.value.discovery.data?.coverage ?? "Unavailable",
                null,
                2,
              )}
            </pre>
          </details>
        </section>
      )}
      <button
        type="button"
        aria-expanded={localOpen}
        onClick={() => {
          setLocalOpen((v) => !v);
          passage.clear();
          setPassageId("");
        }}
      >
        {" "}
        {localOpen ? "Close" : "Select"} local passage
      </button>
      {localOpen && (
        <section aria-label="Selected local passage">
          {catalog.loading && !catalog.value && (
            <p role="status">Checking local passage permissions…</p>
          )}
          {catalog.error && <p role="alert">{catalog.error.message}</p>}
          {catalog.value && (
            <>
              <label>
                Permitted passage
                <select
                  value={selected?.passage.passage_id ?? ""}
                  onChange={(e) => {
                    setPassageId(e.target.value);
                    passage.clear();
                  }}
                >
                  <option value="">
                    Choose an explicitly catalogued passage
                  </option>
                  {catalog.value.passages.map((p) => (
                    <option
                      key={p.passage.passage_id}
                      value={p.passage.passage_id}
                    >
                      {p.passage.title} · {p.passage.passage_id}
                    </option>
                  ))}
                </select>
              </label>
              {!catalog.value.passages.length && (
                <p>
                  No local passages are currently available under the owner's
                  material uses.
                </p>
              )}
              <button
                type="button"
                disabled={!selected || action.busy}
                onClick={() =>
                  void action.run(async (signal) => {
                    const p = selected!.passage;
                    const value = await researchApi("/read", {
                      signal,
                      body: {
                        passage_id: p.passage_id,
                        expected_source_sha256: p.source_sha256,
                        expected_excerpt_sha256: p.excerpt_sha256,
                        terms_revision: selected!.terms_revision,
                        allow_external: false,
                      },
                    });
                    signal.throwIfAborted();
                    const source: Source = {
                      kind: "local_passage",
                      reference: value.reference_ref,
                      local_reference: value,
                    };
                    if (!sourceData(source))
                      throw new Error("Unsupported local passage response");
                    passage.retain(source);
                  })
                }
              >
                Inspect original passage
              </button>
            </>
          )}
          {passage.value && (
            <>
              <ResearchSource
                source={passage.value}
                onDenied={() => {
                  if (passage.value) onInvalidate([sourceKey(passage.value)]);
                  passage.clear();
                }}
              />
              <button
                type="button"
                disabled={full}
                onClick={() => onSelect(passage.value!)}
              >
                Select this local passage
              </button>
            </>
          )}
        </section>
      )}
    </section>
  );
}

function Composer({
  anchor,
  session,
  onComplete,
}: {
  anchor: ResearchRecord;
  session: ResearchSession | null;
  onComplete: () => void;
}) {
  const sources = usePrivateResult<Source[]>();
  const action = usePrivateAction();
  const [question, setQuestion] = useState("");
  const [recipeDraft, setRecipeDraft] = useState(emptyRecipe);
  const preview = usePrivateResult<{
    input: string;
    plan: Record<string, any>;
  }>();
  const [provider, setProvider] = useState("local_structured");
  const [model, setModel] = useState("");
  const [prior, setPrior] = useState("");
  const [external, setExternal] = useState(false);
  const [jobId, setJobId] = useState(
    () =>
      anchor.jobs?.find((j) =>
        ["queued", "running", "interrupted"].includes(j.status),
      )?.id ?? "",
  );
  const [unknown, setUnknown] = useState(false);
  const [resolvedSubmission, setResolvedSubmission] = useState("");
  const completed = useRef("");
  const providers = usePrivateRead<{
    providers: {
      id: string;
      name: string;
      enabled: boolean;
      locality: string;
    }[];
  }>({
    key: "research-provider-options",
    load: (signal) => optionsApi("options", { signal }),
  });
  const selected = sources.value ?? [];
  const hasLocal = selected.some((s) => s.kind === "local_passage");
  const chosen = providers.value?.providers.find(
    (p) => p.id === provider && p.enabled,
  );
  const priorTurn = session?.turns.find((t) => t.id === prior);
  const job = usePrivateRead<Record<string, any>>({
    key: `research-inquiry:${jobId}`,
    enabled: !!jobId,
    interval: (v) =>
      v && ["complete", "failed", "cancelled", "interrupted"].includes(v.status)
        ? 10000
        : 1500,
    load: async (signal) => {
      const value = await researchApi("/jobs/" + encodeURIComponent(jobId), {
        signal,
      });
      if (value.id !== jobId) throw new Error("Inquiry identity changed");
      return value;
    },
  });
  const settled =
    job.value &&
    ["complete", "failed", "cancelled", "interrupted"].includes(
      job.value.status,
    );
  const running = !!jobId && !settled;
  useEffect(() => {
    if (job.value?.status === "complete" && completed.current !== jobId) {
      completed.current = jobId;
      sources.clear();
      setQuestion("");
      onComplete();
    }
  }, [job.value, jobId, onComplete, sources.clear]);
  useEffect(() => {
    setPrior("");
  }, [session?.id]);
  useEffect(() => {
    if (!sources.value) setExternal(false);
  }, [sources.value]);
  const panelActive = usePanelActive();
  useEffect(() => {
    const clear = () => {
      setQuestion("");
      setModel("");
      setPrior("");
      setExternal(false);
      setRecipeDraft(emptyRecipe());
    };
    const hidden = () => {
      if (document.visibilityState === "hidden") clear();
    };
    if (!panelActive) clear();
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("khipu-workspace-change", clear);
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("khipu-workspace-change", clear);
    };
  }, [panelActive]);
  const add = (source: Source) => {
    const next = [
      ...selected.filter((s) => sourceKey(s) !== sourceKey(source)),
      source,
    ];
    if (next.length > 5) throw new Error("Select at most five sources.");
    sources.retain(next);
  };
  const recipe = recipeSelection(
    recipeDraft,
    anchor,
    selected.some((s) => s.kind === "sonicfield"),
    hasLocal,
  );
  const submission = {
    record_id: anchor.record_id,
    conversation_id: session?.id ?? null,
    question,
    provider_id: provider,
    model_id: model || null,
    comparison:
      priorTurn && session
        ? {
            kind: "reasoning_turn",
            reference: priorTurn.id,
            sha256: priorTurn.turn_sha256,
            conversation_id: session.id,
          }
        : {
            kind: "initial_account",
            reference: anchor.record_id,
            sha256: anchor.record_sha256,
          },
    scope: {
      memories: false,
      wiki: false,
      web: false,
      sonicfield: selected.some((s) => s.kind === "sonicfield"),
      local_passages: hasLocal,
    },
    sonicfield_records: selected
      .filter((s) => s.kind === "sonicfield")
      .map(publicSelection),
    local_passages: selected
      .filter((s) => s.kind === "local_passage")
      .map((s) => ({
        ...s.local_reference!.selection,
        allow_external: external,
      })),
    ...(recipe ? { recipe } : {}),
  };
  const inputIdentity = JSON.stringify(submission);
  useEffect(() => preview.clear(), [inputIdentity, preview.clear]);
  const prepared =
    preview.value?.input === inputIdentity ? preview.value.plan : null;
  const unavailable =
    action.busy ||
    running ||
    !selected.length ||
    !question.trim() ||
    !chosen ||
    session?.anchor_state === "changed";
  return (
    <section
      className="research-composer"
      aria-label="Prepare a research-informed return"
    >
      <h3>Prepare a reasoning return</h3>
      <SourcePicker
        full={selected.length >= 5}
        onSelect={add}
        selectedSources={selected}
        onInvalidate={(keys) => {
          sources.retain(selected.filter((s) => !keys.includes(sourceKey(s))));
          setExternal(false);
        }}
      />
      <h4>Selected for this inquiry · {selected.length}/5</h4>
      <p className="source-detail">
        Selections expire with their private access lease. The owner reads
        public records again at execution; the saved return identifies the
        version actually prepared.
      </p>
      <ul>
        {selected.map((source) => (
          <li key={source.reference}>
            {sourceData(source)?.title}
            <button
              type="button"
              onClick={() =>
                sources.retain(
                  selected.filter((s) => s.reference !== source.reference),
                )
              }
            >
              Remove source
            </button>
          </li>
        ))}
      </ul>
      <div className="research-controls">
        <label>
          Reasoning provider
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
          >
            {providers.value?.providers
              .filter((p) => p.id !== "oida_moss")
              .map((p) => (
                <option key={p.id} value={p.id} disabled={!p.enabled}>
                  {p.id === "local_structured"
                    ? "Local inspection · no LLM"
                    : p.name}
                  {p.enabled ? "" : " · disabled"}
                </option>
              ))}
          </select>
        </label>
        {provider !== "local_structured" && (
          <label>
            Model ID
            <input
              value={model}
              maxLength={200}
              onChange={(e) => setModel(e.target.value)}
              placeholder="Owner default if empty"
            />
          </label>
        )}
        <label>
          Comparison baseline
          <select
            value={priorTurn?.id ?? ""}
            onChange={(e) => setPrior(e.target.value)}
          >
            <option value="">Current retained account</option>
            {session?.turns.map((t, i) => (
              <option key={t.id} value={t.id}>
                Earlier return {i + 1}
              </option>
            ))}
          </select>
        </label>
      </div>
      {providers.error && <p role="alert">{providers.error.message}</p>}
      {provider === "local_structured" && selected.length > 0 && (
        <p className="source-detail">
          Local inspection answers from the retained account only. It does not
          read the selected sources; choose a text model to use them.
        </p>
      )}
      <label>
        Question about this account
        <textarea
          value={question}
          maxLength={8000}
          onChange={(e) => setQuestion(e.target.value)}
          rows={3}
        />
      </label>
      {hasLocal && (
        <label className="research-check">
          <input
            type="checkbox"
            checked={external}
            onChange={(e) => setExternal(e.target.checked)}
          />
          Allow these selected passages to the chosen external or unknown
          provider. The owner must also permit external disclosure.
        </label>
      )}
      <RecipeFields
        draft={recipeDraft}
        onChange={setRecipeDraft}
        anchor={anchor}
        hasLocal={hasLocal}
        provider={provider}
      />
      {recipe && (
        <>
          <button
            type="button"
            disabled={!!unavailable}
            onClick={() =>
              void action.run(async (signal) => {
                preview.clear();
                const plan = await researchApi("/recipes/preview", {
                  body: submission,
                  signal,
                });
                signal.throwIfAborted();
                if (
                  plan.contract !== "oida/research-recipe/v1" ||
                  !/^[a-f0-9]{64}$/.test(plan.plan_sha256) ||
                  !Array.isArray(plan.steps)
                )
                  throw new Error("Unsupported recipe preview");
                preview.retain({ input: inputIdentity, plan });
              })
            }
          >
            Preview bounded recipe
          </button>
          {prepared && (
            <section aria-label="Exact recipe preview">
              <h4>Selected recipe steps</h4>
              <ol>
                {prepared.steps.map((s: string) => (
                  <li key={s}>{s.replaceAll("_", " ")}</li>
                ))}
              </ol>
              <p className="source-detail">
                This preview has not executed. A change to the question, source
                selection, provider, baseline or limits requires a new preview.
                The preview expires with its private lease.
              </p>
              <details>
                <summary>
                  Inspect exact selection, limits and stop conditions
                </summary>
                <pre>{JSON.stringify(prepared, null, 2)}</pre>
              </details>
            </section>
          )}
        </>
      )}
      <button
        type="button"
        disabled={!!unavailable || (!!recipe && !prepared)}
        onClick={() =>
          void action.run(async (signal) => {
            const requestId = crypto.randomUUID().replaceAll("-", "");
            setJobId(requestId);
            setUnknown(false);
            setResolvedSubmission("");
            try {
              const value = await researchApi("/ask", {
                signal,
                body: {
                  request_id: requestId,
                  ...submission,
                  ...(prepared && recipe
                    ? { recipe_plan_sha256: prepared.plan_sha256 }
                    : {}),
                },
              });
              signal.throwIfAborted();
              if (value.id !== requestId)
                throw new Error("Inquiry identity changed");
              void job.refresh().catch(() => {});
            } catch (error) {
              if (
                error instanceof ApiError &&
                [400, 401, 403, 404, 409, 413, 422, 423, 429].includes(
                  error.status,
                )
              ) {
                setJobId("");
                preview.clear();
              } else setUnknown(true);
              throw error;
            }
          })
        }
      >
        {action.busy
          ? "Working…"
          : recipe
            ? "Start exact bounded recipe"
            : "Reason with selected context"}
      </button>
      {!selected.length && (
        <small className="source-detail">
          Inspect and select up to five sources before submitting.
        </small>
      )}
      {session?.anchor_state === "changed" && (
        <p role="status">
          The anchor changed. Open a current account in a new conversation
          before submitting.
        </p>
      )}
      {action.error && <p role="alert">{action.error}</p>}
      {job.value && (
        <div role="status">
          <p>Inquiry · {job.value.status}</p>
          {job.value.detail && <p>{job.value.detail}</p>}
          {job.value.recipe_execution && (
            <RecipeReceipt value={job.value.recipe_execution} />
          )}
          {running && (
            <button
              type="button"
              disabled={action.busy}
              onClick={() =>
                void action.run(async (signal) => {
                  await researchApi(
                    "/jobs/" + encodeURIComponent(jobId) + "/cancel",
                    { body: {}, signal },
                  );
                  signal.throwIfAborted();
                  await job.refresh();
                })
              }
            >
              Cancel inquiry
            </button>
          )}
        </div>
      )}
      {job.error && <p role="alert">{job.error.message}</p>}
      {unknown && running && (
        <div role="status">
          <p>
            Submission outcome is unknown. The same owner request is being
            checked; no retry or replacement inquiry is sent automatically.
          </p>
          <button
            type="button"
            disabled={action.busy}
            onClick={() =>
              void action.run(async (signal) => {
                const value = await researchApi(
                  "/jobs/" + encodeURIComponent(jobId) + "/abandon",
                  { body: {}, signal },
                );
                signal.throwIfAborted();
                if (value.id !== jobId)
                  throw new Error("Inquiry identity changed");
                if (
                  value.contract === "oida/inquiry-abandonment/v1" &&
                  value.status === "not_admitted"
                ) {
                  setResolvedSubmission(jobId);
                  setJobId("");
                  setUnknown(false);
                  preview.clear();
                } else {
                  await job.refresh();
                  setUnknown(false);
                }
              })
            }
          >
            Resolve submission with owner
          </button>
        </div>
      )}
      {resolvedSubmission && (
        <p role="status">
          The owner closed unadmitted request {resolvedSubmission}. A late
          arrival with that identity will be refused. You can prepare a new
          submission.
        </p>
      )}
      <p className="source-detail">
        {recipeDraft.mode === "local_relisten_return"
          ? "This recipe requests one selected local acoustic pass before reasoning about the retained account. It"
          : "This reasons about a retained account. It performs no new acoustic pass,"}{" "}
        adopts no identity and creates no canonical influence edge. The
        comparison baseline is for inspection; earlier turn text is excluded
        from this model input.
      </p>
    </section>
  );
}

function WorkspaceBody({ connected }: { connected: boolean }) {
  const panelActive = usePanelActive();
  const local = useLocalControls(connected);
  const [filter, setFilter] = useState("");
  const [recordId, setRecordId] = useState(() => {
    const ref = new URLSearchParams(location.search).get("record") ?? "";
    return validRecordId(ref) ? ref : "";
  });
  const [revision, setRevision] = useState(0);
  const records = usePrivateRead<{
    records: { akousma_id: string; summary: string }[];
  }>({
    key: `research-record-menu:${filter}`,
    enabled: local,
    delay: 250,
    load: (signal) =>
      scoped("/api/owner/memory")(
        "?" + new URLSearchParams({ text: filter, limit: "25" }),
        { signal },
      ),
  });
  useEffect(() => {
    const hidden = () => {
      if (document.visibilityState === "hidden") {
        setFilter("");
        setRecordId("");
      }
    };
    if (!panelActive) {
      setFilter("");
      setRecordId("");
    }
    document.addEventListener("visibilitychange", hidden);
    return () => document.removeEventListener("visibilitychange", hidden);
  }, [panelActive]);
  if (!connected) return <p>Connect Oída to inspect research context.</p>;
  if (!local)
    return (
      <p className="source-detail">
        Selected research context is available from Khipu on this computer.
      </p>
    );
  return (
    <section className="research-workspace" aria-label="Research context">
      <h2>Research context</h2>
      <div className="research-controls">
        <label>
          Find retained account
          <input
            type="search"
            value={filter}
            maxLength={200}
            onChange={(e) => setFilter(e.target.value)}
          />
        </label>
        <label>
          Retained account
          <select
            value={recordId}
            onChange={(e) => setRecordId(e.target.value)}
          >
            <option value="">Choose an account from Memory</option>
            {recordId &&
              !records.value?.records.some(
                (r) => r.akousma_id === recordId,
              ) && <option value={recordId}>{recordId}</option>}
            {records.value?.records.map((r) => (
              <option key={r.akousma_id} value={r.akousma_id}>
                {r.summary || r.akousma_id}
              </option>
            ))}
          </select>
        </label>
      </div>
      {records.error && <p role="alert">{records.error.message}</p>}
      {recordId && (
        <AccountResearch
          key={recordId}
          recordId={recordId}
          revision={revision}
          controls={(session, anchor) => (
            <Composer
              key={`${recordId}:${session?.id ?? "new"}`}
              anchor={anchor}
              session={session}
              onComplete={() => setRevision((v) => v + 1)}
            />
          )}
        />
      )}
      <Help summary="About research-informed accounts">
        <p>
          The initial account remains identifiable. A reasoning return can
          connect selected concepts or bibliography with that account, while
          acoustic claims, source ancestry, current uses and unresolved
          questions remain separate. A tool catalog entry is a research lead,
          not an executable capability.
        </p>
        <p>
          Private views clear on hidden pages, workspace changes and lease
          expiry. Nothing from this view is written to browser storage. Reading
          or selecting a source does not authorize a model call.
        </p>
      </Help>
    </section>
  );
}

export function ResearchWorkspace({ connected }: { connected: boolean }) {
  const workspace = useSyncExternalStore(
    subscribe,
    scopeIdentity,
    scopeIdentity,
  );
  return <WorkspaceBody key={workspace} connected={connected} />;
}
