import type { Aperture } from "./aperture";
import { WindowModeControl, type WindowMode } from "./WindowModeControl";
import { AcousticSearch } from "./AcousticSearch";
import { useStackVisible } from "./useKhipuFeed";
import { useKhipu } from "./KhipuContext";
import { BudgetSummary, defaultBoundaries } from "./AttentionControls";
import { reasoningApi } from "./ReasoningPanel";
import { useCallback, useEffect, useRef, useState } from "react";
import { scoped } from "./api";
import type { AudioLibraryState } from "./AudioLibrary";
import type { ListeningControls } from "./listeningSource";
import { Help, StatusChip } from "./ui";

export type DiscoveryOptions = {
  aperture?: Aperture;
  window?: WindowMode;
  seconds?: number;
  count: number;
  direction: string;
  context: string;
  memory: boolean;
  sound: boolean;
  acoustic?: boolean;
  /** Deprecated; accepted by stored plans, never read. */
  wiki: boolean;
  web: boolean;
  auto_listen: boolean;
  catalogs: string[];
  links: string[];
  streams: string[];
  seed_id: string | null;
  provider_id: string;
  model_id: string | null;
  listening_model?: string | null;
  route_preset?: string;
  listening_mode?: string | null;
};
type Candidate = {
  id: string;
  title: string;
  provider: string;
  page_url: string | null;
  audio_url?: string;
  library_key?: string;
  state: string;
  tags?: string[];
  description?: string;
  query: string;
  parent_id?: string;
  depth: number;
  license: string;
  creator?: string;
  year?: string;
  error?: string;
  stream?: boolean;
  listening?: { record_id: string | null; summary: string; at: string };
};
type Run = {
  id: string;
  status: string;
  stage: string;
  options: DiscoveryOptions;
  completed: number;
  current_id: string | null;
  created_at: string;
  updated_at: string;
  candidates: Candidate[];
  seeds: { record_id: string; summary: string }[];
  history: {
    at: string;
    message: string;
    query?: string;
    detail?: string;
    provider_id?: string;
    model_id?: string;
  }[];
};
const defaults: DiscoveryOptions = {
  count: 5,
  direction: "",
  context: "",
  memory: true,
  sound: true,
  acoustic: false,
  wiki: false,
  web: true,
  auto_listen: false,
  catalogs: ["archive", "commons"],
  links: [],
  streams: [],
  seed_id: null,
  provider_id: "local_structured",
  model_id: null,
};
const catalogs = [
  { id: "archive", name: "Internet Archive" },
  { id: "commons", name: "Wikimedia Commons" },
  { id: "radio", name: "World radios" },
  { id: "open_mics", name: "Locus Sonus open mics" },
  { id: "web", name: "Wider web" },
];
const running = (run: Run | null) =>
  !!run && ["running", "pausing", "paused", "stopping"].includes(run.status);
const api = scoped("/api/owner/discovery/", "Discovery is unavailable");
export function DiscoveryPanel({
  library,
  listening,
  onMemoryChange,
  onLibrarySelect,
  registerRun,
  registerDraft,
  onSendToSwarm,
}: {
  registerRun?: (run: () => Promise<void>) => void;
  registerDraft?: (
    value: DiscoveryOptions,
    apply: (value: DiscoveryOptions) => void,
  ) => void;
  onSendToSwarm?: (options: DiscoveryOptions) => void;
  library: AudioLibraryState;
  listening: ListeningControls;
  onMemoryChange: (id: string | null) => void;
  onLibrarySelect: (key: string) => void;
}) {
  const visible = useStackVisible();
  const { flushReasoning, options: sharedOptions } = useKhipu();
  const [options, setOptions] = useState<DiscoveryOptions>(defaults);
  useEffect(() => {
    registerDraft?.(options, setOptions);
  }, [options, registerDraft]);
  const [state, setState] = useState<{
    runs: (Run & { found: number })[];
    current: Run | null;
  }>({
    runs: [],
    current: null,
  });
  const [selectedRun, setSelectedRun] = useState<Run | null>(null);
  const [seeds, setSeeds] = useState<{ akousma_id: string; summary: string }[]>(
    [],
  );
  const [policy, setPolicy] = useState<any>(null);
  useEffect(() => {
    const c = new AbortController();
    const read = () =>
      reasoningApi("config", { signal: c.signal, limit: 131072 })
        .then((v) => {
          if (!c.signal.aborted) setPolicy(v);
        })
        .catch(() => {});
    void read();
    window.addEventListener("situated-settings-changed", read);
    return () => {
      c.abort();
      window.removeEventListener("situated-settings-changed", read);
    };
  }, []);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [playerKey, setPlayerKey] = useState<string | null>(null);
  const [blocked, setBlocked] = useState(false);
  const [filter, setFilter] = useState("");
  const player = useRef<HTMLAudioElement>(null);
  const live = useRef<Run | null>(state.current);
  const hydrated = useRef(false);
  const seenRecords = useRef(new Set<string>()),
    seenSounds = useRef(new Set<string>());
  live.current = state.current;
  const run = selectedRun ?? state.current;
  const current =
    run?.candidates.find((c) => c.library_key === playerKey) ??
    run?.candidates.find((c) => c.id === run.current_id);
  useEffect(() => {
    if (!visible) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const value = await api("state", { limit: 4 * 1024 * 1024 });
        if (!stopped) {
          setState(value);
          if (!hydrated.current) {
            hydrated.current = true;
            if (running(value.current)) setOptions(value.current.options);
          }
        }
      } catch (e) {
        if (!stopped) setError((e as Error).message);
      }
      if (!stopped)
        timer = setTimeout(read, running(live.current) ? 1800 : 15000);
    }
    void read();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [visible]);
  useEffect(() => {
    const c = new AbortController();
    scoped("/api/owner/memory", "Memory references unavailable")("?limit=60", {
      signal: c.signal,
      limit: 2 * 1024 * 1024,
    })
      .then((v) => !c.signal.aborted && setSeeds(v.records))
      .catch((e) => !c.signal.aborted && setError(e.message));
    return () => c.abort();
  }, []);
  const start = useCallback(
    async (overrides: Partial<DiscoveryOptions> = {}) => {
      setBusy(true);
      setError("");
      setSelectedRun(null);
      setPlayerKey(null);
      try {
        await flushReasoning();
        const next = await api("start", {
          body: {
            ...options,
            links: options.links.map((s) => s.trim()).filter(Boolean),
            streams: options.streams.map((s) => s.trim()).filter(Boolean),
            listening_model: listening.model_id,
            route_preset: listening.route_preset,
            listening_mode: listening.listening_mode,
            ...overrides,
            ...(sharedOptions.aperture
              ? { aperture: sharedOptions.aperture }
              : {}),
          },
        });
        setState((s) => ({ ...s, current: next }));
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setBusy(false);
      }
    },
    [options, listening, flushReasoning, sharedOptions.aperture],
  );
  useEffect(() => {
    registerRun?.(() => start());
  }, [registerRun, start]);
  async function control(action: string) {
    const id = live.current?.id;
    if (!id) return;
    setBusy(true);
    setError("");
    try {
      const next = await api(action, { body: { run_id: id } });
      setState((s) => ({ ...s, current: next }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    const next = state.current?.candidates.find(
      (c) => c.id === state.current?.current_id,
    );
    if (next?.library_key) setPlayerKey(next.library_key);
    for (const row of state.current?.candidates ?? []) {
      if (row.library_key && !seenSounds.current.has(row.library_key)) {
        seenSounds.current.add(row.library_key);
        library.refresh();
      }
      if (
        row.listening?.record_id &&
        !seenRecords.current.has(row.listening.record_id)
      ) {
        seenRecords.current.add(row.listening.record_id);
        onMemoryChange(row.listening.record_id);
      }
    }
  }, [state.current?.updated_at, state.current?.id]);
  useEffect(() => {
    if (!playerKey) {
      player.current?.pause();
      return;
    }
    setBlocked(false);
    if (state.current?.options.auto_listen)
      void player.current?.play().catch(() => setBlocked(true));
  }, [playerKey]);
  async function candidateAction(
    row: Candidate,
    action: "import" | "listen" | "discard" | "restore",
    send = false,
  ) {
    if (!run) return;
    setBusy(true);
    setError("");
    try {
      const next: Run = await api(action, {
        body: { run_id: run.id, candidate_id: row.id },
      });
      if (selectedRun) setSelectedRun(next);
      setState((s) =>
        s.current?.id === next.id ? { ...s, current: next } : s,
      );
      library.refresh();
      const sound = next.candidates.find((c) => c.id === row.id);
      if (sound?.library_key && action !== "discard") {
        setPlayerKey(sound.library_key);
        if (send) onLibrarySelect(sound.library_key);
      }
      if (sound?.listening?.record_id)
        onMemoryChange(sound.listening.record_id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const locked = busy || running(state.current);
  const patch = (key: keyof DiscoveryOptions, value: unknown) =>
    setOptions((o) => ({ ...o, [key]: value }));
  const rows = (run?.candidates ?? []).filter(
    (c) =>
      !filter ||
      [c.title, c.provider, ...(c.tags ?? [])]
        .join(" ")
        .toLowerCase()
        .includes(filter.toLowerCase()),
  );
  const territory = policy?.boundaries?.scope || "library";
  const sendToSwarm = () =>
    onSendToSwarm?.({
      ...options,
      ...(sharedOptions.aperture ? { aperture: sharedOptions.aperture } : {}),
      listening_model: listening.model_id,
      route_preset: listening.route_preset,
      listening_mode: listening.listening_mode,
    });
  return (
    <article className="source-card discovery-console">
      {error && (
        <p role="alert" className="source-error">
          {error}
        </p>
      )}
      <fieldset disabled={locked} className="discovery-settings">
        <legend>Next exploration</legend>
        <WindowModeControl
          destination="discovery.seconds"
          value={options.window}
          onChange={(window) => setOptions((o) => ({ ...o, window }))}
        />
        <label>
          Fixed listening window (seconds)
          <input
            type="number"
            min="1"
            max="60"
            value={options.seconds ?? 10}
            onChange={(e) =>
              setOptions((o) => ({ ...o, seconds: Number(e.target.value) }))
            }
          />
        </label>
        <div className="discovery-grid">
          <label>
            Sounds to {options.auto_listen ? "listen to" : "find"}
            <input
              type="number"
              min={1}
              max={20}
              value={options.count}
              onChange={(e) =>
                patch(
                  "count",
                  Math.max(1, Math.min(20, Number(e.target.value) || 1)),
                )
              }
            />
          </label>
          <label>
            Starting point
            <select
              value={!options.memory ? "random" : (options.seed_id ?? "")}
              onChange={(e) =>
                setOptions((o) => ({
                  ...o,
                  memory: e.target.value !== "random",
                  seed_id:
                    e.target.value === "random" ? null : e.target.value || null,
                }))
              }
            >
              <option value="random">Random source · no memory</option>
              <option value="">Any previous listening</option>
              {seeds.map((s) => (
                <option key={s.akousma_id} value={s.akousma_id}>
                  {s.summary.slice(0, 100) || s.akousma_id}
                </option>
              ))}
            </select>
          </label>
        </div>
        <label>
          Direction
          <input
            placeholder="Field recordings, Egyptian percussion, underwater sound…"
            value={options.direction}
            maxLength={1000}
            onChange={(e) => patch("direction", e.target.value)}
          />
        </label>
        <label>
          Context to keep in mind
          <textarea
            rows={2}
            maxLength={2000}
            value={options.context}
            onChange={(e) => patch("context", e.target.value)}
            placeholder="Places, periods, textures, questions or connections to explore"
          />
        </label>
        <div className="discovery-switches" aria-label="Discovery context">
          {(
            [
              ["memory", "Memory", "Start from a retained listening reference"],
              [
                "sound",
                "Heard sound",
                "Feed new listening descriptions into the next search",
              ],
              [
                "web",
                "Web",
                "Off keeps exploration inside the shared sound library",
              ],
              [
                "acoustic",
                "Acoustic retrieval",
                "Indexed local sounds by resemblance",
              ],
            ] as const
          ).map(([key, label, hint]) => (
            <label key={key} className="source-check" title={hint}>
              <input
                type="checkbox"
                checked={!!options[key]}
                onChange={(e) => patch(key, e.target.checked)}
              />
              {label}
            </label>
          ))}
        </div>
        <label
          className="source-check discovery-auto"
          title="Off by default. Uses the listening model and modality selected in Listening; existing Auditum records stay unchanged."
        >
          <input
            type="checkbox"
            checked={options.auto_listen}
            onChange={(e) => patch("auto_listen", e.target.checked)}
          />
          Automatically play, listen and store
        </label>
        <details>
          <summary>Search locations and links</summary>
          <div className="discovery-switches">
            {catalogs.map((c) => (
              <label key={c.id} className="source-check">
                <input
                  type="checkbox"
                  disabled={!options.web}
                  checked={options.catalogs.includes(c.id)}
                  onChange={(e) =>
                    patch(
                      "catalogs",
                      e.target.checked
                        ? [...options.catalogs, c.id]
                        : options.catalogs.filter((v) => v !== c.id),
                    )
                  }
                />
                {c.name}
              </label>
            ))}
          </div>
          <label>
            Specific pages or audio links
            <textarea
              rows={2}
              disabled={!options.web}
              placeholder="One public HTTP(S) link per line"
              value={options.links.join("\n")}
              onChange={(e) => patch("links", e.target.value.split("\n"))}
            />
          </label>
          <label>
            Open stream links
            <textarea
              rows={2}
              disabled={!options.web}
              placeholder="Direct radio or open microphone URLs, one per line"
              value={options.streams.join("\n")}
              onChange={(e) => patch("streams", e.target.value.split("\n"))}
            />
          </label>
        </details>
      </fieldset>
      {policy && (
        <>
          <BudgetSummary
            limits={policy.boundaries || defaultBoundaries}
            cycles={policy.rules.max_steps}
            generate={policy.rules.generate}
          />
          {territory !== "discovery" && (
            <small className="source-detail">
              Saved territory limits Discovery to the Library
              {territory === "source" ? " and one starting source" : ""}. Select
              Discovery territory in <a href="#reasoning">Reasoning</a> for
              public search locations.
            </small>
          )}
        </>
      )}
      <div className="discovery-actions">
        <button
          disabled={locked}
          onClick={() =>
            void start({
              links: options.links.map((s) => s.trim()).filter(Boolean),
              streams: options.streams.map((s) => s.trim()).filter(Boolean),
            })
          }
        >
          Start exploration
        </button>
        {state.current?.status === "running" && (
          <button disabled={busy} onClick={() => void control("pause")}>
            Pause
          </button>
        )}
        {["paused", "pausing"].includes(state.current?.status ?? "") && (
          <button disabled={busy} onClick={() => void control("resume")}>
            Resume
          </button>
        )}
        {running(state.current) && (
          <button
            disabled={busy || state.current?.status === "stopping"}
            onClick={() => void control("stop")}
          >
            Stop exploration
          </button>
        )}
        {onSendToSwarm && (
          <button className="secondary" onClick={sendToSwarm}>
            Send to Swarm
          </button>
        )}
      </div>
      {state.current && (
        <div className="discovery-status" role="status">
          <StatusChip active={running(state.current)}>
            {state.current.status}
          </StatusChip>
          <strong>
            {state.current.options.auto_listen
              ? `${state.current.completed}/${state.current.options.count} listened`
              : `${state.current.candidates.filter((c) => c.audio_url || c.library_key).length}/${state.current.options.count} sounds`}{" "}
            · {state.current.candidates.length} source leads
          </strong>
          <span>{state.current.stage}</span>
        </div>
      )}
      {playerKey && (
        <div className="discovery-player">
          <strong>{current?.title ?? "Discovered sound"}</strong>
          <audio
            ref={player}
            controls
            preload="metadata"
            src={`/api/owner/generation/audio/${playerKey}`}
            aria-label="Discovery sound player"
            onPlay={(e) => {
              setBlocked(false);
              document.querySelectorAll("audio").forEach((a) => {
                if (a !== e.currentTarget) a.pause();
              });
            }}
            onError={() =>
              setError(
                "The saved sound could not be played. Try reloading the library.",
              )
            }
          />
          {blocked && (
            <small>
              Your browser paused automatic playback. Press play to hear this
              excerpt.
            </small>
          )}
        </div>
      )}
      <div className="discovery-grid discovery-results-heading">
        <label>
          Saved explorations
          <select
            value={selectedRun?.id ?? ""}
            onChange={async (e) => {
              setPlayerKey(null);
              if (!e.target.value) {
                setSelectedRun(null);
                return;
              }
              try {
                setSelectedRun(
                  await api("runs/" + e.target.value, {
                    limit: 4 * 1024 * 1024,
                  }),
                );
              } catch (e) {
                setError((e as Error).message);
              }
            }}
          >
            <option value="">Current exploration</option>
            {state.runs.map((r) => (
              <option key={r.id} value={r.id}>
                {new Date(r.created_at).toLocaleString()} ·{" "}
                {r.options.direction ||
                  (r.options.memory ? "From memory" : "Random source")}{" "}
                · {r.status}
              </option>
            ))}
          </select>
        </label>
        <label>
          Filter discoveries
          <input
            type="search"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Title, place, tag…"
          />
        </label>
      </div>
      {!!run?.seeds.length && (
        <small className="source-detail">
          Starting reference: {run.seeds[0].summary.slice(0, 180)}{" "}
          <a href="#memory">View Memory</a>
        </small>
      )}
      <div className="discovery-results">
        {rows.map((row) => (
          <details className="discovery-result" key={row.id}>
            <summary>
              <span>
                <strong>{row.title}</strong>
                <small>
                  {row.provider} {row.year ? `· ${row.year}` : ""} ·{" "}
                  {row.stream ? "live stream" : "recording"}
                  {row.listening ? " · listened" : ""}
                </small>
              </span>
              <span className="discovery-badge">
                {row.state.replaceAll("_", " ")}
              </span>
            </summary>
            {row.description && <p>{row.description}</p>}
            <small className="source-detail">
              Found through “{row.query}”
              {row.parent_id ? " · followed from another discovery" : ""}.{" "}
              {row.listening
                ? "Listened through Oída."
                : "Source metadata; audio not yet listened to."}
              {!!row.tags?.length && <> · {row.tags.join(" · ")}</>}
              {row.creator && <> · {row.creator}</>} · {row.license}
            </small>
            {row.error && <p role="alert">{row.error}</p>}
            {row.listening && (
              <p>
                {row.listening.summary}{" "}
                {row.listening.record_id && <a href="#memory">Open Memory</a>}
              </p>
            )}
            <div className="discovery-actions">
              {row.page_url && (
                <a href={row.page_url} target="_blank" rel="noreferrer">
                  Source page ↗
                </a>
              )}
              {(row.audio_url || row.library_key) &&
                row.state !== "discarded" && (
                  <>
                    <button
                      disabled={locked}
                      onClick={() =>
                        row.library_key
                          ? setPlayerKey(row.library_key)
                          : void candidateAction(row, "import")
                      }
                    >
                      {row.library_key ? "Preview" : "Add excerpt to pool"}
                    </button>
                    <button
                      disabled={locked}
                      onClick={() =>
                        row.library_key
                          ? onLibrarySelect(row.library_key)
                          : void candidateAction(row, "import", true)
                      }
                    >
                      Use in Signals
                    </button>
                    <button
                      disabled={locked || !!row.listening?.record_id}
                      onClick={() => void candidateAction(row, "listen")}
                    >
                      Listen &amp; store
                    </button>
                  </>
                )}
              <button
                disabled={locked}
                onClick={() =>
                  void candidateAction(
                    row,
                    row.state === "discarded" ? "restore" : "discard",
                  )
                }
              >
                {row.state === "discarded" ? "Restore" : "Discard"}
              </button>
              <button
                disabled={locked}
                onClick={() => {
                  const next = {
                    direction: row.tags?.slice(0, 4).join(" ") || row.title,
                    seed_id: row.listening?.record_id || null,
                  };
                  setOptions((o) => ({ ...o, ...next }));
                  void start(next);
                }}
              >
                Explore from here
              </button>
            </div>
          </details>
        ))}
        {!rows.length && (
          <p className="source-detail">
            {running(state.current)
              ? "Looking for sound sources…"
              : "Discoveries appear here with their sources and listening history."}
          </p>
        )}
      </div>
      {!!run?.history.length && (
        <details>
          <summary>Exploration trail</summary>
          <ol className="discovery-history">
            {run.history.slice(-30).map((h, i) => (
              <li key={i}>
                <time>{new Date(h.at).toLocaleTimeString()}</time> {h.message}
                {h.query && <span> · {h.query}</span>}
                {h.detail && <p>{h.detail}</p>}
                {h.provider_id && (
                  <small>
                    {h.provider_id} · {h.model_id}
                  </small>
                )}
              </li>
            ))}
          </ol>
        </details>
      )}
      <AcousticSearch
        scope="library"
        seeds={library.items.map((s) => ({
          id: "library:" + s.key,
          title: s.title,
        }))}
        onSound={onLibrarySelect}
      />
      <Help summary="About Discovery">
        <p>
          Explore from a previous listening, a direction or a public source.
          Automatic listening captures the admitted window of each sound, hears
          it through Oída and adds new records to Memory; it is off by default.
          The situated listener, direction of attention and autonomous limits
          come from <a href="#reasoning">Reasoning</a>; the context switches
          above can narrow what Discovery uses. Send to Swarm captures these
          settings as an independent agent loop.
        </p>
      </Help>
    </article>
  );
}
