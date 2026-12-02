import { useEffect, useRef, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import { useEvalAction } from "./PrivateEvidence";
import CollectionPage, {
  usePage,
  pageParams,
  pagedUrl,
  type PageInfo,
} from "./CollectionPage";
import type { Dataset } from "./Datasets";

type Reference = {
  id: string;
  sha256: string;
  body: {
    dataset_id: string;
    item_id: string;
    author: string;
    parents: string[];
    assertions: unknown[];
  };
};
export default function ReferenceAdjudication({
  dataset,
}: {
  dataset: Dataset;
}) {
  const { run, busy, error, cancel } = useEvalAction();
  const outcome = useRef<HTMLParagraphElement>(null);
  const page = usePage();
  const [opened, setOpened] = useState(false);
  const [rows, setRows] = useState<Reference[]>([]);
  const [info, setInfo] = useState<PageInfo | null>(null);
  const [readError, setReadError] = useState("");
  const [item, setItem] = useState(dataset.body.items[0].id);
  const [parents, setParents] = useState<Reference[]>([]);
  const [author, setAuthor] = useState("");
  const [reason, setReason] = useState("");
  const [assertions, setAssertions] = useState("");
  const [preview, setPreview] = useState<{
    sha256: string;
    plan: unknown;
    body: unknown;
  } | null>(null);
  const [saved, setSaved] = useState("");
  const deadline = useRef(0);
  const parentIds = parents.map((p) => p.id).join(",");
  useEffect(() => {
    if (saved || error) outcome.current?.focus();
  }, [saved, error]);
  useEffect(() => {
    if (!opened) return;
    let current: AbortController | undefined;
    let running = false;
    let lease: ReturnType<typeof setTimeout>;
    const clear = (message: string) => {
      current?.abort();
      cancel();
      setRows([]);
      setParents([]);
      setAssertions("");
      setReason("");
      setPreview(null);
      setInfo(null);
      setReadError(message);
    };
    const expire = () =>
      clear(
        "Reference disclosure expired; refresh to recheck sources. Draft cleared.",
      );
    lease = setTimeout(expire, Math.max(0, deadline.current - Date.now()));
    const load = async () => {
      if (running) return;
      running = true;
      const c = new AbortController();
      current = c;
      try {
        const params = {
          ...pageParams(page),
          dataset_id: dataset.id,
          item_id: item,
          independent: "true",
        };
        const [p, checked] = await Promise.all([
          benchmarkApi<PageInfo & { rows: Reference[] }>(
            pagedUrl("/collections/references", params),
            { signal: c.signal },
          ),
          Promise.all(
            parentIds
              .split(",")
              .filter(Boolean)
              .map((id) =>
                benchmarkApi<Reference>(`/reference-annotations/${id}`, {
                  signal: c.signal,
                }),
              ),
          ),
        ]);
        if (c.signal.aborted) return;
        if (
          checked.some(
            (r) =>
              r.body.dataset_id !== dataset.id ||
              r.body.item_id !== item ||
              parents.find((v) => v.id === r.id)?.sha256 !== r.sha256,
          )
        )
          throw new Error("Selected reference changed; draft cleared.");
        setRows(p.rows);
        setInfo(p);
        setReadError("");
        clearTimeout(lease);
        deadline.current = Date.now() + 30000;
        lease = setTimeout(expire, 30000);
      } catch (e) {
        if (!c.signal.aborted) clear((e as Error).message + " Draft cleared.");
      } finally {
        running = false;
      }
    };
    void load();
    const poll = setInterval(() => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        void load();
    }, 15000);
    const onVis = () => {
      if (document.visibilityState !== "hidden") void load();
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVis);
    return () => {
      current?.abort();
      clearInterval(poll);
      clearTimeout(lease);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVis);
    };
  }, [
    opened,
    dataset.id,
    item,
    parentIds,
    page.offset,
    page.cohort,
    page.revision,
    cancel,
  ]);
  const minimum =
    dataset.body.items.find((i) => i.id === item)?.exercise ===
    "acousmatic_contract"
      ? 3
      : 2;
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open) deadline.current = Date.now() + 30000;
        setOpened(e.currentTarget.open);
        if (!e.currentTarget.open) {
          cancel();
          setAssertions("");
          setReason("");
          setRows([]);
          setParents([]);
          setPreview(null);
          setSaved("");
        }
      }}
    >
      <summary>Adjudicate independent dataset references</summary>
      <p>
        Select {minimum} independent curator references for one item, inspect
        their assertions, then write a reconciled reference as a different
        curator. This does not establish semantic gold.
      </p>
      {(error || readError) && (
        <p role="alert" ref={error ? outcome : undefined} tabIndex={-1}>
          {error || readError}
        </p>
      )}
      {saved && (
        <p role="status" ref={outcome} tabIndex={-1}>
          Adjudicated reference saved: {saved}
        </p>
      )}
      <CollectionPage
        title="references"
        info={info}
        change={(p) => {
          page.set(p);
          setPreview(null);
        }}
        busy={busy}
      />
      <label>
        Adjudication item
        <select
          value={item}
          disabled={busy}
          onChange={(e) => {
            cancel();
            page.reset();
            setItem(e.target.value);
            setParents([]);
            setPreview(null);
            setAssertions("");
          }}
        >
          {dataset.body.items.map((i) => (
            <option key={i.id}>{i.id}</option>
          ))}
        </select>
      </label>
      {info && (
        <p>
          {info.total} independent references match this dataset/item.{" "}
          {parents.length} selected across pages.
        </p>
      )}
      {info && !rows.length && (
        <p>
          No matching references on this page. Add independent curator
          references or refresh the collection.
        </p>
      )}
      {rows
        .filter(
          (r) =>
            r.body.dataset_id === dataset.id &&
            r.body.item_id === item &&
            !r.body.parents.length,
        )
        .map((r) => (
          <label key={r.id}>
            <input
              type="checkbox"
              checked={parents.some((p) => p.id === r.id)}
              disabled={
                busy ||
                (!parents.some((p) => p.id === r.id) && parents.length >= 3)
              }
              onChange={(e) => {
                setPreview(null);
                setAssertions("");
                setReason("");
                setParents((v) =>
                  e.target.checked ? [...v, r] : v.filter((p) => p.id !== r.id),
                );
              }}
            />
            {r.body.author} · {r.id.slice(0, 12)}
          </label>
        ))}
      {parents.map((r) => (
        <details key={r.id}>
          <summary>
            Selected curator {r.body.author} · {r.id.slice(0, 12)}
          </summary>
          <p>
            {
              new Set(
                r.body.assertions.flatMap((a) =>
                  a &&
                  typeof a === "object" &&
                  "clip_id" in a &&
                  typeof a.clip_id === "string"
                    ? [a.clip_id]
                    : [],
                ),
              ).size
            }{" "}
            / {dataset.body.items.find((i) => i.id === item)?.asset_ids.length}{" "}
            item clips covered by this curator. Reconcile supported assertions
            across the complete item.
          </p>
          <pre>{JSON.stringify(r.body.assertions, null, 2)}</pre>
          <button
            disabled={busy}
            onClick={() => {
              setAssertions(JSON.stringify(r.body.assertions, null, 2));
              setPreview(null);
            }}
          >
            Use these assertions as an editable draft
          </button>
          <button
            disabled={busy}
            onClick={() => {
              cancel();
              setAssertions("");
              setReason("");
              setParents((p) => p.filter((x) => x.id !== r.id));
              setPreview(null);
            }}
          >
            Deselect this reference
          </button>
        </details>
      ))}
      <form
        className="benchmark-filters"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async (signal) => {
            setPreview(null);
            const body = {
              dataset_id: dataset.id,
              references: [
                {
                  item_id: item,
                  author,
                  assertions: JSON.parse(assertions),
                  parents: parents.map((p) => p.id),
                  adjudication: reason,
                  idempotency_key: crypto.randomUUID(),
                },
              ],
            };
            const p = await benchmarkApi<{ sha256: string; plan: unknown }>(
              "/preparation/references/preview",
              { body, signal },
            );
            if (!signal.aborted) setPreview({ ...p, body });
          });
        }}
      >
        <fieldset disabled={busy}>
          <label>
            Adjudicating curator
            <input
              required
              maxLength={100}
              value={author}
              onChange={(e) => {
                setAuthor(e.target.value);
                setPreview(null);
              }}
            />
          </label>
          <label>
            Reference reconciliation rationale
            <textarea
              required
              maxLength={2000}
              value={reason}
              onChange={(e) => {
                setReason(e.target.value);
                setPreview(null);
              }}
            />
          </label>
          <label>
            Reconciled assertions JSON
            <textarea
              required
              rows={10}
              maxLength={200000}
              value={assertions}
              onChange={(e) => {
                setAssertions(e.target.value);
                setPreview(null);
              }}
            />
          </label>
          <button disabled={parents.length < minimum}>
            Preview reference adjudication
          </button>
        </fieldset>
      </form>
      {preview && (
        <>
          <pre>{JSON.stringify(preview.plan, null, 2)}</pre>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const r = await benchmarkApi<{
                  status: string;
                  rows: Reference[];
                }>("/preparation/references/save", {
                  body: {
                    ...(preview.body as object),
                    expected: preview.sha256,
                  },
                  signal,
                });
                if (!signal.aborted) {
                  setPreview(null);
                  page.reset();
                  setSaved(
                    r.status === "complete"
                      ? r.rows[0].id
                      : "Partial save; inspect the reference collection before retrying",
                  );
                }
              })
            }
          >
            Save reference adjudication
          </button>
        </>
      )}
    </details>
  );
}
