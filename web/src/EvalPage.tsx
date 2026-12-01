import { useEffect, useState } from "react";
import { stationUI } from "./features";
import {
  benchmarkUrl,
  artifactId,
  groupOf,
  label,
  readBenchmarkRoute,
  viewGroups,
} from "./benchmark/state";
import { PageHead, StatusChip } from "./ui";
import type {
  BenchmarkData,
  Metric,
  ModelGroup,
  ReceiptDetail,
} from "./benchmark/types";
import { benchmarkApi, useBenchmark } from "./benchmark/useBenchmark";
import Resources from "./benchmark/Resources";
import Campaigns from "./benchmark/Campaigns";
import ReviewPage from "./benchmark/Review";
import Datasets from "./benchmark/Datasets";
import Manage from "./benchmark/Manage";
import Studies from "./benchmark/Studies";
import Packages from "./benchmark/Packages";
import type { PageCursor } from "./benchmark/CollectionPage";

function modelName(group: ModelGroup) {
  return `${group.provider ?? "Unknown provider"} / ${group.model ?? "Unreported model"}${group.deployment ? ` / ${group.deployment}` : ""}${group.evidence_class === "fixture" ? " (fixture)" : ""}`;
}
function metric(value: Metric, suffix = "") {
  return value.value === null
    ? "Not reported"
    : `${value.value.toLocaleString(undefined, { maximumFractionDigits: 2 })}${suffix} · ${value.reported} reported${value.missing ? `, ${value.missing} missing` : ""}`;
}
function ModelActivity({ groups }: { groups: ModelGroup[] }) {
  const maximum = Math.max(1, ...groups.map((g) => g.count));
  return (
    <section aria-labelledby="benchmark-models">
      <h2 id="benchmark-models">Recorded model activity</h2>
      <small>
        Counts describe each evidence unit. Internal model calls and quality
        scores are not established.
      </small>
      {!groups.length ? (
        <p>No attributable model activity in this selection.</p>
      ) : (
        <>
          <div className="benchmark-bars" aria-hidden="true">
            {groups.slice(0, 12).map((g) => (
              <div className="benchmark-bar" key={g.key}>
                <span>
                  {modelName(g)} <small>{label(g.unit)}</small>
                </span>
                <svg viewBox="0 0 300 16" preserveAspectRatio="none">
                  <rect
                    width={300}
                    height={16}
                    className="benchmark-bar-track"
                  />
                  <rect
                    width={Math.round((g.count / maximum) * 300)}
                    height={16}
                  />
                </svg>
                <strong>{g.count}</strong>
              </div>
            ))}
          </div>
          {groups.length > 12 && (
            <small>
              Bars show the 12 largest groups; the table includes all{" "}
              {groups.length}.
            </small>
          )}
          <div
            className="benchmark-table-scroll"
            tabIndex={0}
            role="region"
            aria-label="Model activity table"
          >
            <table>
              <caption>
                Activity and reported timing by model and evidence unit
              </caption>
              <thead>
                <tr>
                  <th>Model / deployment</th>
                  <th>Evidence unit</th>
                  <th>Count</th>
                  <th>Status counts</th>
                  <th>Mean model time</th>
                  <th>Mean owner wall time</th>
                  <th>Reported cost</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((g) => (
                  <tr key={g.key}>
                    <th scope="row">{modelName(g)}</th>
                    <td>{label(g.unit)}</td>
                    <td>{g.count}</td>
                    <td>
                      {Object.entries(g.statuses)
                        .map(([k, n]) => `${label(k)}: ${n}`)
                        .join(" · ")}
                    </td>
                    <td>{metric(g.model_latency_ms, " ms")}</td>
                    <td>{metric(g.owner_wall_ms, " ms")}</td>
                    <td>{metric(g.cost_usd, " USD")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

function Coverage({ data }: { data: BenchmarkData }) {
  return (
    <section aria-labelledby="benchmark-coverage">
      <h2 id="benchmark-coverage">Source coverage</h2>
      <div
        className="benchmark-table-scroll"
        tabIndex={0}
        role="region"
        aria-label="Source coverage table"
      >
        <table>
          <caption>
            Retained Khipu stores · checked{" "}
            {new Date(data.coverage.finished_at).toLocaleString()}
          </caption>
          <thead>
            <tr>
              <th>Source</th>
              <th>Read state</th>
              <th>Retained rows</th>
              <th>Scanned</th>
              <th>Visible</th>
              <th>Withheld</th>
              <th>Invalid / oversized</th>
            </tr>
          </thead>
          <tbody>
            {data.coverage.sources.map((s) => (
              <tr key={s.source}>
                <th scope="row">{label(s.source)}</th>
                <td>
                  {label(s.state)}
                  {s.has_more ? " · more remain" : ""}
                </td>
                <td>{s.total ?? "Unknown"}</td>
                <td>{s.scanned}</td>
                <td>{s.visible}</td>
                <td>{s.withheld}</td>
                <td>
                  {s.invalid} / {s.oversized}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details>
        <summary>Coverage and measurement limits</summary>
        <ul>
          {data.coverage.limitations.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
        <p>
          Each table is read in its own snapshot. This is not an atomic snapshot
          across owners.
        </p>
      </details>
    </section>
  );
}

export default function EvalPage({ route }: { route: string }) {
  const state = readBenchmarkRoute(route);
  const [revision, setRevision] = useState(0);
  const { data, error, loading } = useBenchmark(
    state.query,
    revision,
    ![
      "exercises",
      "runs",
      "review",
      "compare",
      "datasets",
      "studies",
      "manage",
    ].includes(state.view),
  );
  const [search, setSearch] = useState(state.filters.text);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState<ReceiptDetail | null>(null);
  const [detailError, setDetailError] = useState("");
  const [rebuilding, setRebuilding] = useState(false);
  const [action, setAction] = useState("");
  const selectedRow = data?.rows.find((r) => r.key === selected);
  const selectedHash = selectedRow?.sha256;
  useEffect(() => setSearch(state.filters.text), [state.filters.text]);
  useEffect(() => {
    setDetail(null);
    setDetailError("");
    if (!selected || !selectedHash || state.view !== "activity") return;
    const controller = new AbortController();
    void benchmarkApi<ReceiptDetail>(
      `/activity/${selected}?sha256=${selectedHash}`,
      { signal: controller.signal, timeout: 25000 },
    )
      .then((value) => {
        if (!controller.signal.aborted) setDetail(value);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setDetailError((e as Error).message);
      });
    return () => controller.abort();
  }, [selected, selectedHash, data?.checked_at, state.view]);
  const navigate = (
    changes: Record<string, string | null>,
    replace = false,
  ) => {
    const current = location.pathname + location.search;
    const target = benchmarkUrl(current, changes);
    if (target === current) return;
    if (replace) history.replaceState(null, "", target);
    else history.pushState(null, "", target);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  const selection = (key: "campaign" | "dataset" | "study") => ({
    selected: state.artifacts[key],
    select: (id: string) => navigate({ [key]: artifactId(id) }),
  });
  const page = (prefix: keyof typeof state.pages) => ({
    cursor: state.pages[prefix],
    change: (cursor: PageCursor, replace = false) =>
      navigate(
        {
          [`${prefix}_offset`]: cursor.offset ? String(cursor.offset) : null,
          [`${prefix}_cohort`]: cursor.offset ? cursor.cohort : null,
        },
        replace,
      ),
  });
  const filter = (name: string, value: string) =>
    navigate({ [name]: value, offset: null, cohort: null });
  const refresh = () => {
    setDetail(null);
    if (state.offset) navigate({ offset: null, cohort: null });
    setRevision((n) => n + 1);
  };
  async function rebuild() {
    setRebuilding(true);
    setAction("");
    try {
      await benchmarkApi("/index/rebuild", { method: "POST" });
      setAction("Index rebuild queued. Its status will refresh here.");
      setRevision((n) => n + 1);
    } catch (e) {
      setAction((e as Error).message);
    } finally {
      setRebuilding(false);
    }
  }
  return (
    <main id="main" className="benchmark-page">
      <PageHead title="Eval" sub="retained evidence · exercises · studies">
        {![
          "exercises",
          "runs",
          "review",
          "compare",
          "datasets",
          "studies",
          "manage",
        ].includes(state.view) && (
          <button onClick={refresh} disabled={loading}>
            Refresh receipts
          </button>
        )}
      </PageHead>
      {/* Five groups as tabs, and a group's own views as a segmented switch (DESIGN.md §7). */}
      <nav className="history-tabs eval-groups" aria-label="Eval groups">
        {viewGroups.map((group) => (
          <a
            key={group.label}
            href={benchmarkUrl(route, { view: group.views[0] })}
            aria-current={groupOf(state.view) === group ? "page" : undefined}
          >
            {group.label}
          </a>
        ))}
      </nav>
      {groupOf(state.view).views.length > 1 && (
        <nav
          className="view-switch"
          aria-label={`${groupOf(state.view).label} views`}
        >
          {groupOf(state.view).views.map((view) => (
            <a
              key={view}
              href={benchmarkUrl(route, { view })}
              aria-current={state.view === view ? "page" : undefined}
            >
              {view[0].toUpperCase() + view.slice(1)}
            </a>
          ))}
        </nav>
      )}
      {state.view === "compare" && (
        <p className="eval-caveat">
          <StatusChip tone="muted">
            fixture evidence cannot rank models
          </StatusChip>
        </p>
      )}
      {(state.view === "exercises" || state.view === "data") && (
        <Resources key={state.view} view={state.view} />
      )}
      {state.view === "data" && <Packages />}
      {state.view === "datasets" && (
        <Datasets
          selection={selection("dataset")}
          audioPage={page("asset")}
          datasetPage={page("dataset")}
        />
      )}
      {state.view === "studies" && (
        <Studies
          selection={selection("study")}
          datasetPage={page("dataset")}
          studyPage={page("study")}
          comparisonPage={page("comparison")}
        />
      )}
      {state.view === "manage" && <Manage />}
      {state.view === "runs" && (
        <Campaigns
          datasetId={state.artifacts.dataset}
          presetId={state.artifacts.preset}
          selection={selection("campaign")}
        />
      )}
      {state.view === "review" && <ReviewPage />}
      {state.view === "compare" && (
        <>
          <p>
            <a href="/eval?view=studies">
              Compare dataset models, processes and systems in Studies
            </a>
          </p>
          <ReviewPage key="compare" compareOnly />
        </>
      )}
      {![
        "exercises",
        "runs",
        "review",
        "compare",
        "datasets",
        "studies",
        "manage",
      ].includes(state.view) && (
        <>
          <form
            className="benchmark-filters"
            onSubmit={(e) => {
              e.preventDefault();
              filter("text", search);
            }}
          >
            <label>
              Search receipt or record ID
              <input
                value={search}
                maxLength={200}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            {(
              [
                ["source", "Source", data?.choices.sources ?? []],
                ["kind", "Process", data?.choices.kinds ?? []],
                ["status", "Status", data?.choices.statuses ?? []],
              ] as [string, string, string[]][]
            ).map(([key, title, values]) => (
              <label key={key}>
                {title}
                <select
                  value={state.filters[key]}
                  onChange={(e) => filter(key, e.target.value)}
                >
                  <option value="">All</option>
                  {[...new Set([...values, state.filters[key]])]
                    .filter(Boolean)
                    .map((v) => (
                      <option key={v} value={v}>
                        {label(v)}
                      </option>
                    ))}
                </select>
              </label>
            ))}
            <label>
              Model activity
              <select
                value={state.filters.model}
                onChange={(e) => filter("model", e.target.value)}
              >
                <option value="">All</option>
                {data?.choices.models.map((g) => (
                  <option key={g.key} value={g.key}>
                    {modelName(g)} · {label(g.unit)}
                  </option>
                ))}
                {state.filters.model &&
                  !data?.choices.models.some(
                    (g) => g.key === state.filters.model,
                  ) && (
                    <option value={state.filters.model}>
                      Selected model unavailable
                    </option>
                  )}
              </select>
            </label>
            <button type="submit">Search</button>
            <button
              type="button"
              onClick={() =>
                navigate({
                  source: null,
                  kind: null,
                  status: null,
                  model: null,
                  text: null,
                  offset: null,
                  cohort: null,
                })
              }
            >
              Clear filters
            </button>
          </form>
          {error && <p role="alert">{error}</p>}
          {!data && (
            <p role="status">
              {document.visibilityState === "hidden"
                ? "Reads paused while this page is hidden."
                : loading
                  ? "Reading retained receipts…"
                  : "No current receipt view. Refresh to retry."}
            </p>
          )}
          {data && (
            <>
              <div className="benchmark-summary" aria-label="Selection summary">
                <div>
                  <strong>{data.total}</strong>
                  <span>matching receipts</span>
                </div>
                <div>
                  <strong>{label(data.coverage.state)}</strong>
                  <span>source coverage</span>
                </div>
                <div>
                  <strong>{data.coverage.withheld}</strong>
                  <span>withheld or unverifiable</span>
                </div>
                <div>
                  <strong>Unscored</strong>
                  <span>retained evidence</span>
                </div>
              </div>
              {state.view === "overview" && (
                <>
                  <ModelActivity groups={data.summary.models} />
                  <section>
                    <h2>Receipt status</h2>
                    <dl className="benchmark-statuses">
                      {Object.entries(data.summary.statuses).map(
                        ([name, count]) => (
                          <div key={name}>
                            <dt>{label(name)}</dt>
                            <dd>{count}</dd>
                          </div>
                        ),
                      )}
                    </dl>
                    {!data.total && (
                      <p>
                        No matching retained receipts. Change the filters or
                        inspect source coverage.
                      </p>
                    )}
                  </section>
                  <Coverage data={data} />
                </>
              )}
              {state.view === "activity" && (
                <section aria-labelledby="benchmark-receipts">
                  <h2 id="benchmark-receipts">Receipts</h2>
                  <div
                    className="benchmark-table-scroll"
                    tabIndex={0}
                    role="region"
                    aria-label="Retained receipt table"
                  >
                    <table>
                      <caption>
                        {data.total
                          ? `${data.offset + 1}–${Math.min(data.offset + data.limit, data.total)} of ${data.total}`
                          : "No matching receipts"}
                      </caption>
                      <thead>
                        <tr>
                          <th>Receipt</th>
                          <th>Process / source</th>
                          <th>Status</th>
                          <th>Created</th>
                          <th>Evidence</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.rows.map((r) => (
                          <tr key={r.key}>
                            <th scope="row">
                              <button
                                onClick={() =>
                                  setSelected(selected === r.key ? "" : r.key)
                                }
                                aria-expanded={selected === r.key}
                              >
                                {r.id}
                              </button>
                            </th>
                            <td>
                              {label(r.kind)}
                              <small>{r.source}</small>
                            </td>
                            <td>{label(r.status)}</td>
                            <td>
                              {r.created_at
                                ? new Date(r.created_at).toLocaleString()
                                : "Not recorded"}
                            </td>
                            <td>
                              {r.activities.length} activity entries
                              <small>
                                {r.record_ids.length} linked records
                              </small>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="benchmark-actions">
                    <button
                      disabled={data.offset === 0 || loading}
                      onClick={() =>
                        navigate({
                          offset: String(Math.max(0, data.offset - data.limit)),
                          cohort: data.cohort,
                        })
                      }
                    >
                      Previous
                    </button>
                    <button
                      disabled={!data.has_more || loading}
                      onClick={() =>
                        navigate({
                          offset: String(data.offset + data.limit),
                          cohort: data.cohort,
                        })
                      }
                    >
                      Next
                    </button>
                  </div>
                  {selectedRow && (
                    <section
                      className="benchmark-detail"
                      aria-label="Receipt detail"
                    >
                      <h3>
                        {selectedRow.kind} · {selectedRow.id}
                      </h3>
                      {detailError && <p role="alert">{detailError}</p>}
                      {!detail && !detailError && (
                        <p role="status">Checking current source access…</p>
                      )}
                      {detail && (
                        <>
                          <p>
                            {label(detail.receipt.evidence_class)} · unscored ·
                            input availability not checked
                          </p>
                          <div className="benchmark-actions">
                            {detail.receipt.history_url && (
                              <a href={detail.receipt.history_url}>
                                Open full receipt in History
                              </a>
                            )}
                            {stationUI && detail.receipt.station_url && (
                              <a href={detail.receipt.station_url}>
                                Replay in Station
                              </a>
                            )}
                          </div>
                          <small>
                            Station sharing and the existing playback permission
                            still apply.
                          </small>
                          <p className="benchmark-hash">
                            Source SHA-256: <code>{detail.receipt.sha256}</code>
                          </p>
                          <details>
                            <summary>Inspect receipt metadata</summary>
                            <pre>{JSON.stringify(detail, null, 2)}</pre>
                          </details>
                        </>
                      )}
                    </section>
                  )}
                </section>
              )}
              {state.view === "data" && (
                <>
                  <Coverage data={data} />
                  <section>
                    <h2>Locator index</h2>
                    <div className="benchmark-actions">
                      <button
                        onClick={() => void rebuild()}
                        disabled={
                          rebuilding ||
                          data.storage !== "configured" ||
                          ["queued", "running"].includes(
                            data.index.job?.state ?? "",
                          )
                        }
                      >
                        Rebuild locator index
                      </button>
                      <span>
                        {label(data.index.job?.state ?? data.index.state)} ·{" "}
                        {data.index.entries ?? "unknown"} entries
                      </span>
                    </div>
                    <small>
                      Rebuild writes receipt locators and hashes in this
                      workspace. Browsing reads current sources and never starts
                      inference.
                    </small>
                    {data.index.comparison && (
                      <p>
                        {data.index.comparison.matching} matching ·{" "}
                        {data.index.comparison.changed} changed ·{" "}
                        {data.index.comparison.unindexed} new ·{" "}
                        {data.index.comparison.no_longer_visible} no longer
                        visible since rebuild
                      </p>
                    )}
                    {action && <p role="status">{action}</p>}
                  </section>
                </>
              )}
              <details className="benchmark-about">
                <summary>About Eval</summary>
                <p>
                  Explore retained activity, frozen exercise recipes and
                  historical imports. Runs controls conformance campaigns;
                  Review binds human judgments to sealed responses. Live model
                  and automated judge qualification remain unavailable.
                </p>
                <p>
                  Missing usage, cost or input evidence stays unknown. Records
                  are rechecked against current owner disclosure; metadata from
                  historical snapshots is not treated as new work.
                </p>
              </details>
            </>
          )}
        </>
      )}
    </main>
  );
}
