import { useEffect, useRef, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import { useEvalAction } from "./PrivateEvidence";
import type { Dataset, DatasetItem } from "./Datasets";

type BatchResult = {
  status: string;
  rows: {
    id: string;
    body: { name?: string; item_id?: string; author?: string };
  }[];
  remaining: number;
};
type Preview = { sha256: string; plan: unknown };
export default function Preparation({
  dataset,
  onSaved,
}: {
  dataset?: Dataset;
  onSaved: () => void;
}) {
  const { run, busy, error } = useEvalAction();
  const outcome = useRef<HTMLParagraphElement>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [payload, setPayload] = useState<unknown>(null);
  const [result, setResult] = useState<BatchResult | null>(null);
  const [json, setJson] = useState("");
  const form = useRef<HTMLFormElement>(null);
  const clear = () => {
    setPreview(null);
    setPayload(null);
    setResult(null);
  };
  useEffect(() => {
    if (result || error) outcome.current?.focus();
  }, [result, error]);
  useEffect(() => {
    if (!preview && !result) return;
    const timer = setTimeout(clear, 30000);
    return () => clearTimeout(timer);
  }, [preview, result]);
  const path = dataset ? "references" : "audio";
  return (
    <details className="benchmark-detail">
      <summary>
        {dataset
          ? "Add references in a reviewed batch"
          : "Add several audio files together"}
      </summary>
      <p>
        {dataset
          ? "Paste up to 32 independent reference requests. Stable idempotency keys let you retry the same batch. All entries are validated before any save."
          : "Select up to 8 PCM16 WAV files (24 MiB total). The shared provenance and rights declaration applies to every file. Preview validates the complete batch before saving."}
      </p>
      {error && (
        <p role="alert" ref={outcome} tabIndex={-1}>
          {error}
        </p>
      )}
      <form
        ref={form}
        className="benchmark-filters"
        onChange={clear}
        onSubmit={(e) => {
          e.preventDefault();
          const values = new FormData(e.currentTarget);
          const files = (
            e.currentTarget.elements.namedItem(
              "files",
            ) as HTMLInputElement | null
          )?.files;
          void run(async (signal) => {
            clear();
            const body = dataset
              ? { dataset_id: dataset.id, references: JSON.parse(json) }
              : {
                  files: await Promise.all(
                    Array.from(files ?? []).map(async (file) => {
                      if (file.size > 8 * 1024 * 1024)
                        throw new Error("Each WAV must be at most 8 MiB");
                      const content_base64 = await encode(file, signal);
                      return {
                        name: file.name.slice(0, 160),
                        content_base64,
                        source: values.get("source"),
                        rights: values.get("rights"),
                        rights_note: values.get("rights_note"),
                        record_ids: [],
                      };
                    }),
                  ),
                };
            if (signal.aborted) return;
            const p = await benchmarkApi<Preview>(
              `/preparation/${path}/preview`,
              { body, signal, timeout: 60000 },
            );
            if (!signal.aborted) {
              setPayload(body);
              setPreview(p);
            }
          });
        }}
      >
        <fieldset disabled={busy}>
          {dataset ? (
            <>
              <label>
                Reference batch JSON
                <textarea
                  value={json}
                  maxLength={250000}
                  required
                  rows={12}
                  onChange={(e) => setJson(e.target.value)}
                />
              </label>
              <button
                type="button"
                className="benchmark-template-button"
                onClick={() =>
                  void run(async (signal) => {
                    const value = await benchmarkApi<{
                      rubrics: {
                        exercise: string;
                        criteria: Record<string, unknown>;
                      }[];
                    }>("/rubrics", { signal });
                    if (!signal.aborted) {
                      clear();
                      setJson(
                        JSON.stringify(
                          dataset.body.items.map((i) => ({
                            item_id: i.id,
                            author: "",
                            idempotency_key: crypto.randomUUID(),
                            assertions: i.asset_ids.flatMap((clip, index) =>
                              Object.keys(
                                value.rubrics.find(
                                  (r) => r.exercise === i.exercise,
                                )?.criteria ?? {},
                              ).map((k) => ({
                                id: `clip${index + 1}_${k}`,
                                criterion: k,
                                clip_id: clip,
                                text: "",
                                basis: "human_report",
                                source: "",
                              })),
                            ),
                          })),
                          null,
                          2,
                        ),
                      );
                    }
                  })
                }
              >
                Create reference JSON template
              </button>
              <small>
                Template covers every item and all its clips for one independent
                curator. Fill the author, assertions and sources; remove
                unsupported criteria. Acousmatic Contract needs three
                independent curators covering all three clips before
                reconciliation.
              </small>
            </>
          ) : (
            <>
              <label>
                Batch WAV files
                <input
                  type="file"
                  name="files"
                  accept=".wav,audio/wav"
                  multiple
                  required
                  onChange={(e) => {
                    const files = Array.from(e.target.files ?? []);
                    e.target.setCustomValidity(
                      files.length > 8 ||
                        files.reduce((n, f) => n + f.size, 0) > 24 * 1024 * 1024
                        ? "Choose at most 8 files and 24 MiB total"
                        : "",
                    );
                  }}
                />
              </label>
              <label>
                Batch source
                <textarea name="source" required maxLength={2000} />
              </label>
              <label>
                Batch rights
                <select name="rights">
                  <option value="owned">I own the recordings</option>
                  <option value="licensed">Licensed</option>
                  <option value="permission">Permission obtained</option>
                  <option value="generated_fixture">
                    Generated test fixtures
                  </option>
                </select>
              </label>
              <label>
                Batch rights details
                <textarea name="rights_note" required maxLength={2000} />
              </label>
            </>
          )}
          <button>Preview {path} batch</button>
        </fieldset>
      </form>
      {preview && (
        <section aria-label="Batch preview">
          <pre>{JSON.stringify(preview.plan, null, 2)}</pre>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const r = await benchmarkApi<BatchResult>(
                  `/preparation/${path}/save`,
                  {
                    body: { ...(payload as object), expected: preview.sha256 },
                    signal,
                    timeout: 60000,
                  },
                );
                if (!signal.aborted) {
                  setPreview(null);
                  setPayload(null);
                  setResult(r);
                  if (r.status === "complete") {
                    form.current?.reset();
                    setJson("");
                  }
                  onSaved();
                }
              })
            }
          >
            Save reviewed {path} batch
          </button>
        </section>
      )}
      {result !== null && (
        <section aria-label="Batch result">
          <p role="status" ref={outcome} tabIndex={-1}>
            {result.status === "complete"
              ? "Batch complete"
              : "Batch partially saved"}
            : {result.rows.length} retained entries; {result.remaining}{" "}
            remaining.
          </p>
          <ul>
            {result.rows.map((r) => (
              <li key={r.id}>
                {r.body.name ?? `${r.body.item_id} · ${r.body.author}`} ·{" "}
                {r.id.slice(0, 12)}
              </li>
            ))}
          </ul>
          {result.status === "partial" && (
            <p>Preview the same files or keys; retained rows are reused.</p>
          )}
          {result.status === "partial" && (
            <button
              disabled={busy}
              onClick={() => form.current?.requestSubmit()}
            >
              Preview retained batch and retry
            </button>
          )}
          <details>
            <summary>Detailed batch receipt</summary>
            <pre>{JSON.stringify(result, null, 2)}</pre>
          </details>
        </section>
      )}
    </details>
  );
}
function encode(file: File, signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    const abort = () => {
      reader.abort();
      reject(new DOMException("Aborted", "AbortError"));
    };
    if (signal.aborted) {
      abort();
      return;
    }
    signal.addEventListener("abort", abort, { once: true });
    reader.onload = () => {
      signal.removeEventListener("abort", abort);
      resolve(String(reader.result).split(",")[1]);
    };
    reader.onerror = () => {
      signal.removeEventListener("abort", abort);
      reject(new Error("Could not read the selected file"));
    };
    reader.readAsDataURL(file);
  });
}

export function ManifestBatch({
  onSaved,
}: {
  onSaved: (dataset: Dataset) => void;
}) {
  const { run, busy, error } = useEvalAction();
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  useEffect(() => {
    if (!preview) return;
    const timer = setTimeout(() => setPreview(null), 30000);
    return () => clearTimeout(timer);
  }, [preview]);
  return (
    <details>
      <summary>Paste dataset membership as JSON</summary>
      <p>
        Use name, description and items. Each item declares an ID, exercise,
        asset_ids, roles, split and any Fart label/source. Existing uploaded
        audio IDs must belong to this workspace.
      </p>
      <label>
        Dataset manifest JSON
        <textarea
          rows={8}
          maxLength={200000}
          value={text}
          disabled={busy}
          onChange={(e) => {
            setText(e.target.value);
            setPreview(null);
          }}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <button
        disabled={busy || !text}
        onClick={() =>
          void run(async (signal) => {
            setPreview(null);
            const p = await benchmarkApi<Preview>("/datasets/preview", {
              body: JSON.parse(text),
              signal,
            });
            if (!signal.aborted) setPreview(p);
          })
        }
      >
        Preview pasted dataset
      </button>
      {preview && (
        <>
          <pre>{JSON.stringify(preview.plan, null, 2)}</pre>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const body = JSON.parse(text) as {
                  name: string;
                  description?: string;
                  items: DatasetItem[];
                };
                const row = await benchmarkApi<Dataset>("/datasets", {
                  body: { ...body, expected: preview.sha256 },
                  signal,
                });
                if (!signal.aborted) {
                  setPreview(null);
                  setText("");
                  onSaved(row);
                }
              })
            }
          >
            Freeze pasted dataset
          </button>
        </>
      )}
    </details>
  );
}
