import { lazy, Suspense, useId, useCallback } from "react";
const AcousticSearch = lazy(() =>
  import("./AcousticSearch").then((m) => ({ default: m.AcousticSearch })),
);
import { usePrivateRead } from "./usePrivateRead";
import { useEffect, useMemo, useRef, useState } from "react";
import { useModalDialog } from "./dialog";
import { openStackSection } from "./stackSections";
import { scoped } from "./api";

export type Sound = {
  retained?: {
    kind: string;
    operation?: string;
    partial?: boolean;
    role?: string;
    request_id?: string;
    sha256?: string;
  };
  key: string;
  sound_id: string;
  title: string;
  created_at: string;
  duration: number | null;
  kind: string;
  provider: string;
  model: string | null;
  parents: string[];
  children: string[];
  memory_ids: string[];
  memory_influences: { record_id: string; sha256: string; excerpt: string }[];
  seed: number | null;
  steps: number | null;
  cfg_scale: number | null;
  mutation: number | null;
  source?: unknown;
  operation?: string;
  inpaint_ranges?: [number, number][];
  generation_receipt?: Record<string, unknown>;
  action_authority?: Record<string, unknown>;
  reasoning_decision_id?: string | null;
  tags?: string[];
};
export function soundLabel(sound: Sound) {
  return `${sound.title.slice(0, 85)} · ${sound.kind} · ${sound.duration == null ? "duration unknown" : sound.duration.toFixed(1) + "s"} · ${sound.key.slice(0, 8)}`;
}
export const generationApi = scoped(
  "/api/owner/generation",
  "The generation service could not complete this request",
);
type Catalog = { items: Sound[]; revision?: string; total?: number };
type Page = Catalog & {
  offset?: number;
  total_count?: number;
  has_more?: boolean;
  unchanged?: boolean;
};

export async function readLibrary(
  signal: AbortSignal,
  previous: Catalog | null,
  recent = false,
): Promise<Catalog> {
  const query = new URLSearchParams({
    limit: recent ? "32" : "512",
    compact: "true",
  });
  if (previous?.revision) query.set("known_revision", previous.revision);
  const first = await generationApi<Page>("/library?" + query, { signal });
  if (first.unchanged) {
    if (previous?.revision && first.revision === previous.revision)
      return previous;
    throw new Error("Unexpected library revision. Refresh sounds.");
  }
  const items: Sound[] = [];
  const total = first.total_count ?? first.items.length;
  if (recent) return { items: first.items, revision: first.revision, total };
  if (total > 50000)
    throw new Error("The library exceeds the 50,000 sound inventory limit.");
  let page = first;
  query.delete("known_revision");
  while (true) {
    signal.throwIfAborted();
    if (
      page.revision !== first.revision ||
      (page.offset ?? 0) !== items.length ||
      (page.total_count ?? total) !== total
    )
      throw new Error("The library changed. Refresh sounds.");
    items.push(...page.items);
    if (items.length === total && !page.has_more) break;
    if (!page.items.length || !first.revision || items.length >= total)
      throw new Error("Incomplete library. Refresh sounds.");
    query.set("revision", first.revision);
    query.set("offset", String(items.length));
    page = await generationApi<Page>("/library?" + query, { signal });
  }
  return { items, revision: first.revision };
}
export function useAudioLibrary(
  version: number,
  enabled = true,
  quickKey?: string,
) {
  const recent = quickKey !== undefined;
  const retained = usePrivateRead<Catalog>({
    key: `library:${version}:${recent ? "recent" : "full"}`,
    enabled,
    interval: 15000,
    load: (signal, previous) => readLibrary(signal, previous, recent),
  });
  const list = retained.value;
  const missing =
    !!quickKey && !!list && !list.items.some((s) => s.key === quickKey);
  const pinned = usePrivateRead<Page>({
    key: `library-pinned:${quickKey}:${list?.revision}`,
    enabled: enabled && missing && /^[a-f0-9]{64}$/.test(quickKey!),
    interval: 15000,
    load: async (signal) => {
      const params = new URLSearchParams({
        key: quickKey!,
        limit: "1",
        compact: "true",
      });
      // GERM binds revisions to the complete filter set. A key lookup has its own revision.
      return generationApi<Page>("/library?" + params, { signal });
    },
  });
  const items = useMemo(() => {
    const extra = pinned.value?.items.find((item) => item.key === quickKey);
    return list && extra ? [extra, ...list.items] : (list?.items ?? []);
  }, [quickKey, pinned.value, list]);
  return {
    items,
    ...(recent && list?.total !== undefined && list.total > items.length
      ? { total: list.total }
      : {}),
    ...(retained.value?.revision ? { revision: retained.value.revision } : {}),
    error: retained.error?.message ?? pinned.error?.message ?? "",
    loading: retained.loading || pinned.loading,
    refresh: useCallback(() => {
      void retained.revalidate();
      void pinned.revalidate();
    }, [retained.revalidate, pinned.revalidate]),
  };
}
export type AudioLibraryState = ReturnType<typeof useAudioLibrary>;

export function AudioJukebox({
  library,
  selected,
  onSelect,
  compact = false,
  single = false,
  generatedOnly = false,
  onPosition,
}: {
  library: AudioLibraryState;
  selected: string[];
  onSelect: (keys: string[]) => void;
  compact?: boolean;
  single?: boolean;
  generatedOnly?: boolean;
  onPosition?: (key: string, seconds: number) => void;
}) {
  const radioGroup = useId();
  const [search, setSearch] = useState("");
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(0);
  const [inspectKey, setInspectKey] = useState<string | null>(null);
  const selectedSound = library.items.find((sound) => sound.key === inspectKey);
  const detail = usePrivateRead<Page>({
    key: `sound:${library.revision}:${inspectKey}`,
    enabled: !!selectedSound && !!library.revision,
    interval: 15000,
    load: (signal) =>
      generationApi("/library?key=" + encodeURIComponent(inspectKey ?? ""), {
        signal,
      }),
  });
  const inspect = library.revision
    ? selectedSound && detail.value?.items.find((s) => s.key === inspectKey)
    : selectedSound;
  const [playError, setPlayError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const [sort, setSort] = useState("recent");
  const server =
    !!library.revision &&
    library.items.length > 512 &&
    !!(search || kind || generatedOnly || sort !== "recent");
  const params = new URLSearchParams({
    limit: "8",
    offset: String(page * 8),
    text: search,
    kind: generatedOnly ? "generated" : kind,
    sort,
    compact: "true",
  });
  const results = usePrivateRead<Page>({
    key: `sounds:${library.revision}:${params}`,
    enabled: server,
    interval: 15000,
    delay: 180,
    load: (signal) => generationApi("/library?" + params, { signal }),
  });
  const rows = useMemo(() => {
    if (server) return results.value?.items ?? [];
    const filtered = library.items.filter(
      (row) =>
        (!generatedOnly || row.kind === "generated") &&
        (!kind || row.kind === kind || row.retained?.kind === kind) &&
        `${row.title} ${row.model ?? ""} ${row.sound_id} ${row.parents.join(" ")} ${row.memory_ids.join(" ")} ${row.memory_influences.map((m) => m.record_id).join(" ")}`
          .toLowerCase()
          .includes(search.toLowerCase()),
    );
    if (sort === "oldest") filtered.reverse();
    if (sort === "title")
      filtered.sort((a, b) => a.title.localeCompare(b.title));
    return filtered;
  }, [server, results.value, library.items, generatedOnly, kind, search, sort]);
  const total = server ? (results.value?.total_count ?? 0) : rows.length;
  const pages = Math.max(1, Math.ceil(total / 8));
  const current = Math.min(page, pages - 1);
  useEffect(() => {
    setPage(0);
  }, [search, kind, sort]);
  useEffect(() => {
    if (server && results.value && page >= pages) setPage(pages - 1);
  }, [server, results.value, page, pages]);
  useModalDialog(dialog, !!inspect);
  useEffect(() => {
    if (!selectedSound || detail.error) setInspectKey(null);
  }, [selectedSound, detail.error]);
  const byId = useMemo(() => {
    const index = new Map(library.items.map((s) => [s.sound_id, s]));
    return (id: string) => index.get(id);
  }, [library.items]);
  const seeds = useMemo(
    () =>
      library.items.map((s) => ({ id: "library:" + s.key, title: s.title })),
    [library.items],
  );
  return (
    <div className={`audio-jukebox ${compact ? "compact" : ""}`}>
      {!generatedOnly && (
        <Suspense fallback={<p role="status">Opening acoustic search…</p>}>
          <AcousticSearch
            scope="library"
            seeds={seeds}
            onSound={(key) => {
              setSearch("");
              setKind("");
              setSort("recent");
              setPage(
                Math.max(
                  0,
                  Math.floor(library.items.findIndex((s) => s.key === key) / 8),
                ),
              );
              onSelect(
                single ? [key] : [...new Set([key, ...selected])].slice(0, 4),
              );
            }}
          />
        </Suspense>
      )}
      <div className="jukebox-toolbar">
        <label>
          Search sounds
          <input
            type="search"
            maxLength={256}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Title, model or sound ID"
          />
        </label>
        {!compact && !generatedOnly && (
          <label>
            Sound type
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">All sounds</option>
              {[
                ...new Set(
                  library.items.flatMap((row) =>
                    row.retained ? [row.kind, row.retained.kind] : [row.kind],
                  ),
                ),
              ].map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
        )}
        {!compact && (
          <label>
            Order
            <select value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="recent">Newest first</option>
              <option value="oldest">Oldest first</option>
              <option value="title">Title</option>
            </select>
          </label>
        )}
        <button
          type="button"
          onClick={() => {
            library.refresh();
            if (server) void results.refresh().catch(() => {});
          }}
          disabled={library.loading}
        >
          Refresh sounds
        </button>
      </div>
      {library.error && <p role="alert">{library.error}</p>}
      {server && results.error && <p role="alert">{results.error.message}</p>}
      {detail.error && <p role="alert">{detail.error.message}</p>}
      {playError && <p role="alert">{playError}</p>}
      <div className="jukebox-scroll">
        <table aria-busy={library.loading || (server && results.loading)}>
          <caption>
            {library.error || (server && results.error)
              ? "Sound library unavailable"
              : library.loading || (server && results.loading)
                ? "Refreshing sound library…"
                : `${total} sounds · ${selected.length} selected${generatedOnly ? " · parents, memories and descendants come from explicit lineage" : ""}`}
          </caption>
          <thead>
            <tr>
              <th scope="col">Use</th>
              <th scope="col">Sound</th>
              {!compact && !generatedOnly && <th scope="col">Origin</th>}
              <th scope="col">Listen</th>
              {!compact && (
                <th scope="col">
                  {generatedOnly
                    ? "Parents · memories · descendants"
                    : "Lineage"}
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {(server ? rows : rows.slice(current * 8, current * 8 + 8)).map(
              (row) => (
                <tr key={row.key} data-selected={selected.includes(row.key)}>
                  <td>
                    <input
                      type={single ? "radio" : "checkbox"}
                      name={single ? radioGroup : undefined}
                      aria-label={`Use ${row.title}`}
                      checked={selected.includes(row.key)}
                      disabled={
                        !single &&
                        selected.length >= 4 &&
                        !selected.includes(row.key)
                      }
                      onChange={(e) =>
                        onSelect(
                          single
                            ? [row.key]
                            : e.target.checked
                              ? [...selected, row.key]
                              : selected.filter((k) => k !== row.key),
                        )
                      }
                    />
                  </td>
                  <td>
                    <span className="sound-title" title={row.title}>
                      {row.title}
                    </span>
                    {row.retained && (
                      <small>
                        {[
                          row.retained.kind,
                          row.retained.operation,
                          row.retained.role,
                          row.retained.partial ? "partial" : "",
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </small>
                    )}
                    <button
                      type="button"
                      onClick={() =>
                        openStackSection(
                          "analysis",
                          "?asset=library:" + row.key,
                        )
                      }
                    >
                      Analyze
                    </button>
                    <small>
                      {row.duration ? `${row.duration.toFixed(1)} s · ` : ""}
                      {row.created_at
                        ? new Date(row.created_at).toLocaleString()
                        : ""}
                    </small>
                  </td>
                  {!compact && !generatedOnly && (
                    <td>
                      {row.kind}
                      <small>{row.model ?? row.provider}</small>
                    </td>
                  )}
                  <td className="sound-preview">
                    <audio
                      controls
                      preload="none"
                      data-sound={row.key}
                      onSeeked={(e) =>
                        onPosition?.(row.key, e.currentTarget.currentTime)
                      }
                      aria-label={`Play ${row.title}`}
                      src={`/api/owner/generation/audio/${row.key}`}
                      onPlay={() => setPlayError("")}
                      onError={() =>
                        setPlayError(
                          "This sound could not be played. Refresh the library, or try a browser that supports its audio format.",
                        )
                      }
                    />
                  </td>
                  {!compact && (
                    <td>
                      {generatedOnly && (
                        <small>
                          {row.parents.length
                            ? row.parents
                                .map((id) => byId(id)?.title ?? id)
                                .join(" · ")
                            : row.memory_influences.length
                              ? "From listening memories"
                              : "No parent audio retained"}
                        </small>
                      )}
                      <button
                        type="button"
                        onClick={() => setInspectKey(row.key)}
                        aria-label={`Inspect lineage for ${row.title}`}
                      >
                        {row.parents.length} parents ·{" "}
                        {
                          new Set([
                            ...row.memory_ids,
                            ...row.memory_influences.map((m) => m.record_id),
                          ]).size
                        }{" "}
                        memories
                        {generatedOnly
                          ? ` · ${row.children.length} descendants`
                          : ""}
                      </button>
                    </td>
                  )}
                </tr>
              ),
            )}
          </tbody>
        </table>
      </div>
      {!library.loading &&
        !library.error &&
        (!server || !!results.value) &&
        !rows.length && (
          <p className="source-detail">
            {generatedOnly
              ? "No matching generated sounds. Generate a sound above to begin its lineage."
              : "No matching sounds. Upload audio in Signals or generate a sound in Generation."}
          </p>
        )}
      <div className="jukebox-pagination">
        <button
          type="button"
          disabled={current === 0}
          onClick={() => setPage(current - 1)}
        >
          Previous sounds
        </button>
        <span>
          <span aria-live="polite">
            Page {current + 1} of {pages}
          </span>
        </span>
        <button
          type="button"
          disabled={current + 1 >= pages}
          onClick={() => setPage(current + 1)}
        >
          Next sounds
        </button>
        {selected.length > 0 && (
          <button type="button" onClick={() => onSelect([])}>
            Clear selection
          </button>
        )}
      </div>
      <dialog
        ref={dialog}
        className="sound-dialog"
        aria-label="Sound origin and lineage"
        onCancel={(event) => {
          event.preventDefault();
          event.stopPropagation();
          setInspectKey(null);
        }}
        onClose={(event) => {
          event.stopPropagation();
          setInspectKey(null);
        }}
        onClick={(e) => {
          if (e.target !== e.currentTarget) return;
          const box = e.currentTarget.getBoundingClientRect();
          if (
            e.clientX < box.left ||
            e.clientX > box.right ||
            e.clientY < box.top ||
            e.clientY > box.bottom
          )
            dialog.current?.close();
        }}
      >
        {inspect && (
          <>
            <button type="button" onClick={() => dialog.current?.close()}>
              Close lineage
            </button>
            <h3>{inspect.title}</h3>
            <p>
              Sound ID: <code>{inspect.sound_id}</code>
            </p>
            <p>
              {inspect.model ?? inspect.provider} · seed{" "}
              {inspect.seed ?? "unknown"} · steps {inspect.steps ?? "unknown"} ·
              guidance {inspect.cfg_scale ?? "unknown"}
            </p>
            <h4>Origin</h4>
            <p>
              {inspect.kind} · {inspect.provider}
            </p>
            {inspect.source != null && (
              <details>
                <summary>Source provenance</summary>
                <pre>{JSON.stringify(inspect.source, null, 2)}</pre>
              </details>
            )}
            {inspect.operation && <p>Operation: {inspect.operation}</p>}
            {!!inspect.inpaint_ranges?.length && (
              <p>
                Edited intervals:{" "}
                {inspect.inpaint_ranges
                  .map(([a, b]) => `${a}–${b}s`)
                  .join(", ")}
              </p>
            )}
            {Boolean(inspect.action_authority) && (
              <p>
                Authority:{" "}
                <code>
                  {String(
                    (inspect.action_authority as Record<string, unknown>)
                      .initiator_class || "operator_manual",
                  )}
                </code>{" "}
                (
                {String(
                  (inspect.action_authority as Record<string, unknown>)
                    .execution_state || "rendered",
                )}
                )
              </p>
            )}
            {inspect.reasoning_decision_id && (
              <p>
                Reasoning context reference:{" "}
                <code>{inspect.reasoning_decision_id}</code>
              </p>
            )}
            {!!Object.keys(inspect.generation_receipt ?? {}).length && (
              <details>
                <summary>Generation deployment and execution</summary>
                <pre>{JSON.stringify(inspect.generation_receipt, null, 2)}</pre>
              </details>
            )}
            {(["parents", "children"] as const).map((relation) => (
              <div key={relation}>
                <h4>
                  {relation === "parents" ? "Audio parents" : "Derived sounds"}
                </h4>
                {inspect[relation].length ? (
                  <ul>
                    {inspect[relation].map((id) => (
                      <li key={id}>
                        {byId(id) ? (
                          <button
                            type="button"
                            onClick={() => setInspectKey(byId(id)!.key)}
                          >
                            {byId(id)!.title}
                          </button>
                        ) : (
                          <span>{id} · unavailable in library</span>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>
                    {relation === "parents"
                      ? "No parent audio."
                      : "No derived sounds yet."}
                  </p>
                )}
              </div>
            ))}
            <audio
              controls
              preload="none"
              src={`/api/owner/generation/audio/${inspect.key}`}
              aria-label={`Preview lineage sound ${inspect.title}`}
            />
            <h4>Listening memories</h4>
            {inspect.memory_influences.map((m) => (
              <details key={m.record_id}>
                <summary>{m.record_id}</summary>
                <p>{m.excerpt}</p>
                <small>Source SHA-256: {m.sha256}</small>
              </details>
            ))}
            {inspect.memory_ids.map((id) => (
              <p key={id}>{id}</p>
            ))}
            {!inspect.memory_influences.length &&
              !inspect.memory_ids.length && <p>No linked memories.</p>}
          </>
        )}
      </dialog>
    </div>
  );
}
