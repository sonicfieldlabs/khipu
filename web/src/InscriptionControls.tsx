import { useEffect } from "react";
import {
  inscriptionApi,
  selectBytes,
  type Adoption,
  type InscriptionCapabilities,
  type RevisionDetail,
} from "./inscriptions";
import { usePrivateRead } from "./usePrivateRead";

export function ScopePicker({
  kind,
  workflow,
  onChange,
}: {
  kind: string;
  workflow: string;
  onChange: (kind: string, workflow: string) => void;
}) {
  return (
    <div className="inscription-fields">
      <label>
        File scope
        <select
          value={kind}
          onChange={(event) => onChange(event.target.value, workflow)}
        >
          <option value="workspace">This workspace</option>
          <option value="workflow">Named workflow in this workspace</option>
        </select>
      </label>
      {kind === "workflow" && (
        <label>
          Workflow reference
          <input
            value={workflow}
            onChange={(event) => onChange(kind, event.target.value)}
          />
        </label>
      )}
      <small>
        Workflow references identify an owner-declared process. Run and swarm
        scopes need an authenticated coordinator identity, lifetime and
        participants; this host has no adapter for them. Invocation identities
        are assigned by the owner.
      </small>
    </div>
  );
}

export function ByteSelection({
  text,
  value,
  onChange,
  label = "Source",
}: {
  text: string;
  value: string;
  onChange: (value: string) => void;
  label?: string;
}) {
  let result: ReturnType<typeof selectBytes> | null = null,
    error = "";
  try {
    result = selectBytes(text, value);
  } catch (caught) {
    error = (caught as Error).message;
  }
  return (
    <div className="inscription-selection">
      <label>
        {label} byte ranges
        <input
          value={value}
          placeholder="Full file, or 0:32,40:80"
          onChange={(event) => onChange(event.target.value)}
        />
      </label>
      <small>
        Zero-based UTF-8 byte offsets; end is exclusive. Empty means the full
        file. Selected ranges are concatenated without added separators. The
        original identity stays intact.
      </small>
      {error ? (
        <p role="alert">{error}</p>
      ) : (
        <details>
          <summary>
            Inspect exact {label.toLowerCase()} supplied · {result?.byteCount}{" "}
            bytes
          </summary>
          <p>
            {result?.selection
              ? JSON.stringify(result.selection)
              : "Complete original bytes"}
          </p>
          <pre className="inscription-text">{result?.text}</pre>
        </details>
      )}
    </div>
  );
}

function AdoptedFile({
  adoption,
  ranges,
  onRanges,
  draft,
  execution,
  onStatus,
}: {
  adoption: Adoption;
  ranges: string;
  onRanges?: (value: string) => void;
  draft?: string;
  execution?: boolean;
  onStatus?: (ref: string, sha: string | null, error: string) => void;
}) {
  const read = usePrivateRead<RevisionDetail>({
    key:
      "adopted-file:" + adoption.adoption_ref + ":" + adoption.document_sha256,
    load: async (signal) => {
      const value = await inscriptionApi<RevisionDetail>(
        "/listening-profiles/revisions/" +
          encodeURIComponent(adoption.revision_ref),
        { signal },
      );
      if (value.document.sha256 !== adoption.document_sha256)
        throw new Error("Adopted revision identity changed.");
      return value;
    },
  });
  const current = read.value;
  let selectionError = "";
  try {
    if (current && execution) selectBytes(current.text, ranges);
  } catch (error) {
    selectionError = (error as Error).message;
  }
  useEffect(() => {
    onStatus?.(
      adoption.adoption_ref,
      current?.document.sha256 ?? null,
      selectionError || read.error?.message || "",
    );
  }, [
    onStatus,
    adoption.adoption_ref,
    current?.document.sha256,
    selectionError,
    read.error?.message,
  ]);
  return (
    <article className="inscription-artifact">
      <h4>
        Adopted file ·{" "}
        {adoption.scope_path
          .map((item) => item.kind + ":" + item.ref)
          .join(" / ")}
      </h4>
      <p className="mono">
        {adoption.revision_ref}
        <br />
        SHA-256 {adoption.document_sha256}
      </p>
      {current && (
        <>
          {draft !== undefined && (
            <p>
              {draft === current.text
                ? "The draft and adopted file have identical UTF-8 bytes."
                : "The draft differs from the adopted file. Draft edits do not replace the active revision."}
            </p>
          )}
          <details>
            <summary>
              Read complete adopted file and executable controls ·{" "}
              {current.document.byte_count} bytes
            </summary>
            <pre className="inscription-text">{current.text}</pre>
            <pre>{JSON.stringify(current.profile, null, 2)}</pre>
          </details>
          {execution && onRanges && (
            <ByteSelection
              text={current.text}
              value={ranges}
              onChange={onRanges}
              label={"Adopted " + adoption.adoption_ref}
            />
          )}
        </>
      )}
      {read.error && <p role="alert">{read.error.message}</p>}
      {!current && !read.loading && (
        <p>
          Current adopted bytes are unavailable. Recheck access before
          execution.
        </p>
      )}
    </article>
  );
}

export function AdoptedFiles({
  adoptions,
  selections = {},
  onSelections,
  draft,
  execution = false,
  onStatus,
}: {
  adoptions: Adoption[];
  selections?: Record<string, string>;
  onSelections?: (value: Record<string, string>) => void;
  draft?: string;
  execution?: boolean;
  onStatus?: (ref: string, sha: string | null, error: string) => void;
}) {
  return (
    <>
      {adoptions.map((adoption) => (
        <AdoptedFile
          key={adoption.adoption_ref}
          adoption={adoption}
          ranges={selections[adoption.adoption_ref] ?? ""}
          onRanges={
            onSelections
              ? (value) =>
                  onSelections({
                    ...selections,
                    [adoption.adoption_ref]: value,
                  })
              : undefined
          }
          draft={draft}
          execution={execution}
          onStatus={onStatus}
        />
      ))}
    </>
  );
}

export function ContextBudget({
  caps,
}: {
  caps: InscriptionCapabilities | null;
}) {
  return (
    <details>
      <summary>Host controls and context budget</summary>
      <p>
        Adopted file context: {caps?.max_context_bytes ?? "unknown"} bytes.
        Complete prompt: {caps?.max_prompt_bytes ?? "unknown"} bytes. No input
        is silently shortened.
      </p>
      <p>
        Token budget:{" "}
        {caps?.token_budget ??
          "Provider dependent; a qualified counter is required for a known model window."}
      </p>
      <p>
        Only the controls listed below are executable. Other file prose is
        supplied as a commitment. Unknown controls, missing authority,
        unsupported source conventions and insufficient budget are refused
        before provider execution.
      </p>
      <pre>
        {caps?.supported_controls?.join("\n") ??
          "Read the current owner capabilities to inspect supported controls."}
      </pre>
    </details>
  );
}
