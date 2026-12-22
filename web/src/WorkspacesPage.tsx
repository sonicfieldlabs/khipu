import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { request } from "./api";
import { approveDraftReplacement } from "./draftGuards";
import EvalPresets from "./benchmark/Presets";
import { ConfirmDialog } from "./ConfirmDialog";
import { Inspected, Inspector, SelectRow } from "./Inspector";
import { Help, PageHead, StatusChip } from "./ui";

type Workspace = {
  id: string;
  slug: string;
  name: string;
  kind: string;
  description: string;
  archived: boolean;
  counts: {
    records: number | null;
    runs: number | null;
    programs: number | null;
  };
  summary_states?: Record<string, string>;
  state?: string;
  detail?: string;
  created_at?: string | null;
  created_with?: string | null;
  adoption_receipt?: {
    contract: string;
    receipt: string;
    created_at: string;
    source_digests: string[];
  } | null;
  eval_preset?: { id: string; sha256: string } | null;
  external_roots?: number;
};
type Restart = { path: string; title: string; confirm: string; name?: string };
type Listing = {
  workspaces: Workspace[];
  active_id: string | null;
  pending_id: string | null;
  restart_available: boolean;
  restart_in_progress: boolean;
};

function summaryCount(workspace: Workspace, label: keyof Workspace["counts"]) {
  const count = workspace.counts[label];
  if (count != null) return count;
  const descriptions: Record<string, string> = {
    missing: "No store yet",
    wal_pending: "Count pending saved updates",
    unsupported_schema: "Count unavailable for this store",
    locked: "Store busy",
    corrupt: "Store unreadable",
    unavailable: "Count unavailable",
  };
  return (
    descriptions[workspace.summary_states?.[label] ?? ""] ?? "Count unavailable"
  );
}

export default function WorkspacesPage() {
  const [listing, setListing] = useState<Listing | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [restartWait, setRestartWait] = useState(0);
  const restarting = restartWait > 0;
  const restoreDraftGuard = useRef<(() => void) | null>(null);
  const load = () =>
    request<Listing>("/api/owner/workspaces", { limit: 256 * 1024 })
      .then((value) => {
        setListing(value);
        setError("");
      })
      .catch((e) => setError(e.message));
  useEffect(() => void load(), []);
  useEffect(() => {
    if (!restartWait) return;
    let cancelled = false;
    const watch = async () => {
      const deadline = Date.now() + restartWait * 1000;
      while (!cancelled && Date.now() < deadline) {
        await new Promise((resolve) => window.setTimeout(resolve, 750));
        if (cancelled) return;
        try {
          // A successful response from the new generation causes the shared
          // workspace guard to reload this page automatically.
          await request("/runtime.json", { limit: 4096 });
        } catch {
          // The supervisor briefly takes Khipu offline while replacing it.
        }
      }
      if (!cancelled) {
        restoreDraftGuard.current?.();
        restoreDraftGuard.current = null;
        setRestartWait(0);
        setMessage("");
        setError(
          "Khipu could not verify the restart in time. Check the launcher log and the active workspace.",
        );
      }
    };
    void watch();
    return () => {
      cancelled = true;
      restoreDraftGuard.current?.();
      restoreDraftGuard.current = null;
    };
  }, [restartWait]);
  const act = async (
    path: string,
    method: "POST" | "PUT",
    body?: unknown,
  ): Promise<boolean> => {
    const rollback = /\/(open|restart)$/.test(path)
      ? approveDraftReplacement("Continue replacing this workspace")
      : () => {};
    if (!rollback) return false;
    setError("");
    setMessage("");
    try {
      const receipt = await request<any>(path, { method, body });
      setMessage(
        receipt.status === "restart_requested"
          ? "Restarting Khipu. The page will reload when the new workspace generation is verified."
          : receipt.status === "pending_restart"
            ? "Restart pending. Start the supervised launcher to verify and activate it."
            : `Workspace ${receipt.status}.`,
      );
      if (receipt.status === "restart_requested") {
        restoreDraftGuard.current = rollback;
        setRestartWait(receipt.wait_seconds ?? 90);
      } else rollback();
      await load();
      return true;
    } catch (e) {
      rollback();
      setError((e as Error).message);
      return false;
    }
  };
  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const ok = await act("/api/owner/workspaces", "POST", {
      slug: data.get("slug"),
      name: data.get("name"),
      kind: "project",
      description: data.get("description"),
    });
    if (ok) form.reset();
  };
  const activeWorkspace = listing?.workspaces.find(
    (workspace) => workspace.id === listing.active_id,
  );
  const [selectedSlug, setSelectedSlug] = useState("");
  const [confirming, setConfirming] = useState<
    (Restart & { active: number | null }) | null
  >(null);
  const selected = listing?.workspaces.find(
    (workspace) => workspace.slug === selectedSlug,
  );
  const stateOf = (workspace: Workspace) =>
    workspace.state === "invalid"
      ? { label: "manifest unavailable", tone: "alert" as const }
      : listing?.active_id === workspace.id
        ? { label: "active and verified", tone: undefined }
        : listing?.pending_id === workspace.id
          ? { label: "pending restart", tone: "caution" as const }
          : workspace.archived
            ? { label: "archived", tone: "muted" as const }
            : { label: "inactive", tone: "muted" as const };
  // A restart loses work in progress: say how much before asking (DESIGN.md §5, danger).
  async function askRestart(restart: Restart) {
    let active: number | null = null;
    try {
      active = (
        await request<{ active: number }>("/api/owner/transport/state", {
          limit: 256 * 1024,
        })
      ).active;
    } catch {
      active = null;
    }
    setConfirming({ ...restart, active });
  }
  const restartLabel = listing?.restart_available ? "Open & restart" : "Open";
  const inspector = selected ? (
    <Inspector
      selection={selected.slug}
      title={selected.state === "invalid" ? selected.slug : selected.name}
      meta={selected.id || selected.slug}
      onClose={() => {
        setSelectedSlug("");
        setEditing(null);
      }}
    >
      <p>
        <StatusChip
          active={listing?.active_id === selected.id}
          tone={stateOf(selected).tone}
        >
          {stateOf(selected).label}
        </StatusChip>{" "}
        {selected.kind}
      </p>
      {selected.state === "invalid" ? (
        <p className="failure-band">Manifest unavailable: {selected.detail}</p>
      ) : (
        <>
          <p>{selected.description || "No description."}</p>
          <dl>
            <dt>Slug</dt>
            <dd className="mono">{selected.slug}</dd>
            <dt>Created</dt>
            <dd>
              {selected.created_at
                ? new Date(selected.created_at).toLocaleString()
                : selected.created_at === null
                  ? "not recorded in the manifest"
                  : "not reported"}
              {selected.created_with && (
                <small className="mono"> · {selected.created_with}</small>
              )}
            </dd>
            <dt>Memory</dt>
            <dd>{summaryCount(selected, "records")}</dd>
            <dt>Runs</dt>
            <dd>{summaryCount(selected, "runs")}</dd>
            <dt>Programs</dt>
            <dd>{summaryCount(selected, "programs")}</dd>
            <dt>External roots</dt>
            <dd>{selected.external_roots ?? "not reported"}</dd>
          </dl>
          <section aria-label="Adoption receipt">
            <h3>Adoption receipt</h3>
            {selected.adoption_receipt === undefined ? (
              <p className="source-detail">
                Not reported by this Khipu's workspace listing.
              </p>
            ) : selected.adoption_receipt ? (
              <dl>
                <dt>Adopted</dt>
                <dd>
                  {new Date(
                    selected.adoption_receipt.created_at,
                  ).toLocaleString()}
                </dd>
                <dt>Receipt</dt>
                <dd className="mono">{selected.adoption_receipt.receipt}</dd>
                <dt>Sources</dt>
                <dd>
                  {selected.adoption_receipt.source_digests.length} digest
                  {selected.adoption_receipt.source_digests.length === 1
                    ? ""
                    : "s"}
                </dd>
              </dl>
            ) : (
              <p className="source-detail">
                None: this workspace was created here, not adopted.
              </p>
            )}
          </section>
          <section aria-label="Template binding">
            <h3>Template binding</h3>
            {selected.eval_preset === undefined ? (
              <p className="source-detail">
                Not reported by this Khipu's workspace listing.
              </p>
            ) : selected.eval_preset ? (
              <dl>
                <dt>Eval preset</dt>
                <dd className="mono">{selected.eval_preset.id}</dd>
                <dt>SHA-256</dt>
                <dd className="mono break">{selected.eval_preset.sha256}</dd>
              </dl>
            ) : (
              <p className="source-detail">No Eval template is bound.</p>
            )}
          </section>
          <div className="control-actions">
            {!selected.archived && listing?.active_id !== selected.id && (
              <button
                className="danger"
                disabled={restarting}
                onClick={() =>
                  void askRestart({
                    path: `/api/owner/workspaces/${selected.slug}/open`,
                    title: `Open ${selected.name}?`,
                    confirm: restartLabel,
                    name: selected.name,
                  })
                }
              >
                {restartLabel}
              </button>
            )}
            <button
              disabled={restarting}
              onClick={() =>
                setEditing(editing === selected.id ? null : selected.id)
              }
            >
              Rename
            </button>
            {selected.archived ? (
              <button
                disabled={restarting}
                onClick={() =>
                  void act(
                    `/api/owner/workspaces/${selected.slug}/unarchive`,
                    "POST",
                  )
                }
              >
                Unarchive
              </button>
            ) : listing?.active_id !== selected.id &&
              listing?.pending_id !== selected.id ? (
              <button
                disabled={restarting}
                onClick={() =>
                  void act(
                    `/api/owner/workspaces/${selected.slug}/archive`,
                    "POST",
                  )
                }
              >
                Archive
              </button>
            ) : null}
          </div>
          {editing === selected.id && (
            <form
              className="workspace-rename"
              onSubmit={(event) => {
                event.preventDefault();
                const data = new FormData(event.currentTarget);
                void act(`/api/owner/workspaces/${selected.slug}`, "PUT", {
                  name: data.get("name"),
                  description: data.get("description"),
                });
                setEditing(null);
              }}
            >
              <label>
                Name
                <input
                  name="name"
                  required
                  maxLength={120}
                  defaultValue={selected.name}
                />
              </label>
              <label>
                Description
                <textarea
                  name="description"
                  maxLength={1000}
                  defaultValue={selected.description}
                />
              </label>
              <button type="submit">Save name</button>
            </form>
          )}
        </>
      )}
    </Inspector>
  ) : null;
  return (
    <main id="main" className="workspace-page">
      <PageHead
        title="Workspaces"
        sub={`local contexts · ${activeWorkspace ? activeWorkspace.name + " active" : "none active"}`}
      >
        {listing?.restart_available && activeWorkspace && (
          <button
            className="danger"
            disabled={restarting || listing.restart_in_progress}
            onClick={() =>
              void askRestart({
                path: `/api/owner/workspaces/${activeWorkspace.slug}/restart`,
                title: "Restart Khipu?",
                confirm: "Restart Khipu",
              })
            }
          >
            {restarting || listing.restart_in_progress
              ? "Restarting…"
              : "Restart Khipu"}
          </button>
        )}
      </PageHead>
      {message && (
        <p role="status" className="workspace-message">
          {message}
        </p>
      )}
      {error && (
        <p role="alert" className="failure-band">
          {error}
        </p>
      )}
      <Inspected inspector={inspector}>
        <section aria-labelledby="workspaces-title">
          <h2 id="workspaces-title" className="sr-only">
            Available workspaces
          </h2>
          <div className="table-wrap">
            <table className="workspace-table">
              <thead>
                <tr>
                  <th>Workspace</th>
                  <th>Kind</th>
                  <th>State</th>
                  <th className="num">Memory</th>
                  <th className="num">Runs</th>
                  <th className="num">Programs</th>
                </tr>
              </thead>
              <tbody>
                {listing?.workspaces.map((workspace) => (
                  <tr
                    key={workspace.id || workspace.slug}
                    data-selected={workspace.slug === selectedSlug}
                  >
                    <td>
                      <SelectRow
                        selected={workspace.slug === selectedSlug}
                        onSelect={() =>
                          setSelectedSlug(
                            workspace.slug === selectedSlug
                              ? ""
                              : workspace.slug,
                          )
                        }
                      >
                        {workspace.state === "invalid"
                          ? workspace.slug
                          : workspace.name}
                      </SelectRow>
                      <small className="mono break">{workspace.slug}</small>
                    </td>
                    <td>{workspace.kind || "—"}</td>
                    <td>
                      <StatusChip
                        active={listing.active_id === workspace.id}
                        tone={stateOf(workspace).tone}
                      >
                        {stateOf(workspace).label}
                      </StatusChip>
                    </td>
                    {workspace.state === "invalid" ? (
                      <td colSpan={3}>—</td>
                    ) : (
                      <>
                        <td className="num">
                          {summaryCount(workspace, "records")}
                        </td>
                        <td className="num">
                          {summaryCount(workspace, "runs")}
                        </td>
                        <td className="num">
                          {summaryCount(workspace, "programs")}
                        </td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
            {!listing && !error && <p role="status">Reading workspaces…</p>}
          </div>
        </section>
        <section className="workspace-create" aria-labelledby="create-title">
          <EvalPresets created={() => void load()} />
          <h2 id="create-title">Create project workspace</h2>
          <form onSubmit={create}>
            <label>
              Name
              <input name="name" required maxLength={120} />
            </label>
            <label>
              Slug
              <input
                name="slug"
                required
                pattern="[a-z0-9](?:[a-z0-9]|-){1,47}"
              />
            </label>
            <label>
              Description
              <textarea name="description" maxLength={1000} />
            </label>
            <button type="submit" disabled={restarting}>
              Create workspace
            </button>
          </form>
        </section>
        <Help summary="About workspaces">
          <p>
            Each workspace has isolated listening, memory, generation and Khipu
            state. Opening one restarts the supervised stack and reloads this
            page after the launcher verifies every owner binding.
          </p>
        </Help>
      </Inspected>
      {confirming && (
        <ConfirmDialog
          title={confirming.title}
          confirm={confirming.confirm}
          onCancel={() => setConfirming(null)}
          onConfirm={() => {
            const { path } = confirming;
            setConfirming(null);
            void act(path, "POST");
          }}
        >
          <p>
            The supervised stack restarts
            {confirming.name ? ` and opens ${confirming.name}` : ""}.
          </p>
          <p>
            {confirming.active == null
              ? "Khipu could not read how many runs are active."
              : confirming.active === 0
                ? "No run is active now."
                : `${confirming.active} active run${confirming.active === 1 ? "" : "s"} will stop. Each is recorded as needing review, and chains, loops and Swarms do not replay their admitted work.`}
          </p>
          <p>
            Transport admission is stopped after the restart; resume it from the
            run bar or Monitor.
          </p>
        </ConfirmDialog>
      )}
    </main>
  );
}
