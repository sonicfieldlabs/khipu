import { useEffect, useRef, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import Comparison, { type ComparisonResult } from "./Comparison";
import CollectionPage, {
  usePage,
  pageParams,
  pagedUrl,
  type PageInfo,
} from "./CollectionPage";
import { label } from "./state";

type Choice = {
  id: string;
  status?: string;
  configuration?: { suite: string };
};
type Archive = {
  id: string;
  origin: string;
  campaigns: number;
  counts: Record<string, number>;
};
type Readiness = {
  package_file_sha256: string;
  sha256: string;
  gates: {
    id: string;
    title: string;
    status: string;
    evidence: string;
    next_step: string;
  }[];
};
type Report = {
  readiness_available?: boolean;
  study_comparison?: ComparisonResult;
  id?: string;
  sha256: string;
  expected?: string;
  campaigns: number;
  counts: Record<string, number>;
  decoded_bytes: number;
  origin_assurance: string;
  source_workspace: unknown;
  campaign_details: unknown[];
  files?: { name: string; sha256: string }[];
  comparisons: {
    id: string;
    body: {
      result: {
        exercises: Record<
          string,
          {
            a: number | null;
            b: number | null;
            difference: number | null;
            paired_items: number;
            total_items: number;
            interval_95: number[] | null;
          }
        >;
      };
      coverage: unknown;
      eligibility_reasons: string[];
    };
  }[];
};
const number = (n: number | null) =>
  n === null ? "Unassessable" : n.toFixed(2);

export default function Packages() {
  const [campaigns, setCampaigns] = useState<Choice[]>([]);
  const [comparisons, setComparisons] = useState<Choice[]>([]);
  const [rows, setRows] = useState<Archive[]>([]);
  const [index, setIndex] = useState("missing");
  const [unavailable, setUnavailable] = useState(0);
  const [selected, setSelected] = useState({
    campaign_ids: [] as string[],
    comparison_ids: [] as string[],
  });
  const [preview, setPreview] = useState<{
    kind: "export" | "import";
    report: Report;
  } | null>(null);
  const [detail, setDetail] = useState<Report | null>(null);
  const [artifact, setArtifact] = useState<unknown>(null);
  const [inspection, setInspection] = useState<unknown>(null);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [removing, setRemoving] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [epoch, setEpoch] = useState(0);
  const page = usePage();
  const refresh = () => {
    page.reset();
    setEpoch((v) => v + 1);
  };
  const [pageInfo, setPageInfo] = useState<PageInfo | null>(null);
  const action = useRef<AbortController | null>(null);
  const uploaded = useRef("");
  const input = useRef<HTMLInputElement>(null);
  const blocked = useRef(false);

  useEffect(() => {
    const c = new AbortController();
    setBusy(false);
    if (!blocked.current && document.visibilityState !== "hidden") {
      void Promise.all([
        benchmarkApi<{ campaigns: Choice[] }>("/campaigns", {
          signal: c.signal,
        }),
        benchmarkApi<{ comparisons: Choice[] }>("/comparisons", {
          signal: c.signal,
        }),
        benchmarkApi<{
          packages: Archive[];
          page?: PageInfo;
          unavailable: number;
          index: { state: string };
        }>(pagedUrl("/packages", pageParams(page)), { signal: c.signal }),
      ])
        .then(([cs, comparisons, archives]) => {
          if (c.signal.aborted) return;
          setCampaigns(
            (cs.campaigns ?? []).filter(
              (v) =>
                (!v.configuration?.suite ||
                  v.configuration.suite === "builtin") &&
                ["complete", "partial", "failed", "cancelled"].includes(
                  v.status ?? "",
                ),
            ),
          );
          setComparisons(comparisons.comparisons ?? []);
          setRows(archives.packages ?? []);
          setPageInfo(archives.page ?? null);
          setUnavailable(archives.unavailable ?? 0);
          setIndex(archives.index?.state ?? "unavailable");
        })
        .catch((e) => {
          if (!c.signal.aborted) {
            setError(e.message);
            setRows([]);
            setPageInfo(null);
          }
        });
    }
    const clear = () => {
      c.abort();
      action.current?.abort();
      uploaded.current = "";
      setCampaigns([]);
      setComparisons([]);
      setRows([]);
      setPageInfo(null);
      setPreview(null);
      setDetail(null);
      setArtifact(null);
      setInspection(null);
      setReadiness(null);
      setRemoving("");
      setBusy(false);
      setMessage("");
      setError("");
      setSelected({ campaign_ids: [], comparison_ids: [] });
      if (input.current) input.current.value = "";
    };
    const visibility = () => {
      if (document.visibilityState === "hidden") clear();
      else refresh();
    };
    const workspace = () => {
      blocked.current = true;
      clear();
      setError("Workspace changed; reopen Eval.");
    };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("khipu-workspace-change", workspace);
    return () => {
      c.abort();
      action.current?.abort();
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("khipu-workspace-change", workspace);
    };
  }, [epoch, page.offset, page.cohort, page.revision]);

  useEffect(() => {
    if (!preview && !detail && !artifact && !inspection && !readiness) return;
    const timer = setTimeout(() => {
      setPreview(null);
      setDetail(null);
      setArtifact(null);
      setInspection(null);
      setReadiness(null);
      uploaded.current = "";
      setMessage(
        "Evidence disclosure expired. Open or preview it again to recheck the sources.",
      );
    }, 30000);
    return () => clearTimeout(timer);
  }, [preview, detail, artifact, inspection, readiness]);

  async function run(work: (signal: AbortSignal) => Promise<void>) {
    if (busy || blocked.current || document.visibilityState === "hidden")
      return;
    action.current?.abort();
    const c = new AbortController();
    action.current = c;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await work(c.signal);
    } catch (e) {
      if (!c.signal.aborted) {
        setError((e as Error).message);
        setDetail(null);
        setArtifact(null);
        setReadiness(null);
      }
    } finally {
      if (!c.signal.aborted) setBusy(false);
    }
  }
  function choose(kind: keyof typeof selected, id: string, checked: boolean) {
    setSelected((v) => ({
      ...v,
      [kind]: checked ? [...v[kind], id] : v[kind].filter((k) => k !== id),
    }));
    setPreview(null);
    uploaded.current = "";
  }
  return (
    <section className="benchmark-review" aria-label="Portable Eval packages">
      <h2>Reproduce saved evidence</h2>
      <p>
        Export settled campaigns or comparisons with exact responses, reviews,
        reference assertions and licensed fixture inputs. Importing recomputes
        statistics in a separate archive. It does not create runnable campaigns
        or rerun inference.
      </p>
      <p>
        These are private packages. Checksums establish consistency, not the
        authenticity of a claimed origin. Synthetic evidence remains ineligible
        for model ranking.
      </p>
      <p>
        For workspace audio and retrospective reviews, prepare an export in{" "}
        <a href="/eval?view=datasets">Datasets</a>; for dataset comparisons use{" "}
        <a href="/eval?view=studies">Studies</a>. All package types can be
        imported and inspected here.
      </p>
      <div className="benchmark-filters">
        {(
          [
            ["campaign_ids", "Settled campaigns", campaigns],
            ["comparison_ids", "Frozen comparisons", comparisons],
          ] as const
        ).map(([kind, title, choices]) => (
          <fieldset disabled={busy} key={kind}>
            <legend>{title} · select up to four</legend>
            {!choices.length && <p>None available.</p>}
            {choices.map((c) => (
              <label key={c.id} className="benchmark-choice">
                <input
                  type="checkbox"
                  checked={selected[kind].includes(c.id)}
                  disabled={
                    !selected[kind].includes(c.id) && selected[kind].length >= 4
                  }
                  onChange={(e) => choose(kind, c.id, e.target.checked)}
                />
                {c.id.slice(0, 12)} {c.status && `· ${label(c.status)}`}
              </label>
            ))}
          </fieldset>
        ))}
      </div>
      <div className="benchmark-actions">
        <button
          disabled={
            busy ||
            !(selected.campaign_ids.length || selected.comparison_ids.length)
          }
          onClick={() =>
            void run(async (signal) => {
              setPreview(null);
              const report = await benchmarkApi<Report>("/exports/preview", {
                body: selected,
                signal,
              });
              if (!signal.aborted) setPreview({ kind: "export", report });
            })
          }
        >
          Preview private export
        </button>
        <button disabled={busy} onClick={() => refresh()}>
          Refresh package list
        </button>
      </div>
      <label>
        Import Eval package (JSON, up to 32 MiB)
        <input
          type="file"
          accept=".json,application/json"
          ref={input}
          disabled={busy}
          onChange={(e) => {
            const file = e.target.files?.[0];
            setPreview(null);
            uploaded.current = "";
            if (!file) return;
            void run(async (signal) => {
              if (file.size > 32 * 1024 * 1024)
                throw new Error("Package exceeds 32 MiB");
              const document = await file.text();
              if (signal.aborted) return;
              const report = await benchmarkApi<Report>(
                "/packages/import/preview",
                { body: { document }, signal },
              );
              if (!signal.aborted) {
                uploaded.current = document;
                setPreview({ kind: "import", report });
              }
            });
          }}
        />
      </label>
      {preview && (
        <section aria-label="Portable package preview">
          <h3>{preview.kind === "export" ? "Export" : "Import"} preview</h3>
          <p>
            {preview.report.campaigns} campaigns ·{" "}
            {Object.entries(preview.report.counts)
              .map(([k, v]) => `${v} ${k}`)
              .join(" · ")}{" "}
            · {preview.report.decoded_bytes.toLocaleString()} decoded bytes
          </p>
          <p className="benchmark-hash">
            Package SHA-256: {preview.report.sha256}
          </p>
          <details>
            <summary>Review contents and reproduced statistics</summary>
            <pre>{JSON.stringify(preview.report, null, 2)}</pre>
          </details>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const receipt =
                  preview.kind === "export"
                    ? await benchmarkApi<Archive>("/exports", {
                        body: { ...selected, expected: preview.report.sha256 },
                        signal,
                      })
                    : await benchmarkApi<Archive>("/packages/import", {
                        body: {
                          document: uploaded.current,
                          expected: preview.report.expected,
                        },
                        signal,
                      });
                if (signal.aborted) return;
                setPreview(null);
                uploaded.current = "";
                setMessage(
                  `Private ${label(receipt.origin)} saved. Open it to recheck and download.`,
                );
                refresh();
              })
            }
          >
            {preview.kind === "export"
              ? "Save reviewed export"
              : "Import reviewed archive"}
          </button>
        </section>
      )}
      <h3>Local package archive</h3>
      <CollectionPage
        title="archives"
        info={pageInfo}
        change={page.set}
        busy={busy}
      />
      <p>
        Locator index: {label(index)}. Source packages are checked again on
        every open and download.
      </p>
      <button
        disabled={busy}
        onClick={() =>
          void run(async (signal) => {
            const result = await benchmarkApi<{
              entries: number;
              sha256: string;
            }>("/packages/index/rebuild", { method: "POST", signal });
            if (!signal.aborted) {
              setMessage(
                `Rebuilt ${result.entries} locators · ${result.sha256}`,
              );
              refresh();
            }
          })
        }
      >
        Rebuild package index
      </button>
      {unavailable > 0 && (
        <p role="alert">
          {unavailable} archive files are unavailable or failed integrity
          checks.
        </p>
      )}
      {!rows.length && <p>No saved packages.</p>}
      {rows.map((row) => (
        <div key={row.id} className="benchmark-detail">
          <p className="benchmark-hash">
            {label(row.origin)} · {row.id} · {row.campaigns} campaigns
          </p>
          <div className="benchmark-actions">
            <button
              disabled={busy}
              onClick={() =>
                void run(async (signal) => {
                  setDetail(null);
                  setArtifact(null);
                  const report = await benchmarkApi<Report>(
                    `/packages/${row.id}`,
                    { signal },
                  );
                  if (!signal.aborted) {
                    setReadiness(null);
                    setDetail(report);
                  }
                })
              }
            >
              Open and recompute {row.id.slice(0, 8)}
            </button>
            <button disabled={busy} onClick={() => setRemoving(row.id)}>
              Remove local copy {row.id.slice(0, 8)}
            </button>
            {removing === row.id && (
              <>
                <span>Other exported copies will remain.</span>
                <button
                  disabled={busy}
                  onClick={() =>
                    void run(async (signal) => {
                      await benchmarkApi(`/packages/${row.id}/remove`, {
                        method: "POST",
                        signal,
                      });
                      if (!signal.aborted) {
                        setRemoving("");
                        setDetail(null);
                        setArtifact(null);
                        setReadiness(null);
                        refresh();
                      }
                    })
                  }
                >
                  Confirm remove local copy
                </button>
                <button onClick={() => setRemoving("")}>Keep copy</button>
              </>
            )}
          </div>
        </div>
      ))}
      {detail && (
        <section aria-label="Reproduced archive">
          <h3>Reproduced archive</h3>
          <p>{detail.origin_assurance}</p>
          <p>
            Saved evidence replayed; no inference rerun. Missing grades remain
            unassessable.
          </p>
          <a
            href={`/api/owner/benchmark/packages/${detail.id}/download`}
            download
          >
            Download verified private package
          </a>
          <section aria-label="Local release review">
            {detail.readiness_available === false && (
              <p>
                Dataset and study archives support evidence replay. Live owner
                qualification and scientific release remain pending.
              </p>
            )}
            <h3>Local release review</h3>
            <p>
              Check what this package establishes and what a real pilot still
              needs. This review stays private and cannot approve publication.
            </p>
            <button
              disabled={busy || detail.readiness_available === false}
              onClick={() =>
                void run(async (signal) => {
                  setReadiness(null);
                  const report = await benchmarkApi<Readiness>(
                    `/packages/${detail.id}/readiness`,
                    { signal },
                  );
                  if (!signal.aborted) setReadiness(report);
                })
              }
            >
              Check release readiness
            </button>
            {readiness && readiness.package_file_sha256 === detail.id && (
              <>
                <p role="status">
                  Scientific release is blocked. Local reproduction is verified;
                  the real pilot and its approvals remain incomplete.
                </p>
                <a
                  href={`/api/owner/benchmark/packages/${detail.id}/readiness/download`}
                  download
                >
                  Download private readiness report
                </a>
                <p>
                  Report checksum: <code>{readiness.sha256}</code>. This is not
                  a signature or approval.
                </p>
                {readiness.gates.map((gate) => (
                  <details key={gate.id}>
                    <summary>
                      {gate.title} · {label(gate.status)}
                    </summary>
                    <p>{gate.evidence}</p>
                    <p>{gate.next_step}</p>
                  </details>
                ))}
              </>
            )}
          </section>
          {detail.study_comparison && (
            <Comparison value={{ body: detail.study_comparison.body }} />
          )}
          {detail.comparisons.map((c) => (
            <div
              key={c.id}
              className="benchmark-table-scroll"
              role="region"
              tabIndex={0}
              aria-label="Reproduced comparison table"
            >
              <table>
                <caption>
                  Comparison {c.id.slice(0, 12)} ·{" "}
                  {c.body.eligibility_reasons.map(label).join(" · ")}
                </caption>
                <thead>
                  <tr>
                    <th>Exercise</th>
                    <th>A</th>
                    <th>B</th>
                    <th>A − B</th>
                    <th>95% interval</th>
                    <th>Paired / total</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(c.body.result.exercises).map(([key, r]) => (
                    <tr key={key}>
                      <th>{label(key)}</th>
                      <td>{number(r.a)}</td>
                      <td>{number(r.b)}</td>
                      <td>{number(r.difference)}</td>
                      <td>
                        {r.interval_95?.map(number).join(" to ") ??
                          "Unavailable"}
                      </td>
                      <td>
                        {r.paired_items} / {r.total_items}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
          <details>
            <summary>Archived configurations, coverage and results</summary>
            <pre>{JSON.stringify(detail, null, 2)}</pre>
          </details>
          <details>
            <summary>Inspect package artifacts</summary>
            {detail.files?.map((f) => (
              <p key={f.name}>
                <button
                  disabled={busy}
                  onClick={() =>
                    void run(async (signal) => {
                      setArtifact(null);
                      const data = await benchmarkApi(
                        `/packages/${detail.id}/artifact?name=${encodeURIComponent(f.name)}`,
                        { signal, limit: 16 * 1024 * 1024 },
                      );
                      if (!signal.aborted) setArtifact(data);
                    })
                  }
                >
                  {f.name}
                </button>
              </p>
            ))}
          </details>
        </section>
      )}
      {artifact != null && (
        <section aria-label="Archived evidence detail">
          <h3>Archived evidence detail</h3>
          <pre>{JSON.stringify(artifact, null, 2)}</pre>
        </section>
      )}
      <h3>Live deployment qualification</h3>
      <p>
        Inspect connected Oída without warming models or changing settings.
        Exact exercise delivery, isolation and recovery must be qualified before
        a live run.
      </p>
      <button
        disabled={busy}
        onClick={() =>
          void run(async (signal) => {
            const result = await benchmarkApi("/qualification/deployments", {
              method: "POST",
              signal,
            });
            if (!signal.aborted) setInspection(result);
          })
        }
      >
        Inspect connected deployments
      </button>
      {inspection != null && (
        <pre aria-label="Deployment inspection">
          {JSON.stringify(inspection, null, 2)}
        </pre>
      )}
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
