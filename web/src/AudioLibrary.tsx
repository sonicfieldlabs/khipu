import { AcousticSearch } from "./AcousticSearch";
import { usePrivateRead } from "./usePrivateRead";
import { useEffect, useRef, useState } from "react";
import { useModalDialog } from "./dialog";
import { scoped } from "./api";

export type Sound = {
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
export function useAudioLibrary(version: number) {
  const retained = usePrivateRead<{ items: Sound[] }>({
    key: `library:${version}`,
    interval: 15000,
    load: (signal) => generationApi("/library", { signal }),
  });
  return {
    items: retained.value?.items ?? [],
    error: retained.error?.message ?? "",
    loading: retained.loading,
    refresh: () => {
      void retained.refresh().catch(() => {});
    },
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
  const [search, setSearch] = useState("");
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(0);
  const [inspectKey, setInspectKey] = useState<string | null>(null);
  const inspect = library.items.find((sound) => sound.key === inspectKey);
  const [playError, setPlayError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const rows = library.items.filter(
    (row) =>
      (!generatedOnly || row.kind === "generated") &&
      (!kind || row.kind === kind) &&
      `${row.title} ${row.model ?? ""} ${row.sound_id} ${row.parents.join(" ")} ${row.memory_ids.join(" ")} ${row.memory_influences.map((m) => m.record_id).join(" ")}`
        .toLowerCase()
        .includes(search.toLowerCase()),
  );
  const pages = Math.max(1, Math.ceil(rows.length / 8));
  const current = Math.min(page, pages - 1);
  useEffect(() => {
    setPage(0);
  }, [search, kind]);
  useModalDialog(dialog, !!inspect);
  useEffect(() => {
    if (!inspect) setInspectKey(null);
  }, [inspect]);
  const byId = (id: string) => library.items.find((s) => s.sound_id === id);
  return (
    <div className={`audio-jukebox ${compact ? "compact" : ""}`}>
      {!generatedOnly && (
        <AcousticSearch
          scope="library"
          seeds={library.items.map((s) => ({
            id: "library:" + s.key,
            title: s.title,
          }))}
          onSound={(key) => {
            setSearch("");
            setKind("");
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
      )}
      <div className="jukebox-toolbar">
        <label>
          Search sounds
          <input
            type="search"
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
              {[...new Set(library.items.map((row) => row.kind))].map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
        )}
        <button
          type="button"
          onClick={library.refresh}
          disabled={library.loading}
        >
          Refresh sounds
        </button>
      </div>
      {library.error && <p role="alert">{library.error}</p>}
      {playError && <p role="alert">{playError}</p>}
      <div className="jukebox-scroll">
        <table>
          <caption>
            {library.loading
              ? "Refreshing sound library…"
              : `${rows.length} sounds · ${selected.length} selected${generatedOnly ? " · parents, memories and descendants come from explicit lineage" : ""}`}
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
            {rows.slice(current * 8, current * 8 + 8).map((row) => (
              <tr key={row.key} data-selected={selected.includes(row.key)}>
                <td>
                  <input
                    type={single ? "radio" : "checkbox"}
                    name={single ? "library-source" : undefined}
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
                <td>
                  <audio
                    controls
                    preload="none"
                    data-sound={row.key}
                    onSeeked={(e) =>
                      onPosition?.(row.key, e.currentTarget.currentTime)
                    }
                    aria-label={`Play ${row.title}`}
                    src={`/api/owner/generation/audio/${row.key}`}
                    onPlay={(e) => {
                      document
                        .querySelectorAll<HTMLAudioElement>(
                          ".audio-jukebox audio",
                        )
                        .forEach((player) => {
                          if (player !== e.currentTarget) player.pause();
                        });
                      setPlayError("");
                    }}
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
            ))}
          </tbody>
        </table>
      </div>
      {!library.loading && !library.error && !rows.length && (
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
          {current + 1} / {pages}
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
