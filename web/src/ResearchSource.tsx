import { useEffect, useState } from "react";
import { ApiError, scoped } from "./api";
import { usePrivateAction, usePrivateResult } from "./usePrivateRead";
import {
  sourceData,
  sourceLink,
  checkedDiscovery,
  publicSelection,
  type ResearchSource as Source,
} from "./researchContext";
import { StatusChip } from "./ui";
const local = scoped(
  "/api/owner/research/local",
  "Local research is unavailable",
);
const publicApi = scoped(
  "/api/owner/sonicfield",
  "Public research is unavailable",
);

export function ResearchSource({
  source,
  onDenied,
}: {
  source: Source;
  onDenied?: () => void;
}) {
  const action = usePrivateAction();
  const fresh = usePrivateResult<Source>();
  const [withheld, setWithheld] = useState(false);
  useEffect(() => {
    fresh.clear();
    setWithheld(false);
  }, [source.reference, fresh.clear]);
  const data = sourceData(source);
  if (!data)
    return (
      <p role="status">
        Unsupported source contract. Source text is unavailable in this view.
      </p>
    );
  if (withheld)
    return (
      <p role="status">
        Source withheld under current access. Reopen the account to check
        permissions.
      </p>
    );
  const ref = data.ref;
  const record = ref.record;
  const passage = ref.passage;
  const current = fresh.value ? sourceData(fresh.value) : null;
  const originalHash =
    data.origin === "local" ? passage.excerpt_sha256 : ref.excerpt_sha256;
  const currentHash =
    current?.origin === "local"
      ? current.ref.passage.excerpt_sha256
      : current?.ref.excerpt_sha256;
  const url = sourceLink(record?.canonicalUrl);
  return (
    <article className="research-source" aria-label="Selected source passage">
      <h4>{data.title}</h4>
      <p>
        <StatusChip>
          {data.origin === "local" ? "Local passage" : record.identity.family}
        </StatusChip>{" "}
        <span className="mono break">{source.reference}</span>
      </p>
      {data.origin === "local" ? (
        <>
          <p>
            {passage.creators.join("; ")} · {passage.year}
          </p>
          <dl className="evidence-grid">
            <div>
              <dt>Edition</dt>
              <dd>{passage.edition}</dd>
            </div>
            <div>
              <dt>Original language</dt>
              <dd>{passage.language}</dd>
            </div>
            {passage.locator.printed_page != null && (
              <div>
                <dt>Printed page</dt>
                <dd>{passage.locator.printed_page}</dd>
              </div>
            )}
            {passage.locator.physical_sheet != null && (
              <div>
                <dt>PDF sheet</dt>
                <dd>{passage.locator.physical_sheet}</dd>
              </div>
            )}
            {passage.locator.member && (
              <div>
                <dt>EPUB locator</dt>
                <dd className="mono break">
                  {passage.locator.member} · document {passage.locator.document}{" "}
                  · segments {passage.locator.segments}
                </dd>
              </div>
            )}
            <div>
              <dt>Selected bytes</dt>
              <dd className="mono">
                {passage.start_byte}–{passage.end_byte} (end exclusive)
              </dd>
            </div>
            <div>
              <dt>Selected lines</dt>
              <dd>
                {passage.locator.first_line}–{passage.locator.last_line}
              </dd>
            </div>
          </dl>
          <p className="source-detail">{passage.locator.mapping_basis}</p>
          <h5>Original passage</h5>
          <pre className="research-excerpt" lang={passage.language}>
            {data.text}
          </pre>
          {passage.editorial_paraphrase && (
            <>
              <h5>Editorial paraphrase · {passage.editorial_language}</h5>
              <p lang={passage.editorial_language}>
                {passage.editorial_paraphrase}
              </p>
            </>
          )}
          <p className="source-detail">{passage.extraction_limit}</p>
          <p className="source-detail">
            Uses are owner-declared. This retained selection{" "}
            {ref.selection.allow_external
              ? "requested external disclosure"
              : "was local-only"}
            ; current permissions are checked by the owner.
          </p>
        </>
      ) : (
        <>
          <dl className="evidence-grid">
            <div>
              <dt>Content</dt>
              <dd>
                {record.content.kind} · {record.content.level}
              </dd>
            </div>
            <div>
              <dt>Language</dt>
              <dd>
                {record.contentLanguage ?? "unknown"} · {record.languageStatus};
                requested {record.requestedLocale}
              </dd>
            </div>
            <div>
              <dt>Rights</dt>
              <dd>{record.rights.status}</dd>
            </div>
            <div>
              <dt>Source modified</dt>
              <dd>{record.modifiedAt ?? "unknown"}</dd>
            </div>
            <div>
              <dt>Retrieved</dt>
              <dd>{record.retrieval.retrievedAt}</dd>
            </div>
            <div>
              <dt>Validated</dt>
              <dd>{record.retrieval.validatedAt ?? "unknown"}</dd>
            </div>
          </dl>
          {url && (
            <a href={url} target="_blank" rel="noreferrer">
              Open canonical source ↗
            </a>
          )}
          <h5>Returned text</h5>
          <pre
            className="research-excerpt"
            lang={record.contentLanguage ?? undefined}
          >
            {data.text || "No source text returned."}
          </pre>
          <p className="source-detail">
            {record.content.availableCharacters} available characters;{" "}
            {record.content.truncated
              ? "returned excerpt is truncated"
              : "API reports no truncation"}
            . Bibliographic text is not a read paper.
          </p>
          {record.identity.family === "tools" && (
            <p className="source-detail">
              Catalog lead only. Installation, executable capability and
              listening qualification are not established by this record.
            </p>
          )}
        </>
      )}
      <p className="source-detail">
        Ancestry: {data.ancestry?.status ?? "unknown"} · review{" "}
        {data.ancestry?.review ?? "unreviewed"}.
      </p>
      {data.ancestry?.source_group && (
        <p className="mono break">
          Source group · {data.ancestry.source_group}
        </p>
      )}
      {!!data.ancestry?.derived_from?.length && (
        <p className="mono break">
          Derived from · {data.ancestry.derived_from.join("; ")}
        </p>
      )}
      <p className="source-detail">
        Shared ancestry and repeated citations do not establish independent
        confirmation.
      </p>
      <details>
        <summary>Inspect source identities and retained receipt</summary>
        <dl>
          <dt>Excerpt SHA-256</dt>
          <dd className="mono break">{originalHash}</dd>
          <dt>Snapshot SHA-256</dt>
          <dd className="mono break">{ref.snapshot_sha256}</dd>
        </dl>
        <pre>{JSON.stringify(ref, null, 2)}</pre>
      </details>
      <button
        type="button"
        disabled={action.busy}
        onClick={() =>
          void action.run(async (signal) => {
            try {
              if (data.origin === "local") {
                const value = await local("/read", {
                  body: ref.selection,
                  signal,
                });
                signal.throwIfAborted();
                fresh.retain({
                  kind: "local_passage",
                  reference: value.reference_ref,
                  local_reference: value,
                });
              } else {
                const value = checkedDiscovery(
                  await publicApi("/record", {
                    body: publicSelection(source),
                    signal,
                  }),
                );
                if (!value.discovery.ok || !value.references[0])
                  throw new Error(
                    value.discovery.error?.message ||
                      "Current public source is unavailable.",
                  );
                signal.throwIfAborted();
                const valueRef = value.references[0];
                fresh.retain({
                  kind: "sonicfield",
                  reference: valueRef.reference_ref,
                  research_reference: valueRef,
                });
              }
            } catch (error) {
              if (
                data.origin === "local" &&
                error instanceof ApiError &&
                [401, 403, 404, 423].includes(error.status)
              ) {
                setWithheld(true);
                fresh.clear();
                onDenied?.();
              }
              throw error;
            }
          })
        }
      >
        {action.busy
          ? "Checking current source…"
          : "Check current source version"}
      </button>
      {action.error && <p role="alert">{action.error}</p>}
      {current && (
        <div role="status">
          <p>
            {currentHash === originalHash
              ? "Current text digest matches the retained excerpt. Retrieval metadata may differ."
              : "Current source text changed. The retained excerpt above remains the earlier version; a new exposure requires a new selection."}
          </p>
          <details>
            <summary>Read current version separately</summary>
            <pre className="research-excerpt">{current.text}</pre>
          </details>
        </div>
      )}
    </article>
  );
}
