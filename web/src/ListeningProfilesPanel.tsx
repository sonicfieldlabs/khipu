import { useEffect, useState } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import { registerUnsavedDraft } from "./draftGuards";
import {
  inscriptionApi,
  ownerScope,
  type InscriptionCapabilities,
  type ProfileDocument,
  type ProfileState,
} from "./inscriptions";
import { MaterialTermsEditor } from "./MaterialTermsEditor";
import {
  ScopePicker,
  AdoptedFiles,
  ContextBudget,
} from "./InscriptionControls";
import {
  usePrivateAction,
  usePrivateRead,
  usePrivateResult,
} from "./usePrivateRead";

export function ListeningProfilesPanel() {
  const caps = usePrivateRead<InscriptionCapabilities>({
    key: "inscription-capabilities",
    load: (signal) => inscriptionApi("/inscriptions/capabilities", { signal }),
  });
  const [workflow, setWorkflow] = useState("");
  const [scopeKind, setScopeKind] = useState("workspace");
  const scope = caps.value
    ? ownerScope(caps.value, scopeKind === "workflow" ? workflow : "")
    : [];
  const profiles = usePrivateRead<ProfileState>({
    key: "profiles:" + JSON.stringify(scope),
    enabled: !!caps.value,
    load: (signal) =>
      inscriptionApi(
        "/listening-profiles?" +
          new URLSearchParams({ scope_path: JSON.stringify(scope) }),
        { signal },
      ),
  });
  const [documentId, setDocumentId] = useState("owner:LISTENING.md");
  const [text, setText] = useState("");
  const [saved, setSaved] = useState<{ sha256: string; text: string } | null>(
    null,
  );
  const [draftParent, setDraftParent] = useState<{
    revision_ref: string;
    document_id: string;
  } | null>(null);
  const [termsRef, setTermsRef] = useState("owner:listening-file");
  const [preset, setPreset] = useState("minimal");
  const [selectedRevisionRef, setSelectedRevisionRef] = useState("");
  const [authorityRef, setAuthorityRef] = useState("");
  const [basis, setBasis] = useState("");
  const [notice, setNotice] = useState("");
  const [revoking, setRevoking] = useState(false);
  const revision = usePrivateResult<{
    document: ProfileDocument;
    profile: unknown;
    text?: string;
  }>();
  const action = usePrivateAction();
  const dirty = text !== (saved?.text ?? "");
  const current = profiles.value?.active_adoptions.find(
    (item) => JSON.stringify(item.scope_path) === JSON.stringify(scope),
  );
  useEffect(
    () => (dirty ? registerUnsavedDraft("Full LISTENING.md draft") : undefined),
    [dirty],
  );
  useEffect(() => {
    const clear = () => {
      setText("");
      setSaved(null);
      setDraftParent(null);
      setSelectedRevisionRef("");
      setAuthorityRef("");
      setNotice("");
      setWorkflow("");
      setScopeKind("workspace");
      revision.clear();
    };
    window.addEventListener("khipu-workspace-change", clear);
    return () => window.removeEventListener("khipu-workspace-change", clear);
  }, [revision.clear]);
  const updateRevision = async (path: string, body?: unknown) => {
    await action.run(async (signal) => {
      revision.clear();
      setNotice("");
      let value = await inscriptionApi(path, { body, signal });
      if (value.text === undefined)
        value = await inscriptionApi(
          "/listening-profiles/revisions/" +
            encodeURIComponent(value.document.revision_ref),
          { signal },
        );
      signal.throwIfAborted();
      revision.retain(value);
      setSelectedRevisionRef(value.document.revision_ref);
      if (path === "/listening-profiles/revisions")
        setDraftParent(value.document);
      setTermsRef(value.document.terms_ref);
      setNotice(
        "Full revision available for inspection. It has not been adopted by this action.",
      );
    });
  };
  return (
    <div className="inscription-workspace">
      <p>
        Write a full file, freeze its exact revision, then adopt it for a
        declared scope. Draft edits leave the active revision unchanged.
      </p>
      {caps.error && <p role="alert">{caps.error.message}</p>}
      <section aria-labelledby="profile-authoring">
        <h3 id="profile-authoring">Authoring</h3>
        <div className="inscription-fields">
          <label>
            Canonical direction
            <select
              value={preset}
              onChange={(event) => setPreset(event.target.value)}
            >
              {[
                "minimal",
                "research",
                "phantom-acoustics",
                "covenant",
                "swarm",
              ].map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
          <button
            disabled={action.busy}
            onClick={() =>
              void updateRevision("/listening-profiles/presets/" + preset, {})
            }
          >
            Import frozen example
          </button>
          {selectedRevisionRef && (
            <button
              disabled={action.busy}
              onClick={() =>
                void updateRevision(
                  "/listening-profiles/revisions/" +
                    encodeURIComponent(selectedRevisionRef),
                )
              }
            >
              Reinspect selected revision
            </button>
          )}
        </div>
        {selectedRevisionRef && !revision.value && (
          <p role="status">
            Inspection expired. Reinspect {selectedRevisionRef} before adoption;
            the draft remains available.
          </p>
        )}
        {revision.value && (
          <div className="inscription-revision">
            <p className="mono">
              {revision.value.document.revision_ref} ·{" "}
              {revision.value.document.byte_count} bytes
              <br />
              SHA-256 {revision.value.document.sha256}
            </p>
            <details>
              <summary>Inspect complete frozen file and controls</summary>
              <pre>{revision.value.text ?? text}</pre>
              <pre>{JSON.stringify(revision.value.profile, null, 2)}</pre>
            </details>
            <button
              disabled={action.busy || dirty}
              onClick={() => {
                setText(revision.value?.text ?? text);
                setSaved(null);
                if (revision.value) setDraftParent(revision.value.document);
              }}
            >
              Use as a new draft
            </button>
            <small>
              Canonical parties in covenant and swarm examples are illustrative
              until an authenticated agreement supplies them.
            </small>
          </div>
        )}
        <div className="inscription-fields">
          <label>
            Draft identity
            <input
              value={documentId}
              onChange={(event) => {
                setDocumentId(event.target.value);
                setSaved(null);
              }}
            />
          </label>
          <label>
            Draft material terms
            <input
              value={termsRef}
              onChange={(event) => setTermsRef(event.target.value)}
            />
          </label>
        </div>
        <label>
          Complete LISTENING.md draft
          <textarea
            rows={14}
            value={text}
            onChange={(event) => setText(event.target.value)}
            spellCheck={false}
          />
        </label>
        <small>
          {new TextEncoder().encode(text).byteLength} bytes · complete UTF-8
          file · one MiB limit
        </small>
        <div className="inscription-actions">
          <button
            disabled={action.busy || !documentId || !caps.value}
            onClick={() =>
              void action.run(async (signal) => {
                const value = await inscriptionApi(
                  "/listening-profiles/drafts",
                  {
                    method: "PUT",
                    signal,
                    body: {
                      document_id: documentId,
                      text,
                      expected_sha256: saved?.sha256 ?? null,
                    },
                  },
                );
                signal.throwIfAborted();
                setSaved({ sha256: value.sha256, text });
                setNotice("Draft saved. Adoption remains unchanged.");
              })
            }
          >
            Save draft
          </button>
          <button
            disabled={action.busy || dirty || !documentId}
            onClick={() =>
              void action.run(async (signal) => {
                const value = await inscriptionApi(
                  "/listening-profiles/drafts/" +
                    encodeURIComponent(documentId),
                  { signal },
                );
                signal.throwIfAborted();
                setSaved({ sha256: value.sha256, text: value.text });
                setText(value.text);
                setDraftParent(null);
              })
            }
          >
            Load saved draft
          </button>
          <button
            disabled={
              action.busy || !saved || dirty || !caps.value || !termsRef
            }
            onClick={() =>
              void updateRevision("/listening-profiles/revisions", {
                document_id: documentId,
                expected_sha256: saved?.sha256,
                authors: [caps.value?.actor_ref],
                terms_ref: termsRef,
                ...(draftParent
                  ? {
                      previous_revision: draftParent.revision_ref,
                      fork: draftParent.document_id !== documentId,
                    }
                  : {}),
              })
            }
          >
            Freeze saved revision
          </button>
        </div>
        <MaterialTermsEditor
          key={revision.value?.document.terms_ref ?? termsRef}
          termsRef={revision.value?.document.terms_ref ?? termsRef}
        />
      </section>
      <section aria-labelledby="profile-adoption">
        <h3 id="profile-adoption">Operational adoption</h3>
        <p>
          Declaring authority, adopting a revision and revoking an adoption
          require access on this computer.
        </p>
        <ScopePicker
          kind={scopeKind}
          workflow={workflow}
          onChange={(kind, reference) => {
            setScopeKind(kind);
            setWorkflow(reference);
            setAuthorityRef("");
          }}
        />
        <p className="mono">
          {scope.map((item) => item.kind + ":" + item.ref).join(" / ")}
          <br />
          Lifecycle generation{" "}
          {profiles.value?.state.generation ?? "unavailable"}
        </p>
        <label>
          Basis for scoped authority
          <textarea
            rows={2}
            value={basis}
            onChange={(event) => setBasis(event.target.value)}
          />
        </label>
        <button
          disabled={
            action.busy ||
            !caps.value ||
            !basis ||
            (scopeKind === "workflow" && !workflow)
          }
          onClick={() =>
            void action.run(async (signal) => {
              const value = await inscriptionApi(
                "/listening-profiles/authorities",
                {
                  signal,
                  body: {
                    scope_path: scope,
                    party_refs: [caps.value?.actor_ref],
                    actions: ["adopt", "apply", "replace", "revoke"],
                    basis,
                  },
                },
              );
              signal.throwIfAborted();
              setAuthorityRef(value.authority_ref);
              setNotice(
                "Owner authority declared for this scope. No file was adopted.",
              );
            })
          }
        >
          Declare scoped authority
        </button>
        <label>
          Current authority reference
          <input
            value={authorityRef}
            onChange={(event) => setAuthorityRef(event.target.value)}
          />
        </label>
        <div className="inscription-actions">
          <button
            disabled={
              action.busy ||
              !revision.value ||
              !authorityRef ||
              !profiles.value ||
              !caps.value ||
              (scopeKind === "workflow" && !workflow)
            }
            onClick={() =>
              void action.run(async (signal) => {
                const value = await inscriptionApi(
                  "/listening-profiles/adoptions",
                  {
                    signal,
                    body: {
                      revision_ref: revision.value?.document.revision_ref,
                      scope_path: scope,
                      party_refs: [caps.value?.actor_ref],
                      authority_ref: authorityRef,
                      expected_generation: profiles.value?.state.generation,
                      ...(current ? { replace_ref: current.adoption_ref } : {}),
                    },
                  },
                );
                signal.throwIfAborted();
                await profiles.refresh();
                setNotice("Adopted exact revision: " + value.revision_ref);
              })
            }
          >
            {current
              ? "Replace with inspected revision"
              : "Adopt inspected revision"}
          </button>
          <button
            disabled={action.busy || !current || !authorityRef}
            onClick={() => setRevoking(true)}
          >
            Revoke this scope's adoption
          </button>
        </div>
        {profiles.value?.active_adoptions.map((item) => (
          <p key={item.adoption_ref} className="mono">
            {item.scope_path.length < scope.length ? "Inherited" : "Active"}:{" "}
            {item.revision_ref}
            <br />
            {item.adoption_ref}
            <br />
            SHA-256 {item.document_sha256}
          </p>
        ))}
        {!profiles.value?.active_adoptions.length && (
          <p>No active full-file adoption in this scope.</p>
        )}
        <AdoptedFiles
          adoptions={profiles.value?.active_adoptions ?? []}
          draft={text}
        />
        <ContextBudget caps={caps.value} />
        {profiles.error && <p role="alert">{profiles.error.message}</p>}
        <details>
          <summary>Inspect adoption lifecycle and application receipts</summary>
          <pre>{JSON.stringify(profiles.value?.state ?? null, null, 2)}</pre>
        </details>
      </section>
      {revoking && current && (
        <ConfirmDialog
          title="Revoke this LISTENING.md adoption?"
          confirm="Revoke adoption"
          onCancel={() => setRevoking(false)}
          onConfirm={() => {
            setRevoking(false);
            void action.run(async (signal) => {
              await inscriptionApi(
                "/listening-profiles/adoptions/" +
                  encodeURIComponent(current.adoption_ref) +
                  "/revoke",
                {
                  signal,
                  body: {
                    authority_ref: authorityRef,
                    expected_generation: profiles.value?.state.generation,
                  },
                },
              );
              await profiles.refresh();
              setNotice(
                "Adoption revoked for future operations. Earlier records keep their binding.",
              );
            });
          }}
        >
          <p>
            {current.revision_ref} will stop applying at this scope. Earlier
            execution receipts remain intact.
          </p>
        </ConfirmDialog>
      )}
      {notice && <p role="status">{notice}</p>}
      {action.error && <p role="alert">{action.error}</p>}
    </div>
  );
}
