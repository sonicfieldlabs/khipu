import { useCallback, useEffect, useRef, useState } from "react";
import {
  inscriptionApi,
  inspectionUrl,
  ownerScope,
  sourceFile,
  parseByteRanges,
  selectBytes,
  type InscriptionDetail,
  type InscriptionCapabilities,
  type ProfileState,
} from "./inscriptions";
import { MaterialTermsEditor } from "./MaterialTermsEditor";
import {
  ScopePicker,
  ByteSelection,
  AdoptedFiles,
  ContextBudget,
} from "./InscriptionControls";
import {
  usePrivateAction,
  usePrivateRead,
  usePrivateResult,
} from "./usePrivateRead";

type Provider = {
  id: string;
  name: string;
  enabled: boolean;
  available: boolean;
  authenticated: boolean | null;
  capabilities: string[];
  locality: string;
};
type Model = {
  id: string;
  name: string;
  capabilities: string[];
  context_window: number | null;
  metadata: Record<string, unknown>;
};
type Result = {
  text: string | null;
  persistence: string;
  execution: {
    record_ref: string;
    operation_ref: string;
    status: string;
    provider_called: boolean;
    applications: string[];
  };
  record: { outputs?: { kind: string }[] };
};

export function InscriptionsPanel() {
  const caps = usePrivateRead<InscriptionCapabilities>({
    key: "inscription-capabilities",
    load: (signal) => inscriptionApi("/inscriptions/capabilities", { signal }),
  });
  const providers = usePrivateRead<{ providers: Provider[] }>({
    key: "inscription-providers",
    load: (signal) => inscriptionApi("/inscriptions/providers", { signal }),
    interval: 10000,
  });
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const models = usePrivateRead<{ models: Model[] }>({
    key: "inscription-models:" + provider,
    enabled: !!provider,
    load: (signal) =>
      inscriptionApi(
        "/inscriptions/providers/" + encodeURIComponent(provider) + "/models",
        { signal },
      ),
    interval: 10000,
  });
  const [source, setSource] = useState<Awaited<
    ReturnType<typeof sourceFile>
  > | null>(null);
  const fileGeneration = useRef(0);
  const [fileError, setFileError] = useState("");
  const [form, setForm] = useState("text");
  const [mediaType, setMediaType] = useState("text/plain");
  const [sourceClass, setSourceClass] = useState("authored_work");
  const [termsRef, setTermsRef] = useState("owner:inscription-source");
  const [intent, setIntent] = useState("sound");
  const [workflow, setWorkflow] = useState("");
  const [scopeKind, setScopeKind] = useState("workspace");
  const [authority, setAuthority] = useState("");
  const [remember, setRemember] = useState(false);
  const [prepared, setPrepared] = useState<Record<string, unknown> | null>(
    null,
  );
  const [sourceRanges, setSourceRanges] = useState("");
  const [contextRanges, setContextRanges] = useState<Record<string, string>>(
    {},
  );
  const [accountRanges, setAccountRanges] = useState<Record<string, string>>(
    {},
  );
  const [search, setSearch] = useState(() => location.search);
  useEffect(() => {
    const sync = () => setSearch(location.search);
    window.addEventListener("popstate", sync);
    window.addEventListener("hashchange", sync);
    return () => {
      window.removeEventListener("popstate", sync);
      window.removeEventListener("hashchange", sync);
    };
  }, []);
  const params = new URLSearchParams(search);
  const returnId = params.get("return");
  const initialSourceRef = params.get("source");
  const [retainedRef, setRetainedRef] = useState(initialSourceRef ?? "");
  useEffect(() => {
    if (initialSourceRef !== null) setRetainedRef(initialSourceRef);
  }, [initialSourceRef, returnId]);
  const [contextBasis, setContextBasis] = useState("independent");
  const [accountRefs, setAccountRefs] = useState<string[]>([]);
  const [adoptedStatus, setAdoptedStatus] = useState<
    Record<string, { sha: string | null; error: string }>
  >({});
  const inspectAdoption = useCallback(
    (ref: string, sha: string | null, error: string) =>
      setAdoptedStatus((previous) =>
        previous[ref]?.sha === sha && previous[ref]?.error === error
          ? previous
          : { ...previous, [ref]: { sha, error } },
      ),
    [],
  );
  const prior = usePrivateRead<InscriptionDetail>({
    key: "return-detail:" + returnId,
    enabled: !!returnId,
    load: (signal) =>
      inscriptionApi(
        "/history/inscriptions/" + encodeURIComponent(returnId ?? ""),
        { signal },
      ),
  });
  const priorSource = prior.value?.artifacts.find(
    (item) =>
      item.representation.representation_id === retainedRef && item.available,
  );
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
  const action = usePrivateAction();
  const output = usePrivateResult<Result>();
  const outputKind =
    output.value?.record.outputs?.length === 1
      ? output.value.record.outputs[0].kind
      : undefined;
  useEffect(() => {
    const clear = () => {
      fileGeneration.current += 1;
      setSource(null);
      setPrepared(null);
      setProvider("");
      setModel("");
      setAuthority("");
      setRemember(false);
      setSourceRanges("");
      setContextRanges({});
      setAccountRanges({});
      setAccountRefs([]);
      setRetainedRef("");
      setContextBasis("independent");
      setWorkflow("");
      setScopeKind("workspace");
      setAdoptedStatus({});
    };
    window.addEventListener("khipu-workspace-change", clear);
    return () => window.removeEventListener("khipu-workspace-change", clear);
  }, []);
  async function prepareReturn() {
    if (!returnId || !priorSource) return;
    await action.run(async (signal) => {
      const value = await inscriptionApi(
        "/history/inscriptions/" + encodeURIComponent(returnId) + "/revisit",
        {
          signal,
          body: {
            representation_ref: retainedRef,
            context_basis: contextBasis,
            account_refs: accountRefs,
          },
        },
      );
      signal.throwIfAborted();
      setPrepared(value.request);
      setSource(null);
      setIntent("relisten");
      setRemember(false);
      setForm(priorSource.representation.form);
      setMediaType(priorSource.representation.media_type ?? "text/plain");
      setSourceClass(priorSource.representation.source_class);
      if (priorSource.representation.terms)
        setTermsRef(priorSource.representation.terms.ref);
    });
  }
  let selectionError = "";
  try {
    if (sourceRanges)
      selectBytes(
        (prepared ? priorSource?.text : source?.text) ?? "",
        sourceRanges,
      );
    Object.values(contextRanges).forEach(parseByteRanges);
    for (const identity of accountRefs) {
      const item = prior.value?.artifacts.find(
        (value) =>
          value.representation.representation_id === identity &&
          value.available,
      );
      if (!item || item.text === null)
        throw new Error(
          "Recheck current access to each selected prior account.",
        );
      selectBytes(item.text, accountRanges[identity] ?? "");
    }
  } catch (error) {
    selectionError = (error as Error).message;
  }
  const adoptionProblem = profiles.value?.active_adoptions
    .map(
      (item) =>
        adoptedStatus[item.adoption_ref]?.error ||
        (adoptedStatus[item.adoption_ref]?.sha !== item.document_sha256
          ? "Reinspect exact adopted file bytes before execution."
          : ""),
    )
    .find(Boolean);
  const reason = !caps.value
    ? "Connect the inscription owner."
    : !profiles.value
      ? "Recheck the current adoption state before execution."
      : scopeKind === "workflow" && !workflow
        ? "Name this workspace's workflow reference."
        : adoptionProblem
          ? adoptionProblem
          : selectionError
            ? selectionError
            : prepared && (!priorSource || !prior.value)
              ? "Reinspect the retained source before execution."
              : !source && !prepared
                ? "Select a file or prepare an exact retained return."
                : !provider || !model
                  ? "Select the provider and model explicitly."
                  : profiles.value?.active_adoptions.length && !authority
                    ? "Supply current authority for the adopted scope."
                    : "";
  return (
    <div className="inscription-workspace">
      <p>
        A text file or another registry can be primary listening material. Oída
        returns a completed account or textual work. Source bytes, received
        projections and outputs keep separate identities.
      </p>
      <section aria-labelledby="inscription-source">
        <h3 id="inscription-source">Input signal</h3>
        <label>
          Select a local inscription file
          <input
            type="file"
            disabled={!caps.value || action.busy}
            onChange={(event) => {
              const generation = ++fileGeneration.current;
              const file = event.target.files?.[0];
              setSource(null);
              setPrepared(null);
              setSourceRanges("");
              setFileError("");
              if (!file || !caps.value) return;
              void sourceFile(file, caps.value.max_source_bytes)
                .then((value) => {
                  if (fileGeneration.current === generation) setSource(value);
                })
                .catch((error: Error) => {
                  if (fileGeneration.current === generation)
                    setFileError(error.message);
                });
            }}
          />
        </label>
        {source && (
          <p className="mono">
            {source.name} · {source.byte_count} exact bytes
            <br />
            SHA-256 {source.sha256}
          </p>
        )}
        {returnId && (
          <section aria-label="Configure retained return">
            <h4>Original or descendant, with explicit prior context</h4>
            <a href={inspectionUrl(returnId)}>Inspect its prior operation</a>
            <label>
              Retained return source
              <select
                value={retainedRef}
                disabled={action.busy}
                onChange={(event) => {
                  setRetainedRef(event.target.value);
                  setPrepared(null);
                  setSourceRanges("");
                }}
              >
                <option value="">Select original or descendant</option>
                {prior.value?.artifacts
                  .filter(
                    (item) =>
                      item.representation.representation_id ===
                        prior.value?.primary_representation_ref ||
                      prior.value?.outputs.some(
                        (output) =>
                          output.representation_ref ===
                          item.representation.representation_id,
                      ),
                  )
                  .map((item) => (
                    <option
                      key={item.representation.representation_id}
                      value={item.representation.representation_id}
                      disabled={!item.available}
                    >
                      {item.representation.representation_id ===
                      prior.value?.primary_representation_ref
                        ? "Original"
                        : "Descendant " +
                          prior.value?.outputs.find(
                            (output) =>
                              output.representation_ref ===
                              item.representation.representation_id,
                          )?.kind}{" "}
                      · {item.representation.representation_id}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Return context
              <select
                value={contextBasis}
                disabled={action.busy}
                onChange={(event) => {
                  setContextBasis(event.target.value);
                  setAccountRefs([]);
                  setPrepared(null);
                  setAccountRanges({});
                }}
              >
                <option value="independent">
                  Independent · no prior accounts supplied
                </option>
                <option value="informed">
                  Informed · selected prior accounts
                </option>
                <option value="shared_analysis">
                  Shared analysis · explicit shared accounts
                </option>
                <option value="unknown">Unknown context basis</option>
              </select>
            </label>
            <p>
              These declarations concern supplied context. They do not establish
              independence from training or an authenticated multi-party swarm.
            </p>
            {contextBasis !== "independent" &&
              prior.value?.artifacts
                .filter(
                  (item) =>
                    prior.value?.outputs.some(
                      (output) =>
                        output.kind === "account" &&
                        output.representation_ref ===
                          item.representation.representation_id,
                    ) ||
                    prior.value?.record.extensions.earworm_representation.accesses.some(
                      (access) =>
                        access.role === "account" &&
                        access.representation_ref ===
                          item.representation.representation_id,
                    ),
                )
                .map((item) => {
                  const identity = item.representation.representation_id;
                  return (
                    <div key={identity}>
                      <label>
                        <input
                          type="checkbox"
                          disabled={!item.available || action.busy}
                          checked={accountRefs.includes(identity)}
                          onChange={(event) => {
                            setAccountRefs(
                              event.target.checked
                                ? [...accountRefs, identity]
                                : accountRefs.filter((ref) => ref !== identity),
                            );
                            setPrepared(null);
                          }}
                        />
                        Supply prior account · {identity} ·{" "}
                        {item.representation.artifact.byte_count} bytes
                      </label>
                      {accountRefs.includes(identity) && item.text !== null && (
                        <ByteSelection
                          text={item.text}
                          value={accountRanges[identity] ?? ""}
                          onChange={(value) => {
                            setAccountRanges({
                              ...accountRanges,
                              [identity]: value,
                            });
                            setPrepared(null);
                          }}
                          label={"Account " + identity}
                        />
                      )}
                    </div>
                  );
                })}
            {contextBasis !== "independent" &&
              contextBasis !== "unknown" &&
              !accountRefs.length && (
                <p role="status">
                  Choose at least one available prior account for this context
                  basis.
                </p>
              )}
            <button
              disabled={
                action.busy ||
                !priorSource ||
                ((contextBasis === "informed" ||
                  contextBasis === "shared_analysis") &&
                  !accountRefs.length)
              }
              onClick={() => void prepareReturn()}
            >
              Prepare exact return
            </button>
            {prior.error && <p role="alert">{prior.error.message}</p>}
          </section>
        )}
        {prepared && (
          <p className="mono">
            Prepared, no provider called · {String(prepared.source_ref)}
            <br />
            Retention is off until explicitly selected.
          </p>
        )}
        {prepared && priorSource && (
          <p className="mono">
            Original identity · {priorSource.representation.artifact.byte_count}{" "}
            bytes
            <br />
            SHA-256 {priorSource.representation.artifact.sha256}
          </p>
        )}
        {(prepared ? priorSource?.text : source?.text) != null && (
          <>
            {!["midi", "morse"].includes(
              prepared ? (priorSource?.representation.form ?? "") : form,
            ) ? (
              <ByteSelection
                text={(prepared ? priorSource?.text : source?.text) ?? ""}
                value={sourceRanges}
                onChange={setSourceRanges}
              />
            ) : (
              <details>
                <summary>
                  Read original inscription; owner supplies an explicit decoded
                  projection
                </summary>
                <pre>{(prepared ? priorSource?.text : source?.text) ?? ""}</pre>
              </details>
            )}
          </>
        )}
        {prepared && (
          <details>
            <summary>Inspect prepared source and context identities</summary>
            <pre>{JSON.stringify(prepared, null, 2)}</pre>
          </details>
        )}
        <div className="inscription-fields">
          <label>
            Representation form
            <select
              value={form}
              disabled={!!prepared}
              onChange={(event) => {
                setForm(event.target.value);
                setSourceRanges("");
                setMediaType(
                  event.target.value === "midi"
                    ? "audio/midi"
                    : event.target.value === "data"
                      ? "application/json"
                      : "text/plain",
                );
              }}
            >
              {Object.keys(caps.value?.conventions ?? { text: "" }).map(
                (item) => (
                  <option key={item}>{item}</option>
                ),
              )}
            </select>
          </label>
        </div>
        <details className="inscription-details">
          <summary>
            Details: media type, source class, terms and convention
          </summary>
          <div className="inscription-fields">
            <label>
              Media type
              <input
                value={mediaType}
                disabled={!!prepared}
                onChange={(event) => setMediaType(event.target.value)}
              />
            </label>
            <label>
              Source class
              <input
                value={sourceClass}
                disabled={!!prepared}
                onChange={(event) => setSourceClass(event.target.value)}
              />
            </label>
            <label>
              Source terms reference
              <input
                value={termsRef}
                disabled={!!prepared}
                onChange={(event) => setTermsRef(event.target.value)}
              />
            </label>
          </div>
          <p className="mono">
            Convention: {caps.value?.conventions[form] ?? "unavailable"}
          </p>
        </details>
        <small>
          MIDI is read as an event registry with authored ticks. Code stays
          inert. Markdown is preserved as UTF-8 text. No performance or acoustic
          capture is implied.
        </small>
        <MaterialTermsEditor key={termsRef} termsRef={termsRef} />
      </section>
      <section aria-labelledby="inscription-execution">
        <h3 id="inscription-execution">Listening and sounding</h3>
        <div className="inscription-fields">
          <label>
            Operation
            <select
              value={intent}
              disabled={!!prepared}
              onChange={(event) => setIntent(event.target.value)}
            >
              <option value="listen">Textual listening · account</option>
              <option value="sound">Textual sounding · finished work</option>
              {prepared && (
                <option value="relisten">Explicit return · account</option>
              )}
            </select>
          </label>
          <label>
            Provider
            <select
              value={provider}
              onChange={(event) => {
                setProvider(event.target.value);
                setModel("");
              }}
            >
              <option value="">Select provider</option>
              {providers.value?.providers
                .filter(
                  (item) =>
                    item.id !== "local_structured" &&
                    item.capabilities.includes("text"),
                )
                .map((item) => (
                  <option
                    key={item.id}
                    value={item.id}
                    disabled={
                      !item.enabled ||
                      !item.available ||
                      item.authenticated === false
                    }
                  >
                    {item.name} · {item.locality}
                    {!item.enabled
                      ? " · disabled"
                      : !item.available
                        ? " · unavailable"
                        : ""}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Model
            <select
              value={model}
              onChange={(event) => setModel(event.target.value)}
            >
              <option value="">Select model</option>
              {models.value?.models
                .filter((item) => item.capabilities.includes("text"))
                .map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                    {item.context_window
                      ? ` · ${item.context_window} token window`
                      : " · window unknown"}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Authority reference for adopted files
            <input
              value={authority}
              onChange={(event) => setAuthority(event.target.value)}
            />
          </label>
        </div>
        <ScopePicker
          kind={scopeKind}
          workflow={workflow}
          onChange={(kind, reference) => {
            setScopeKind(kind);
            setWorkflow(reference);
            setAuthority("");
            setContextRanges({});
          }}
        />
        <p className="mono">
          {scope.map((item) => item.kind + ":" + item.ref).join(" / ")}
        </p>
        {profiles.value?.active_adoptions.map((item) => (
          <p key={item.adoption_ref} className="mono">
            Adopted: {item.revision_ref}
            <br />
            {item.document_sha256}
          </p>
        ))}
        <AdoptedFiles
          adoptions={profiles.value?.active_adoptions ?? []}
          selections={contextRanges}
          onSelections={setContextRanges}
          execution
          onStatus={inspectAdoption}
        />
        <ContextBudget caps={caps.value} />
        <a href="/stack/listening-md">
          Inspect or change scoped LISTENING.md adoption
        </a>
        <label className="inscription-check">
          <input
            type="checkbox"
            checked={remember}
            onChange={(event) => setRemember(event.target.checked)}
          />
          Retain exact source, received context, output and provenance in shared
          memory
        </label>
        <small>
          Retention requires current uses for every input and adopted file. An
          external provider also requires external disclosure. Known model
          windows require qualified token framing.
        </small>
        <div className="inscription-actions">
          <button
            className="action-primary"
            disabled={action.busy || !!reason}
            onClick={() =>
              void action.run(async (signal) => {
                output.clear();
                const value = await inscriptionApi<Result>(
                  "/inscriptions/execute",
                  {
                    signal,
                    timeout: 180000,
                    body: {
                      ...(prepared ?? {
                        source: {
                          material_base64: source?.material_base64,
                          form,
                          media_type: mediaType,
                          source_class: sourceClass,
                          terms_ref: termsRef,
                        },
                      }),
                      intent,
                      provider_id: provider,
                      model_id: model,
                      scope_path: scope,
                      authority_ref: authority || null,
                      remember,
                      expected_profile_generation:
                        profiles.value?.state.generation,
                      selection: sourceRanges
                        ? selectBytes(
                            (prepared ? priorSource?.text : source?.text) ?? "",
                            sourceRanges,
                          ).selection
                        : null,
                      context_selections: Object.fromEntries(
                        Object.entries(contextRanges)
                          .filter(([, value]) => value.trim())
                          .map(([ref, value]) => [ref, parseByteRanges(value)]),
                      ),
                      ...(prepared
                        ? {
                            context_inputs: accountRefs.map((ref) => ({
                              representation_ref: ref,
                              role: "account",
                              ...(accountRanges[ref]?.trim()
                                ? {
                                    selection: parseByteRanges(
                                      accountRanges[ref],
                                    ),
                                  }
                                : {}),
                            })),
                          }
                        : {}),
                    },
                  },
                );
                signal.throwIfAborted();
                output.retain(value);
                await profiles.refresh();
              })
            }
          >
            {action.busy
              ? "Owner executing…"
              : intent === "sound"
                ? "Compose textual work"
                : "Read inscription"}
          </button>
          {reason && <small>{reason}</small>}
        </div>
      </section>
      {output.value && (
        <section aria-labelledby="inscription-result">
          <h3 id="inscription-result">
            {output.value.execution.status === "no_response"
              ? "Explicit non-response"
              : outputKind === "work"
                ? "Finished textual work"
                : outputKind === "account"
                  ? "Listening account"
                  : "Inscription result"}
          </h3>
          {output.value.text !== null && (
            <pre className="inscription-text">{output.value.text}</pre>
          )}
          <p className="mono">
            {output.value.execution.operation_ref} · {output.value.persistence}{" "}
            · {output.value.execution.applications.length} profile applications
          </p>
          {output.value.persistence === "retained" && (
            <div className="inscription-actions">
              <a href={inspectionUrl(output.value.execution.record_ref)}>
                Reopen exact artifacts in History
              </a>
              <a
                href={
                  "/station?mode=inscriptions&inscription=" +
                  encodeURIComponent(output.value.execution.record_ref)
                }
              >
                Read in Station
              </a>
            </div>
          )}
          <details>
            <summary>
              Inspect actual execution, context coverage and binding receipts
            </summary>
            <pre>{JSON.stringify(output.value, null, 2)}</pre>
          </details>
          <small>
            This immediate result expires from this view after 30 seconds.
            Retained artifacts can be reopened under current uses.
          </small>
        </section>
      )}
      {[
        fileError,
        action.error,
        caps.error?.message,
        providers.error?.message,
        models.error?.message,
        profiles.error?.message,
      ]
        .filter(Boolean)
        .map((message, index) => (
          <p role="alert" key={index}>
            {message}
          </p>
        ))}
    </div>
  );
}
