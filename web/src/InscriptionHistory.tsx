import { useEffect, useState } from "react";
import { request } from "./api";
import {
  inscriptionApi,
  inspectionUrl,
  type InscriptionDetail,
  type RecordPage,
} from "./inscriptions";
import {
  usePrivateAction,
  usePrivateRead,
  usePrivateResult,
} from "./usePrivateRead";

export function InscriptionHistory({
  selected = "",
  station = false,
}: {
  selected?: string;
  station?: boolean;
}) {
  const [chosen, setChosen] = useState(selected);
  const [cursor, setCursor] = useState("");
  const [query, setQuery] = useState("");
  const [draftQuery, setDraftQuery] = useState("");
  const [kind, setKind] = useState("");
  const [form, setForm] = useState("");
  const base = station
    ? "/api/station/v2/inscriptions"
    : "/api/owner/history/inscriptions";
  const read = <T,>(path: string, signal: AbortSignal) =>
    request<T>(path, { signal });
  const params = new URLSearchParams({
    limit: "50",
    ...(cursor ? { cursor } : {}),
    ...(query ? { query } : {}),
    ...(kind ? { output_kind: kind } : {}),
    ...(form ? { form } : {}),
  });
  const list = usePrivateRead<RecordPage>({
    key: "inscriptions:" + base + ":" + params.toString(),
    load: (signal) => read(base + "?" + params, signal),
  });
  const detail = usePrivateRead<InscriptionDetail>({
    key: "inscription:" + base + ":" + chosen,
    enabled: !!chosen,
    load: (signal) => read(base + "/" + encodeURIComponent(chosen), signal),
  });
  const action = usePrivateAction();
  const prepared = usePrivateResult<{
    status: string;
    request: Record<string, unknown>;
  }>();
  const rows = list.value?.records ?? [];
  const current = detail.value;
  useEffect(() => {
    const clear = () => {
      setCursor("");
      setChosen("");
      setDraftQuery("");
      setQuery("");
    };
    window.addEventListener("khipu-workspace-change", clear);
    return () => window.removeEventListener("khipu-workspace-change", clear);
  }, []);
  return (
    <div className="inscription-workspace">
      <p>
        {station
          ? "Station reads locally shared inscriptions under current material uses. Its v2 reader has no acoustic transport."
          : "Retained inscriptions share the canonical Akousmata store. Reopening checks current uses for metadata and each artifact."}
      </p>
      <form
        className="inscription-fields"
        onSubmit={(event) => {
          event.preventDefault();
          setQuery(draftQuery);
          setCursor("");
          setChosen("");
          prepared.clear();
          void list.refresh().catch(() => {});
        }}
      >
        <label>
          Search record metadata
          <input
            type="search"
            maxLength={200}
            value={draftQuery}
            onChange={(event) => setDraftQuery(event.target.value)}
          />
        </label>
        <button type="submit">Search</button>
        <label>
          Output filter
          <select
            value={kind}
            onChange={(event) => {
              setKind(event.target.value);
              setCursor("");
              setChosen("");
              prepared.clear();
            }}
          >
            <option value="">All records</option>
            <option value="work">Works</option>
            <option value="account">Accounts</option>
          </select>
        </label>
        <label>
          Form filter
          <select
            value={form}
            onChange={(event) => {
              setForm(event.target.value);
              setCursor("");
              setChosen("");
              prepared.clear();
            }}
          >
            <option value="">All forms</option>
            {[
              "text",
              "notation",
              "midi",
              "data",
              "morse",
              "glyphs",
              "code",
            ].map((value) => (
              <option key={value}>{value}</option>
            ))}
          </select>
        </label>
        <button
          type="button"
          onClick={() => {
            setCursor("");
            setChosen("");
            prepared.clear();
            void list.refresh().catch(() => {});
          }}
        >
          Refresh from newest
        </button>
        <button
          type="button"
          disabled={list.loading || !list.value?.next_cursor}
          onClick={() => {
            setCursor(list.value?.next_cursor ?? "");
            setChosen("");
            prepared.clear();
          }}
        >
          Older records
        </button>
      </form>
      {!rows.length && list.value?.next_cursor && (
        <p>No permitted matches on this page. Continue to older records.</p>
      )}
      <div
        className="inscription-records"
        role="group"
        aria-label="Retained inscriptions"
      >
        {rows.map((row) => (
          <button
            key={row.akousma_id}
            aria-pressed={row.akousma_id === chosen}
            onClick={() => {
              setChosen(row.akousma_id);
              prepared.clear();
            }}
          >
            <span>
              {row.extensions.earworm_representation.outputs
                .map((output) => output.kind)
                .join(" / ") || "non-response"}
            </span>
            <span className="mono">
              {row.akousma_id} · {row.created_at}
            </span>
          </button>
        ))}
        {!rows.length &&
          !list.loading &&
          !list.error &&
          !list.value?.next_cursor && (
            <p>No disclosed retained inscriptions.</p>
          )}
      </div>
      {current && (
        <section aria-labelledby="inscription-detail">
          <h3 id="inscription-detail">Source, context and output</h3>
          <p className="mono">
            {current.record.akousma_id}
            <br />
            {current.record.extensions.earworm_representation.operation_ref}
          </p>
          {current.artifacts.map((item) => {
            const rep = item.representation;
            const block = current.record.extensions.earworm_representation;
            const output = current.outputs.find(
              (value) => value.representation_ref === rep.representation_id,
            );
            const accesses = block.accesses.filter(
              (value) =>
                value.representation_ref === rep.representation_id ||
                value.received_representation_ref === rep.representation_id,
            );
            const role = output
              ? "Completed " + output.kind
              : current.primary_representation_ref === rep.representation_id
                ? "Original source"
                : accesses.some((value) => value.role === "instruction")
                  ? "Adopted LISTENING.md context"
                  : "Received projection / context";
            const primary =
              current.primary_representation_ref === rep.representation_id;
            return (
              <article
                key={rep.representation_id}
                className="inscription-artifact"
              >
                <h4>
                  {role} · {rep.form}
                </h4>
                <p className="mono">
                  {rep.representation_id}
                  <br />
                  {rep.artifact.byte_count} bytes · SHA-256{" "}
                  {rep.artifact.sha256}
                </p>
                {item.available ? (
                  item.text !== null ? (
                    <pre className="inscription-text">{item.text}</pre>
                  ) : (
                    <p>
                      Exact binary registry retained. The received event
                      projection appears separately.
                    </p>
                  )
                ) : (
                  <p role="status">
                    Artifact withheld by current material uses.
                  </p>
                )}
                {item.available && (primary || output) && !station && (
                  <a
                    href={
                      "/stack/inscriptions?return=" +
                      encodeURIComponent(current.record.akousma_id) +
                      "&source=" +
                      encodeURIComponent(rep.representation_id)
                    }
                  >
                    Configure original or descendant return and prior context
                  </a>
                )}
                {item.available &&
                  (primary || output?.kind === "work") &&
                  !station && (
                    <button
                      disabled={action.busy}
                      onClick={() =>
                        void action.run(async (signal) => {
                          const value = await inscriptionApi(
                            "/history/inscriptions/" +
                              encodeURIComponent(current.record.akousma_id) +
                              "/revisit",
                            {
                              signal,
                              body: {
                                representation_ref: rep.representation_id,
                                context_basis: "independent",
                                account_refs: [],
                              },
                            },
                          );
                          signal.throwIfAborted();
                          prepared.retain(value);
                        })
                      }
                    >
                      Prepare independent return
                    </button>
                  )}
                <details>
                  <summary>
                    Inspect origin, convention, layout and actual received
                    coverage
                  </summary>
                  <pre>
                    {JSON.stringify({ representation: rep, accesses }, null, 2)}
                  </pre>
                </details>
              </article>
            );
          })}
          {prepared.value && (
            <div>
              <p role="status">
                {prepared.value.status} · no provider selected or called ·
                retention off
              </p>
              <a
                href={
                  "/stack/inscriptions?return=" +
                  encodeURIComponent(current.record.akousma_id) +
                  "&source=" +
                  encodeURIComponent(String(prepared.value.request.source_ref))
                }
              >
                Choose provider, model and scope for this return
              </a>
            </div>
          )}
          <details>
            <summary>
              Inspect provenance, profile applications, explicit return and
              memory lineage
            </summary>
            <pre>
              {JSON.stringify(
                {
                  execution:
                    current.record.extensions["oida.representation_execution"],
                  bindings:
                    current.record.extensions.earworm_representation
                      .binding_refs,
                  return: current.return_basis,
                  parents: current.memory_parents,
                  relations: current.relations,
                },
                null,
                2,
              )}
            </pre>
          </details>
          {station && (
            <a href={inspectionUrl(current.record.akousma_id)}>
              Open owner History
            </a>
          )}
        </section>
      )}
      {[list.error?.message, detail.error?.message, action.error]
        .filter(Boolean)
        .map((message, index) => (
          <p key={index} role="alert">
            {message}
          </p>
        ))}
    </div>
  );
}
