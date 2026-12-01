/** Optional owner research views. Unsupported source contracts never become legacy prose. */
export type ResearchSource = {
  kind: string;
  reference?: string;
  research_reference?: Record<string, any>;
  local_reference?: Record<string, any>;
  title?: string;
  text?: string;
};
export type Account = {
  reference: string;
  title?: string;
  summary?: string;
  acoustic_access: string;
  claims: {
    category: string;
    statement: string;
    source?: string;
    confidence?: string;
  }[];
};
export type ResearchTurn = {
  id: string;
  turn_sha256: string;
  question: string;
  answer: string;
  created_at: string;
  answer_blocks?: {
    kind: string;
    claim_scope?: "acoustic" | "source_report";
    text: string;
    evidence_refs: string[];
  }[];
  uncertainties?: string[];
  hypotheses?: {
    statement?: string;
    text?: string;
    evidence_refs?: string[];
  }[];
  reasoner?: { provider_id: string; model_id?: string; locality?: string };
  fallback?: {
    used?: boolean;
    from_provider_id?: string;
    to_provider_id?: string;
  } | null;
  research?: {
    sources?: ResearchSource[];
    exposure?: Exposure;
    local_exposure?: Exposure;
    comparison?: Record<string, any>;
    retrieval_notes?: string[];
    public_retrieval?: unknown[];
    recipe_execution?: Record<string, any>;
  };
  relisten?: unknown;
};
export type Exposure = {
  contract: string;
  subject_ref: string;
  context_basis: string;
  reference_refs: string[];
  prepared_reference_refs?: string[] | null;
  withheld_reference_refs?: string[] | null;
  delivery_basis?: string;
};
export type ResearchSession = {
  contract: "oida/research-session/v1";
  id: string;
  record_id: string;
  initial_account: Account;
  initial_record_sha256?: string;
  current_record_sha256: string;
  anchor_state: string;
  turns: ResearchTurn[];
};
export type ResearchRecord = {
  contract: "oida/research-record/v1";
  record_id: string;
  record_sha256: string;
  initial_account: Account;
  sessions: {
    id: string;
    updated_at: string;
    turn_count: number;
    title: string;
  }[];
  has_more: boolean;
  coverage: string;
  jobs?: { id: string; status: string; conversation_id?: string }[];
  acoustic_returns?: { event_id: string; sha256: string; basis: string }[];
};
export type DiscoveryResult = {
  contract: "oida/sonicfield-result/v1";
  outcome: string;
  references: Record<string, any>[];
  discovery: {
    ok: boolean;
    data: Record<string, any> | null;
    error: { code: string; message: string } | null;
  };
};
export const validRecordId = (value: string) =>
  /^[A-Za-z0-9_:-]{1,100}$/.test(value);
export function checkedRecord(value: ResearchRecord, expected: string) {
  if (
    value?.contract !== "oida/research-record/v1" ||
    value.record_id !== expected ||
    !Array.isArray(value.sessions) ||
    !value.initial_account ||
    !Array.isArray(value.initial_account.claims)
  )
    throw new Error("The owner returned an incompatible research account.");
  return value;
}
export function checkedSession(
  value: ResearchSession,
  record: string,
  identifier: string,
) {
  if (
    value?.contract !== "oida/research-session/v1" ||
    value.record_id !== record ||
    value.id !== identifier ||
    !Array.isArray(value.turns) ||
    value.turns.length > 50 ||
    !value.initial_account ||
    !Array.isArray(value.initial_account.claims)
  )
    throw new Error(
      "The owner returned an incompatible research conversation.",
    );
  return value;
}
export function checkedDiscovery(value: DiscoveryResult) {
  if (
    value?.contract !== "oida/sonicfield-result/v1" ||
    !Array.isArray(value.references) ||
    value.references.length > 5 ||
    typeof value.discovery?.ok !== "boolean"
  )
    throw new Error("The owner returned an incompatible public retrieval.");
  return value;
}
export function sourceData(source: ResearchSource) {
  if (source.kind === "sonicfield") {
    const ref = source.research_reference;
    if (
      ref?.contract !== "oida/research-reference/v1" ||
      ref.reference_ref !== source.reference ||
      !ref.record?.identity ||
      !ref.record?.content ||
      typeof ref.record.title !== "string" ||
      !ref.record.retrieval ||
      !ref.record.rights
    )
      return null;
    return {
      origin: "public" as const,
      ref,
      title: String(ref.record.title),
      text: String(ref.record.content.text ?? ""),
      ancestry: ref.ancestry,
    };
  }
  if (source.kind === "local_passage") {
    const ref = source.local_reference;
    if (
      ref?.contract !== "oida/local-passage/v1" ||
      ref.reference_ref !== source.reference ||
      !ref.passage ||
      !ref.selection ||
      typeof ref.excerpt !== "string" ||
      !ref.passage.locator ||
      !Array.isArray(ref.passage.creators) ||
      typeof ref.passage.title !== "string"
    )
      return null;
    return {
      origin: "local" as const,
      ref,
      title: String(ref.passage.title),
      text: ref.excerpt as string,
      ancestry: ref.passage.ancestry,
    };
  }
  return null;
}
export function publicSelection(source: ResearchSource) {
  const data = sourceData(source);
  if (data?.origin !== "public")
    throw new Error("Select a supported public record.");
  const record = data.ref.record;
  return {
    family: record.identity.family,
    slug: record.identity.slug,
    expectedId: record.identity.id,
    locale: record.requestedLocale,
  };
}
export function sourceLink(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) &&
      !url.username &&
      !url.password
      ? url.href
      : undefined;
  } catch {
    return undefined;
  }
}
export const sourceKey = (source: ResearchSource) => {
  const data = sourceData(source);
  return data?.origin === "public"
    ? `public:${data.ref.record.identity.family}:${data.ref.record.identity.id}`
    : data?.origin === "local"
      ? `local:${data.ref.passage.passage_id}`
      : "unsupported";
};
export function exposureState(
  turn: ResearchTurn,
  reference: string,
  subject?: string,
) {
  const exposure = reference.startsWith("lpref:")
    ? turn.research?.local_exposure
    : turn.research?.exposure;
  const expected = reference.startsWith("lpref:")
    ? "oida/local-context/v1"
    : "oida/research-context/v1";
  if (
    !exposure ||
    exposure.contract !== expected ||
    typeof exposure.subject_ref !== "string" ||
    (subject !== undefined && exposure.subject_ref !== subject) ||
    !Array.isArray(exposure.reference_refs) ||
    !exposure.reference_refs.includes(reference) ||
    new Set(exposure.reference_refs).size !== exposure.reference_refs.length
  )
    return "Exposure unknown";
  const prepared = exposure.prepared_reference_refs;
  const withheld = exposure.withheld_reference_refs;
  if (prepared == null && withheld == null)
    return exposure.context_basis === "selected_context"
      ? "Selected context; preparation unknown"
      : "Exposure unknown";
  if (
    !Array.isArray(prepared) ||
    !Array.isArray(withheld) ||
    prepared.some((ref) => withheld.includes(ref)) ||
    new Set([...prepared, ...withheld]).size !==
      exposure.reference_refs.length ||
    prepared.length + withheld.length !== exposure.reference_refs.length ||
    [...prepared, ...withheld].some(
      (ref) => !exposure.reference_refs.includes(ref),
    ) ||
    exposure.context_basis !==
      (prepared.length ? "informed_context" : "selected_context")
  )
    return "Exposure unknown";
  if (prepared.includes(reference)) return "Prepared context";
  if (withheld.includes(reference)) return "Withheld from prompt";
  return "Selected context; preparation unknown";
}
export type Statement = { text: string; category: string; refs: string[] };
export const accountStatements = (account: Account): Statement[] =>
  account.claims.length
    ? account.claims.map((c) => ({
        text: c.statement,
        category: c.category,
        refs: [],
      }))
    : account.summary
      ? [{ text: account.summary, category: "retained summary", refs: [] }]
      : [];
export const turnStatements = (turn: ResearchTurn): Statement[] =>
  turn.answer_blocks?.length
    ? turn.answer_blocks.map((b) => ({
        text: b.text,
        category: b.claim_scope === "source_report" ? "source report" : b.kind,
        refs: b.evidence_refs ?? [],
      }))
    : [{ text: turn.answer, category: "legacy answer", refs: [] }];
export function statementChanges(before: Statement[], after: Statement[]) {
  const earlier = new Set(before.map((s) => s.text.trim()));
  const later = new Set(after.map((s) => s.text.trim()));
  return {
    unchanged: after.filter((s) => earlier.has(s.text.trim())),
    earlierOnly: before.filter((s) => !later.has(s.text.trim())),
    laterOnly: after.filter((s) => !earlier.has(s.text.trim())),
  };
}
