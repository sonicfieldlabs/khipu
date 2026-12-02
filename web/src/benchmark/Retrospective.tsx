import { useEffect, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import { useEvalAction } from "./PrivateEvidence";
import type { Dataset } from "./Datasets";
import type { Receipt } from "./types";

type Options = {
  key: string;
  sha256: string;
  responses: { path: (string | number)[]; text: string; sha256: string }[];
  note: string;
};
export default function Retrospective({ dataset }: { dataset: Dataset }) {
  const { run, busy, error } = useEvalAction();
  const [rows, setRows] = useState<Receipt[]>([]);
  const [offset, setOffset] = useState(0);
  const [more, setMore] = useState(false);
  const [receipt, setReceipt] = useState("");
  const [options, setOptions] = useState<Options | null>(null);
  const [response, setResponse] = useState(0);
  const [itemId, setItemId] = useState(dataset.body.items[0].id);
  const item = dataset.body.items.find((i) => i.id === itemId)!;
  const [clip, setClip] = useState(item.asset_ids[0]);
  const [note, setNote] = useState("");
  const [reference, setReference] = useState("");
  const [preview, setPreview] = useState<{
    sha256: string;
    plan: unknown;
  } | null>(null);
  const [saved, setSaved] = useState("");
  const [readError, setReadError] = useState("");
  useEffect(() => {
    let current: AbortController | null = null;
    let lease: ReturnType<typeof setTimeout> | undefined;
    const expire = () => {
      setRows([]);
      setOptions(null);
      setPreview(null);
    };
    const load = async () => {
      current?.abort();
      const c = new AbortController();
      current = c;
      try {
        const page = await benchmarkApi<{ rows: Receipt[]; has_more: boolean }>(
          `/activity?offset=${offset}&limit=50`,
          { signal: c.signal, timeout: 10000 },
        );
        const row = page.rows.find((r) => r.key === receipt);
        const value = row
          ? await benchmarkApi<Options>(
              `/retrospective/${row.key}/responses?expected=${row.sha256}`,
              { signal: c.signal, timeout: 10000 },
            )
          : null;
        if (!c.signal.aborted) {
          setRows(page.rows);
          setMore(page.has_more);
          setOptions(value);
          setReadError("");
          clearTimeout(lease);
          lease = setTimeout(expire, 30000);
        }
      } catch (e) {
        if (!c.signal.aborted) {
          setRows([]);
          setOptions(null);
          setPreview(null);
          setReadError((e as Error).message);
        }
      }
    };
    void load();
    const t = setInterval(() => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        void load();
    }, 12000);
    const onVis = () => {
      if (document.visibilityState !== "hidden") void load();
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVis);
    return () => {
      current?.abort();
      clearInterval(t);
      clearTimeout(lease);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVis);
    };
  }, [offset, receipt]);
  useEffect(() => {
    setPreview(null);
  }, [itemId, clip, reference, note, response, options?.sha256]);
  useEffect(() => {
    if (!preview) return;
    const t = setTimeout(() => setPreview(null), 30000);
    return () => clearTimeout(t);
  }, [preview]);
  const chosen = options?.responses[response];
  const mapping =
    options && chosen
      ? {
          dataset_id: dataset.id,
          item_id: itemId,
          clip_id: clip,
          receipt_key: options.key,
          receipt_sha256: options.sha256,
          response_path: chosen.path,
          binding_note: note,
          reference_id: reference || null,
        }
      : null;
  return (
    <details>
      <summary>Map a retained Khipu response</summary>
      <p>
        This is retrospective, observational review. You declare the input
        association. The original prompt, context, transforms and tools may be
        unknown; this mapping cannot establish a controlled run.
      </p>
      {(error || readError) && <p role="alert">{error || readError}</p>}
      {saved && (
        <p role="status">
          Evaluation {saved.slice(0, 12)} is ready in the{" "}
          <a href="/eval?view=review">review queue</a>.
        </p>
      )}
      <label>
        Retained receipt
        <select
          value={receipt}
          onChange={(e) => {
            setReceipt(e.target.value);
            setOptions(null);
            setPreview(null);
            setResponse(0);
          }}
        >
          <option value="">Choose retained evidence</option>
          {rows.map((r) => (
            <option key={r.key} value={r.key}>
              {r.source} · {r.id} · {r.status}
            </option>
          ))}
        </select>
      </label>
      <div className="benchmark-actions">
        <button
          disabled={offset === 0}
          onClick={() => {
            setOffset(Math.max(0, offset - 50));
            setReceipt("");
            setOptions(null);
          }}
        >
          Previous receipts
        </button>
        <span>
          Receipts {offset + 1}–{offset + rows.length}
        </span>
        <button
          disabled={!more}
          onClick={() => {
            setOffset(offset + 50);
            setReceipt("");
            setOptions(null);
          }}
        >
          Next receipts
        </button>
      </div>
      {options && (
        <>
          <p>{options.note}</p>
          {!options.responses.length ? (
            <p>No supported retained response text in this receipt.</p>
          ) : (
            <>
              <label>
                Retained response field
                <select
                  value={response}
                  onChange={(e) => setResponse(Number(e.target.value))}
                >
                  {options.responses.map((r, n) => (
                    <option key={r.sha256 + JSON.stringify(r.path)} value={n}>
                      {r.path.join(" / ")}
                    </option>
                  ))}
                </select>
              </label>
              <pre>{chosen?.text}</pre>
            </>
          )}
        </>
      )}
      <form
        className="benchmark-filters"
        onSubmit={(e) => {
          e.preventDefault();
          if (!mapping) return;
          void run(async (signal) => {
            setPreview(null);
            const p = await benchmarkApi<{ sha256: string; plan: unknown }>(
              "/retrospective/preview",
              { body: mapping, signal },
            );
            if (!signal.aborted) setPreview(p);
          });
        }}
      >
        <label>
          Mapped dataset item
          <select
            value={itemId}
            onChange={(e) => {
              setItemId(e.target.value);
              setClip(
                dataset.body.items.find((i) => i.id === e.target.value)!
                  .asset_ids[0],
              );
              setReference("");
            }}
          >
            {dataset.body.items.map((i) => (
              <option key={i.id}>{i.id}</option>
            ))}
          </select>
        </label>
        <label>
          Mapped audio clip
          <select value={clip} onChange={(e) => setClip(e.target.value)}>
            {item.asset_ids.map((a, n) => (
              <option key={a} value={a}>
                {item.roles[n] ?? "Input"} · {a.slice(0, 12)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Association evidence and limitations
          <textarea
            required
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
        <label>
          Dataset reference ID (optional)
          <input
            pattern="[a-f0-9]{32}"
            value={reference}
            onChange={(e) => setReference(e.target.value)}
          />
        </label>
        <button disabled={busy || !mapping}>
          Preview retrospective mapping
        </button>
      </form>
      {preview && mapping && (
        <section aria-label="Retrospective preview">
          <pre>{JSON.stringify(preview.plan, null, 2)}</pre>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const row = await benchmarkApi<{ id: string }>(
                  `/retrospective?expected=${preview.sha256}`,
                  { body: mapping, signal },
                );
                if (!signal.aborted) {
                  setSaved(row.id);
                  setPreview(null);
                }
              })
            }
          >
            Create observational review task
          </button>
        </section>
      )}
    </details>
  );
}
