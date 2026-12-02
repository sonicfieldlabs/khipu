import { useCallback, useRef, useState } from "react";
import { request } from "./api";
import { useKhipu } from "./KhipuContext";

type Folder = {
  id: string;
  path: string;
  enabled: boolean;
  log_audio: "audio" | "accounts_only" | "nothing";
  read_at: string | null;
  files: number;
  seconds: number;
  skipped: number;
};
type Retention = {
  revision: number;
  mode: "until_removed" | "after_last_listening";
  days: number;
};
type Pool = {
  id: string;
  name: string;
  revision: number;
  folders: Folder[];
  builtin?: boolean;
  available?: boolean;
  reason?: string;
  files?: number;
  store?: { bytes_used: number; bytes_limit: number };
  retention?: Retention;
};
type PoolFile = {
  ref: string;
  name: string | null;
  duration: number | null;
  enabled?: boolean;
  state?: string;
  heard: { times: number; last_at: string | null };
};

const base = "/api/owner/pools";
const mebibytes = (bytes: number) => `${(bytes / 1048576).toFixed(1)} MiB`;
const clock = (seconds: number) => {
  const whole = Math.round(seconds);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min ${whole % 60} s`;
};
const LOG_AUDIO: [Folder["log_audio"], string][] = [
  ["accounts_only", "Accounts only on the log"],
  ["audio", "Audio and accounts on the log"],
  ["nothing", "Nothing on the log"],
];

/**
 * Pools: named folders a session may hear, kept per workspace, and the pool remote, which holds
 * what the phone sends. A folder is read again only when asked; a file is checked against its
 * digest before every listening.
 */
export function PoolsPanel() {
  const { setOptions } = useKhipu();
  const [pools, setPools] = useState<Pool[] | null>(null);
  const [roots, setRoots] = useState<string[]>([]);
  const [shown, setShown] = useState<{
    pool: string;
    files: PoolFile[];
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [newId, setNewId] = useState("");
  const [newName, setNewName] = useState("");
  const [adding, setAdding] = useState<Record<string, string>>({});
  const [days, setDays] = useState(14);
  const opened = useRef(false);

  const refresh = useCallback(async () => {
    const [listing, folders] = await Promise.all([
      request<{ pools: Pool[] }>(base),
      request<{ roots: string[] }>("/api/owner/sources/folders"),
    ]);
    setPools(listing.pools);
    setRoots(folders.roots);
    const kept = listing.pools.find((p) => p.builtin)?.retention;
    if (kept) setDays(kept.days);
  }, []);

  async function perform(action: () => Promise<string | void>) {
    setBusy(true);
    setNotice("");
    try {
      const said = await action();
      await refresh();
      if (said) setNotice(said);
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "Pools are unavailable",
      );
    } finally {
      setBusy(false);
    }
  }

  const save = (pool: Pick<Pool, "id" | "revision">, changes: object) =>
    request<Pool>(`${base}/${encodeURIComponent(pool.id)}`, {
      method: "PUT",
      body: { changes, expected_revision: pool.revision },
      fallback: "The pool was not saved",
    });

  const folderChanges = (folders: Folder[]) =>
    folders.map(({ path, enabled, log_audio }) => ({
      path,
      enabled,
      log_audio,
    }));

  function changeFolder(pool: Pool, id: string, update: Partial<Folder>) {
    void perform(async () => {
      await save(pool, {
        folders: folderChanges(
          pool.folders.map((f) => (f.id === id ? { ...f, ...update } : f)),
        ),
      });
    });
  }

  function showFiles(pool: Pool) {
    void perform(async () => {
      const listing = await request<{
        files: PoolFile[];
        total: number | null;
      }>(`${base}/${encodeURIComponent(pool.id)}/files?limit=100`);
      setShown({ pool: pool.id, files: listing.files });
      return listing.total != null && listing.total > listing.files.length
        ? `Showing the first ${listing.files.length} of ${listing.total} files.`
        : undefined;
    });
  }

  function select(file: PoolFile) {
    const label = file.name ?? file.ref;
    setOptions((o) => ({
      ...o,
      source: {
        ...o.source,
        folder_sweep: undefined,
        kind: "file",
        ref: file.ref,
        label,
        start_seconds: 0,
      },
    }));
    setNotice(
      `Selected ${label}. A run hears up to 60 seconds of it; a session will hear it whole.`,
    );
  }

  const remote = pools?.find((p) => p.builtin);
  const own = pools?.filter((p) => !p.builtin) ?? [];

  return (
    <details
      className="source-card"
      onToggle={(event) => {
        if (event.currentTarget.open && !opened.current) {
          opened.current = true;
          void perform(async () => {});
        }
      }}
    >
      <summary>Pools · folders a session may hear</summary>
      <p>
        A pool names folders inside the allowed roots
        {roots.length ? ` (${roots.join(", ")})` : ""}. Reading a folder takes
        at most 1 GiB, 10,000 entries and 60 seconds; a file holds 96 MiB at
        most. Each pool belongs to this workspace.
      </p>

      {remote && (
        <fieldset disabled={busy}>
          <legend>remote · what the phone sends</legend>
          {remote.available === false ? (
            <p>{remote.reason}</p>
          ) : (
            <>
              <small>
                {remote.files ?? 0} sounds ·{" "}
                {mebibytes(remote.store?.bytes_used ?? 0)} of{" "}
                {mebibytes(remote.store?.bytes_limit ?? 0)} held. A send that
                would pass the limit is refused; nothing is removed to make
                room.
              </small>
              {remote.retention && (
                <div className="signal-options">
                  <label>
                    <input
                      type="radio"
                      name="arrival-retention"
                      checked={remote.retention.mode === "until_removed"}
                      onChange={() =>
                        void perform(async () => {
                          await request("/api/owner/arrivals/retention", {
                            method: "PUT",
                            body: {
                              changes: { mode: "until_removed" },
                              expected_revision: remote.retention!.revision,
                            },
                          });
                          return "Sounds from the phone are kept until you remove them.";
                        })
                      }
                    />{" "}
                    Keep until I remove them
                  </label>
                  <label>
                    <input
                      type="radio"
                      name="arrival-retention"
                      checked={remote.retention.mode === "after_last_listening"}
                      onChange={() =>
                        void perform(async () => {
                          await request("/api/owner/arrivals/retention", {
                            method: "PUT",
                            body: {
                              changes: { mode: "after_last_listening", days },
                              expected_revision: remote.retention!.revision,
                            },
                          });
                          return `Sounds from the phone are kept ${days} days after their last listening.`;
                        })
                      }
                    />{" "}
                    Remove them{" "}
                    <input
                      type="number"
                      min={1}
                      max={365}
                      value={days}
                      aria-label="Days after the last listening"
                      onChange={(e) => {
                        const next = Number(e.target.value);
                        setDays(
                          Number.isFinite(next)
                            ? Math.max(1, Math.min(365, Math.round(next)))
                            : 1,
                        );
                      }}
                      onBlur={() => {
                        if (
                          remote.retention?.mode === "after_last_listening" &&
                          days !== remote.retention.days
                        ) {
                          void perform(async () => {
                            await request("/api/owner/arrivals/retention", {
                              method: "PUT",
                              body: {
                                changes: { mode: "after_last_listening", days },
                                expected_revision: remote.retention!.revision,
                              },
                            });
                            return `Sounds from the phone are kept ${days} days after their last listening.`;
                          });
                        }
                      }}
                    />{" "}
                    days after their last listening
                    {remote.retention.mode === "after_last_listening" &&
                      days !== remote.retention.days && (
                        <>
                          {" "}
                          <button
                            type="button"
                            onClick={() =>
                              void perform(async () => {
                                await request("/api/owner/arrivals/retention", {
                                  method: "PUT",
                                  body: {
                                    changes: {
                                      mode: "after_last_listening",
                                      days,
                                    },
                                    expected_revision:
                                      remote.retention!.revision,
                                  },
                                });
                                return `Sounds from the phone are kept ${days} days after their last listening.`;
                              })
                            }
                          >
                            Save days
                          </button>
                        </>
                      )}
                  </label>
                </div>
              )}
              <button onClick={() => showFiles(remote)}>Show its sounds</button>
            </>
          )}
        </fieldset>
      )}

      {own.map((pool) => (
        <fieldset key={pool.id} disabled={busy}>
          <legend>
            {pool.name} <span className="mono">{pool.id}</span>
          </legend>
          {pool.folders.map((folder) => (
            <div key={folder.id} className="signal-options">
              <span className="mono">{folder.path}</span>
              <small>
                {folder.read_at
                  ? `${folder.files} files · ${clock(folder.seconds)}${folder.skipped ? ` · ${folder.skipped} skipped` : ""} · read ${new Date(folder.read_at).toLocaleString()}`
                  : "Not read yet"}
              </small>
              <label>
                <input
                  type="checkbox"
                  checked={folder.enabled}
                  onChange={(e) =>
                    changeFolder(pool, folder.id, { enabled: e.target.checked })
                  }
                />{" "}
                Offered to sessions
              </label>
              <select
                value={folder.log_audio}
                aria-label="What the log may show of this folder"
                onChange={(e) =>
                  changeFolder(pool, folder.id, {
                    log_audio: e.target.value as Folder["log_audio"],
                  })
                }
              >
                {LOG_AUDIO.map(([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
              </select>
              <button
                onClick={() =>
                  void perform(async () => {
                    const read = await request<{
                      files: number;
                      skipped: number;
                    }>(
                      `${base}/${encodeURIComponent(pool.id)}/folders/${encodeURIComponent(folder.id)}/read`,
                      {
                        method: "POST",
                        timeout: 90000,
                      },
                    );
                    return `Read ${folder.path}: ${read.files} files${read.skipped ? `, ${read.skipped} skipped` : ""}.`;
                  })
                }
              >
                Read again
              </button>
              <button
                className="quiet"
                onClick={() =>
                  void perform(async () => {
                    await save(pool, {
                      folders: folderChanges(
                        pool.folders.filter((f) => f.id !== folder.id),
                      ),
                    });
                    return `Removed ${folder.path} from ${pool.name}. Its files stay where they are.`;
                  })
                }
              >
                Remove folder
              </button>
            </div>
          ))}
          <label>
            Add a folder
            <input
              value={adding[pool.id] ?? ""}
              placeholder={
                roots[0] ? `${roots[0]}/…` : "A folder inside an allowed root"
              }
              onChange={(e) =>
                setAdding((a) => ({ ...a, [pool.id]: e.target.value }))
              }
            />
          </label>
          <button
            disabled={!adding[pool.id]?.trim()}
            onClick={() =>
              void perform(async () => {
                await save(pool, {
                  folders: [
                    ...folderChanges(pool.folders),
                    { path: adding[pool.id].trim() },
                  ],
                });
                setAdding((a) => ({ ...a, [pool.id]: "" }));
                return "Folder added. Read it to list its files.";
              })
            }
          >
            Add
          </button>{" "}
          <button onClick={() => showFiles(pool)}>Show its files</button>{" "}
          <button
            className="quiet"
            onClick={() => {
              if (
                !window.confirm(
                  `Remove the pool ${pool.name}? Its folders and files stay where they are.`,
                )
              )
                return;
              void perform(async () => {
                await request(`${base}/${encodeURIComponent(pool.id)}`, {
                  method: "DELETE",
                });
                return `Removed the pool ${pool.name}.`;
              });
            }}
          >
            Remove pool
          </button>
        </fieldset>
      ))}

      <fieldset disabled={busy}>
        <legend>A new pool</legend>
        <label>
          Id
          <input
            value={newId}
            placeholder="field-recordings"
            onChange={(e) => setNewId(e.target.value.toLowerCase())}
          />
        </label>
        <label>
          Name
          <input value={newName} onChange={(e) => setNewName(e.target.value)} />
        </label>
        <button
          disabled={!newId || !newName}
          onClick={() =>
            void perform(async () => {
              await save(
                { id: newId, revision: 0 },
                { name: newName, folders: [] },
              );
              setNewId("");
              setNewName("");
              return `Made the pool ${newName}. Add its folders.`;
            })
          }
        >
          Make pool
        </button>
      </fieldset>

      {shown && (
        <div className="signal-options">
          <strong>{shown.pool}</strong>
          {shown.files.map((file) => (
            <div key={file.ref}>
              <button
                disabled={file.enabled === false}
                onClick={() => select(file)}
              >
                {file.name ?? file.ref}
                {file.duration ? ` · ${clock(file.duration)}` : ""}
              </button>{" "}
              <small>
                {file.heard.times
                  ? `heard ${file.heard.times}×${file.heard.last_at ? ` · last ${new Date(file.heard.last_at).toLocaleString()}` : ""}`
                  : "not heard in this workspace"}
              </small>
            </div>
          ))}
          {!shown.files.length && <p>No files.</p>}
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
    </details>
  );
}
