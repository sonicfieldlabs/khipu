import { useEffect, useRef, useState } from "react";
import { benchmarkApi } from "./useBenchmark";
import { PrivateEvidence, useEvalAction } from "./PrivateEvidence";
import CollectionPage, {
  usePage,
  pageParams,
  pagedUrl,
  type PageInfo,
} from "./CollectionPage";
import type { Dataset } from "./Datasets";
import { label } from "./state";

type Capacity = {
  configured: boolean;
  partial: boolean;
  elapsed_ms: number;
  scope: string;
  retention: string;
  limits: unknown;
  collections: {
    kind: string;
    count: number;
    bytes: number;
    count_limit: number | null;
    byte_limit: number | null;
    remaining_bytes: number | null;
    state: string;
    partial: boolean;
  }[];
};
type Archive = {
  id: string;
  origin: string;
  campaigns: number;
  counts: Record<string, number>;
};
type Maintenance = { id: string; bytes: number; reason: string };
type Preview = { sha256: string; plan: unknown; capacity?: unknown };
const bytes = (value: number | null) =>
  value === null ? "—" : `${(value / 1024 / 1024).toFixed(2)} MiB`;
export default function Manage() {
  return (
    <PrivateEvidence>
      <ManageWorkspace />
    </PrivateEvidence>
  );
}
function ManageWorkspace() {
  const { run, busy, error } = useEvalAction();
  const outcome = useRef<HTMLParagraphElement>(null);
  const page = usePage();
  const [capacity, setCapacity] = useState<Capacity | null>(null);
  const [maintenance, setMaintenance] = useState<Maintenance[]>([]);
  const [archives, setArchives] = useState<Archive[]>([]);
  const [info, setInfo] = useState<PageInfo | null>(null);
  const [revision, setRevision] = useState(0);
  const [readError, setReadError] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [removal, setRemoval] = useState<Preview | null>(null);
  const [message, setMessage] = useState("");
  const [archive, setArchive] = useState("");
  const [name, setName] = useState("");
  const [rights, setRights] = useState(false);
  const [provision, setProvision] = useState<Preview | null>(null);
  const [made, setMade] = useState<Dataset | null>(null);
  useEffect(() => {
    if (message || error) outcome.current?.focus();
  }, [message, error]);
  useEffect(() => {
    let current: AbortController | undefined;
    let lease: ReturnType<typeof setTimeout> | undefined;
    let running = false;
    const clear = () => {
      setCapacity(null);
      setArchives([]);
      setMaintenance([]);
      setInfo(null);
      setRemoval(null);
      setProvision(null);
      setSelected([]);
      setMade(null);
    };
    const load = async () => {
      if (running) return;
      running = true;
      const c = new AbortController();
      current = c;
      try {
        const [cap, p] = await Promise.all([
          benchmarkApi<Capacity>("/capacity", { signal: c.signal }),
          benchmarkApi<{
            packages: Archive[];
            page?: PageInfo & { maintenance?: Maintenance[] };
          }>(pagedUrl("/packages", pageParams(page)), { signal: c.signal }),
        ]);
        if (!c.signal.aborted) {
          setCapacity(cap);
          setArchives(p.packages);
          setMaintenance(p.page?.maintenance ?? []);
          setInfo(p.page ?? null);
          setReadError("");
          clearTimeout(lease);
          lease = setTimeout(clear, 30000);
        }
      } catch (e) {
        if (!c.signal.aborted) {
          clear();
          setReadError((e as Error).message);
        }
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
  }, [revision, page.offset, page.cohort, page.revision]);
  useEffect(() => {
    setProvision(null);
    setMade(null);
  }, [archive, name, rights]);
  useEffect(() => {
    if (!provision && !removal) return;
    const timer = setTimeout(() => {
      setProvision(null);
      setRemoval(null);
    }, 30000);
    return () => clearTimeout(timer);
  }, [provision, removal]);
  const refresh = () => {
    page.reset();
    setRevision((n) => n + 1);
  };
  return (
    <section className="benchmark-manage" aria-label="Manage Eval workspace">
      <h2>Manage Eval workspace</h2>
      <p>
        Inspect local capacity, provision a dataset from a verified archive, and
        remove selected archive copies. Preparation does not start a model or a
        campaign.
      </p>
      {(error || readError) && (
        <p role="alert" ref={error ? outcome : undefined} tabIndex={-1}>
          {error || readError}
        </p>
      )}
      {message && (
        <p role="status" ref={outcome} tabIndex={-1}>
          {message}
        </p>
      )}
      <button disabled={busy} onClick={refresh}>
        Refresh capacity and archives
      </button>
      {capacity && (
        <>
          <h3>Capacity</h3>
          {!capacity.configured && (
            <p>
              No workspace storage is configured.{" "}
              <a href="/workspaces">Create or activate a workspace</a> before
              preparing Eval data.
            </p>
          )}
          <p>
            {capacity.scope}. Measured in {capacity.elapsed_ms.toFixed(1)} ms.
          </p>
          {capacity.partial && (
            <p role="alert">
              Some metadata was skipped; these totals are incomplete. Inspect
              storage before relying on remaining capacity.
            </p>
          )}
          <div
            className="benchmark-table-scroll"
            role="region"
            aria-label="Eval capacity"
            tabIndex={0}
          >
            <table>
              <caption>Current local counts and fixed admission limits</caption>
              <thead>
                <tr>
                  <th>Collection</th>
                  <th>Count / limit</th>
                  <th>Logical bytes / limit</th>
                  <th>Remaining bytes</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
                {capacity.collections.map((r) => (
                  <tr key={r.kind}>
                    <th scope="row">{label(r.kind)}</th>
                    <td>
                      {r.count} / {r.count_limit ?? "—"}
                    </td>
                    <td>
                      {bytes(r.bytes)} / {bytes(r.byte_limit)}
                    </td>
                    <td>{bytes(r.remaining_bytes)}</td>
                    <td>
                      {label(r.state)}
                      {r.partial ? " · incomplete" : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <details>
            <summary>Input, collection and package limits</summary>
            <pre>{JSON.stringify(capacity.limits, null, 2)}</pre>
          </details>
          <p>{capacity.retention}</p>
        </>
      )}
      <h3>Archive copies</h3>
      <CollectionPage
        title="managed archives"
        info={info}
        change={page.set}
        busy={busy}
      />
      {!archives.length && !maintenance.length && (
        <p>
          No archive copies on this page. Prepare a dataset or study export, or
          import a package in Data.
        </p>
      )}
      {archives.map((a) => (
        <label className="benchmark-choice" key={a.id}>
          <input
            type="checkbox"
            disabled={
              busy || (!selected.includes(a.id) && selected.length >= 20)
            }
            checked={selected.includes(a.id)}
            onChange={(e) => {
              setRemoval(null);
              setSelected((v) =>
                e.target.checked ? [...v, a.id] : v.filter((x) => x !== a.id),
              );
            }}
          />
          {label(a.origin)} · {a.id.slice(0, 12)} · {a.campaigns} campaigns
        </label>
      ))}
      {maintenance.map((a) => (
        <label className="benchmark-choice" key={a.id}>
          <input
            type="checkbox"
            checked={selected.includes(a.id)}
            disabled={
              busy || (!selected.includes(a.id) && selected.length >= 20)
            }
            onChange={(e) => {
              setRemoval(null);
              setSelected((v) =>
                e.target.checked ? [...v, a.id] : v.filter((id) => id !== a.id),
              );
            }}
          />
          Unavailable archive · {a.id.slice(0, 12)} · {bytes(a.bytes)} ·{" "}
          {a.reason}
        </label>
      ))}
      <p>{selected.length} copies selected across pages.</p>
      <button
        disabled={busy || !selected.length}
        onClick={() =>
          void run(async (signal) => {
            setRemoval(null);
            const p = await benchmarkApi<Preview>("/retention/preview", {
              body: { package_ids: selected },
              signal,
            });
            if (!signal.aborted) setRemoval(p);
          })
        }
      >
        Preview archive removal
      </button>
      <button
        disabled={busy || !selected.length}
        onClick={() => {
          setSelected([]);
          setRemoval(null);
        }}
      >
        Clear removal selection
      </button>
      {removal && (
        <section aria-label="Archive removal preview">
          <p>
            Confirm removal of these local archive copies. Original audio,
            campaign journals, evaluations and external copies are retained.
          </p>
          <pre>{JSON.stringify(removal.plan, null, 2)}</pre>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                await benchmarkApi("/retention/remove", {
                  body: { package_ids: selected, expected: removal.sha256 },
                  signal,
                });
                if (!signal.aborted) {
                  setRemoval(null);
                  setSelected([]);
                  setMessage(
                    "Selected archive copies removed. Source evidence was retained.",
                  );
                  refresh();
                }
              })
            }
          >
            Remove reviewed archive copies
          </button>
        </section>
      )}
      <h3>Provision audio in this workspace</h3>
      <p>
        First import a dataset or study package in Data. Provisioning creates a
        local dataset with preserved bytes, membership and crop provenance.
        References and judgments remain historical archive evidence.
        Owner-linked recordings require provisioning through their original
        owner.
      </p>
      <form
        className="benchmark-filters"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async (signal) => {
            setProvision(null);
            const p = await benchmarkApi<Preview>(
              "/preparation/provision/preview",
              {
                body: { package_id: archive, name, rights_attestation: rights },
                signal,
                timeout: 60000,
              },
            );
            if (!signal.aborted) setProvision(p);
          });
        }}
      >
        <fieldset disabled={busy || capacity?.configured === false}>
          <label>
            Dataset archive
            <select
              required
              value={archive}
              onChange={(e) => setArchive(e.target.value)}
            >
              <option value="">Choose a dataset or study archive</option>
              {archive && !archives.some((a) => a.id === archive) && (
                <option value={archive}>
                  Selected archive · {archive.slice(0, 12)}
                </option>
              )}
              {archives
                .filter((a) => (a.counts.datasets ?? 0) > 0)
                .map((a) => (
                  <option key={a.id}>{a.id}</option>
                ))}
            </select>
          </label>
          <label>
            Provisioned dataset name
            <input
              value={name}
              required
              maxLength={160}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              required
              checked={rights}
              onChange={(e) => setRights(e.target.checked)}
            />
            I have permission to copy this audio into the current workspace
          </label>
          <button>Preview dataset provisioning</button>
        </fieldset>
      </form>
      {provision && (
        <section aria-label="Dataset provisioning preview">
          <pre>{JSON.stringify(provision, null, 2)}</pre>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                const r = await benchmarkApi<{
                  status: string;
                  dataset: Dataset | null;
                  remaining?: number;
                  completed?: unknown[];
                }>("/preparation/provision/save", {
                  body: {
                    package_id: archive,
                    name,
                    rights_attestation: rights,
                    expected: provision.sha256,
                  },
                  signal,
                  timeout: 60000,
                });
                if (!signal.aborted) {
                  setProvision(null);
                  setMade(r.dataset);
                  setMessage(
                    r.status === "partial"
                      ? `Provisioning interrupted: ${r.completed?.length ?? 0} audio steps retained; ${r.remaining} steps remain. Preview the same request to resume. No model was started.`
                      : "Dataset provisioned. No campaign or model was started.",
                  );
                  refresh();
                }
              })
            }
          >
            Provision reviewed dataset
          </button>
        </section>
      )}
      {made && (
        <p>
          <a href={`/eval?view=datasets&dataset=${made.id}`}>
            Open {made.body.name} and its exercise presets
          </a>
        </p>
      )}
      <details>
        <summary>Local operator workflow</summary>
        <ol>
          <li>
            <a href="/eval?view=datasets">Prepare audio</a>: upload files,
            record rights and freeze exact exercise membership.
          </li>
          <li>
            Curate independent references. Use reference adjudication to
            reconcile two curators, or three for Acousmatic Contract.
          </li>
          <li>
            <a href="/eval?view=studies">Design a study</a>: choose comparison
            axes, preview and freeze. Starting is a separate action.
          </li>
          <li>
            <a href="/eval?view=runs">Inspect Runs</a> for pause, stop, resume
            or uncertain work. Never resubmit an unknown operation.
          </li>
          <li>
            <a href="/eval?view=review">Review independently</a>, then select
            agreeing reviews or adjudication in the study comparison.
          </li>
          <li>
            <a href="/eval?view=data">Export and replay</a> private evidence.
            Importing does not create executable work.
          </li>
          <li>
            Use Manage to provision a copied dataset explicitly or remove
            selected archive copies. Original source evidence has no automatic
            expiry.
          </li>
        </ol>
        <p>
          Live-owner qualification, real audio listening, independent reference
          quality and evaluator calibration remain separate from software
          checks. Generated conformance results cannot rank models.
        </p>
      </details>
    </section>
  );
}
