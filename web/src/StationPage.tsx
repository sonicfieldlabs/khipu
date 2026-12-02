/**
 * The Station page: Khipu's own Listening Station, moved from the Station's App.tsx
 * (web/src/station/ORIGIN.md). Three modes read what Khipu shares: Live follows the
 * journal, Replay reads a retained session, and Packages replays a package from this
 * workspace. The player is the portable core in ./station; this file and
 * ./stationRoutes.ts are what tie it to Khipu.
 */
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { InscriptionHistory } from "./InscriptionHistory";
import { request } from "./api";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";
import { bindStation } from "./stationRoutes";
import { AudioBackendContext } from "./station/audio/playback.ts";
import { player } from "./station/audio/player.ts";
import { ContentStore } from "./station/content/content.ts";
import type {
  Boundary,
  SessionRow,
  StationEvent,
  Timeline,
} from "./station/contracts/types.ts";
import { NO_FRAMING, type Framing } from "./station/framing.ts";
import { Footer } from "./station/panels/Footer.tsx";
import { Header, type StationStatus } from "./station/panels/Header.tsx";
import { ListeningLog } from "./station/panels/ListeningLog.tsx";
import { MemoryBrowser } from "./station/panels/MemoryBrowser.tsx";
import { MemoryMap } from "./station/panels/MemoryMap.tsx";
import {
  SoundPlayer,
  type AudioSharing,
} from "./station/panels/SoundPlayer.tsx";
import { CompositionPanel } from "./station/replay/Composition.tsx";
import { SPEEDS, TransportBar } from "./station/replay/TransportBar.tsx";
import { useDisclosure } from "./station/sources/disclosure.ts";
import {
  disclosureIdentity,
  HistoryTimeline,
} from "./station/sources/history.ts";
import { LiveFeed, type LiveState } from "./station/sources/live.ts";
import {
  listPackages,
  openPackage,
  packageInputs,
  packageProvenance,
  type OpenedPackage,
  type PackageRow,
} from "./station/sources/package.ts";
import {
  loadHello,
  loadSessions,
  loadTimeline,
  type Hello,
} from "./station/sources/khipu.ts";
import { ReplayReducer } from "./station/store/replay.ts";
import { activePrograms, type StationState } from "./station/store/reduce.ts";
import { logLines, type Line } from "./station/text/lines.ts";
import { clockText, dateText } from "./station/ui/format.ts";

const TITLE = "Station";

/** What the player shows, whichever source it came from. */
export interface View {
  events: StationEvent[];
  mode: "live" | "replay";
  provenance: string;
  synthetic: boolean;
  boundaries: Boundary[];
  problems: { locator: string; reason: string }[];
  limits: string[];
}

export const viewOfTimeline = (
  timeline: Timeline,
  mode: View["mode"],
  provenance: string,
  synthetic: boolean,
): View => ({
  events: timeline.events,
  mode,
  provenance,
  synthetic,
  boundaries: timeline.boundaries,
  problems: timeline.problems,
  limits: timeline.cannot_establish,
});

/** The status of a synthetic timeline shown for a check: a replay of nothing executed. */
export const syntheticStatus = (): StationStatus => ({
  mark: "REPLAY",
  detail: "Synthetic fixture · nothing here was executed",
  lit: false,
});

const LIVE_LIMITS = [
  "Events Khipu rebuilt from retained receipts are marked reconstructed; only changes it saw happen are live.",
  "Content is read from Khipu at the moment it is shown, under current visibility; a withheld record keeps its number.",
  "A shared or reused analysis is one analysis, not independent corroboration.",
  "The layout of the memory map is a drawing choice, not evidence.",
];

const ago = (iso: string | undefined, now: number) => {
  if (!iso) return "never";
  const seconds = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  return seconds < 90
    ? `${seconds} s ago`
    : `${Math.round(seconds / 60)} min ago`;
};

/** LIVE only when Khipu is reachable, sharing, and something is actually running now. */
export function liveStatus(
  live: LiveState,
  state: StationState,
  now = Date.now(),
): StationStatus {
  if (live.connection === "connecting")
    return {
      mark: "CONNECTING",
      detail: live.detail || "Reading Khipu's journal",
      lit: false,
    };
  if (live.connection === "refused")
    return { mark: "NOT SHARING", detail: live.detail, lit: false };
  if (live.connection === "offline")
    return {
      mark: "OFFLINE",
      detail: `${live.detail}${state.lastAt ? ` · last event ${clockText(state.lastAt)}` : ""}`,
      lit: false,
    };
  const projector = live.hello?.projector;
  const budget = (live.hello?.freshness_budget_seconds ?? 30) * 1000;
  const fresh = (stamp?: string | null) =>
    Boolean(stamp) &&
    Number.isFinite(Date.parse(stamp!)) &&
    now - Date.parse(stamp!) <= budget;
  if (!live.hello || !fresh(live.checkedAt))
    return {
      mark: "STALE",
      detail: "Waiting for a fresh connection check",
      lit: false,
    };
  if (projector?.state.startsWith("paused") || projector?.state === "stopped")
    return {
      mark: "PAUSED",
      detail: `Projector ${projector.state}`,
      lit: false,
    };
  if (
    projector?.state !== "running" ||
    projector.last_error ||
    projector.owner_reads !== "ok"
  )
    return {
      mark: "DEGRADED",
      detail:
        projector?.last_error ||
        `Projector ${projector?.state ?? "unknown"} · owner reads ${projector?.owner_reads ?? "unknown"}`,
      lit: false,
    };
  if (projector.last_owner_tick && !fresh(projector.last_owner_tick))
    return {
      mark: "DEGRADED",
      detail: "Owner metadata refresh is overdue",
      lit: false,
    };
  if (!fresh(projector.last_tick))
    return {
      mark: "STALE",
      detail: "Khipu is reachable; its projection is overdue",
      lit: false,
    };
  const recent = (at?: string) =>
    Boolean(at) && now - Date.parse(at!) < 10 * 60 * 1000;
  const lanes = [...state.lanes.values()].filter(
    (lane) => lane.run && lane.stageState !== "ended" && recent(lane.lastAt),
  );
  // A started, unfinished program is live work even before its first run is admitted; one
  // started more than six hours ago and never ended is treated as abandoned, not running.
  const programs = activePrograms(state).filter(
    (program) =>
      program.startedAt &&
      now - Date.parse(program.startedAt) < 6 * 60 * 60 * 1000,
  );
  const mode = state.transportMode;
  const checked = `checked ${ago(live.checkedAt, now)}`;
  if (
    (lanes.length || programs.length) &&
    mode !== "stopped" &&
    mode !== "paused"
  ) {
    const agents = programs.filter((program) => program.swarm).length;
    const what = agents
      ? `Swarm · ${agents} agent${agents === 1 ? "" : "s"}`
      : programs.length
        ? `${programs[0].kind === "chain" ? "Chain" : "Loop"} listening`
        : "Listening";
    return { mark: "LIVE", detail: `${what} · ${checked}`, lit: true };
  }
  return {
    mark: "CONNECTED",
    detail: `${mode ? `transport ${mode}` : "idle"} · nothing running · ${checked}`,
    lit: false,
  };
}

/** Which source a line belongs to, for the Signals view filters. */
function sourceKeyOf(line: Line, state: StationState): string | undefined {
  if (line.run) return state.runSource.get(line.run);
  const provider = line.event.facts?.provider;
  if (
    line.event.kind.startsWith("signal.candidate") &&
    typeof provider === "string"
  )
    return `provider:${provider}`;
  if (line.event.family === "modulation") return "control:modulation";
  const kind = line.event.facts?.source_kind;
  if (line.event.kind.startsWith("operation.") && typeof kind === "string")
    return `source:${kind}`;
  return undefined;
}

/**
 * The Signals panel's switches, in the Agent Listening header (after the reader's replay hero, 29
 * September 2026): each admitted source is a chip that shows or hides its lines in this view only.
 * What Khipu listens to is decided in Khipu, not here.
 */
function SignalSwitches({
  state,
  muted,
  onToggle,
}: {
  state: StationState;
  muted: Set<string>;
  onToggle: (key: string) => void;
}) {
  // The Signals panel's order: audio sources first, then by name.
  const sources = [...state.sources.values()].sort((a, b) =>
    a.traffic === b.traffic
      ? a.label.localeCompare(b.label)
      : a.traffic === "audio"
        ? -1
        : 1,
  );
  const kind = (origin: string) =>
    origin === "control"
      ? "control signal"
      : origin === "discovery"
        ? "discovery provider"
        : "source kind";
  return (
    <div
      className="log-signals"
      role="group"
      aria-label="Signals: the sources this session admitted"
    >
      <span className="log-signals-label">Signals</span>
      {sources.length === 0 ? (
        <span className="log-signals-empty">none yet</span>
      ) : (
        <ul>
          {sources.map((item) => (
            <li key={item.key}>
              <button
                type="button"
                role="switch"
                className="signal-chip"
                aria-checked={!muted.has(item.key)}
                aria-label={`Show events from ${item.label} in this view`}
                title={`${item.label}: ${kind(item.origin)}, ${item.uses}×. Shows or hides its lines in this view only.`}
                onClick={() => onToggle(item.key)}
              >
                {item.label}
                <small>{item.uses}×</small>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const noopSubscribe = () => () => {};

export function StationView({
  view,
  cursor,
  status,
  framing = NO_FRAMING,
  transport,
  extra,
  content = null,
  sharing = null,
  inputs,
  reducedState,
}: {
  view: View;
  cursor: number;
  status: StationStatus;
  framing?: Framing;
  transport?: ReactNode;
  extra?: ReactNode;
  content?: ContentStore | null;
  sharing?: AudioSharing | null;
  /** Record → input excerpt links a package recorded, for sessions whose timeline names none. */
  inputs?: Map<string, string>;
  reducedState?: StationState;
}) {
  const [muted, setMuted] = useState<Set<string>>(() => new Set());
  const contentVersion = useSyncExternalStore(
    content?.subscribe ?? noopSubscribe,
    () => content?.version ?? 0,
    () => 0,
  );
  const replayReducer = useMemo(() => new ReplayReducer(), []);
  const reduced = useMemo(
    () => reducedState ?? replayReducer.read(view.events, cursor),
    [view.events, cursor, reducedState, replayReducer],
  );
  const state = useMemo(() => {
    const withheld = [...reduced.records.values()].filter(
      (record) =>
        record.visibility !== "withheld" &&
        content?.get(record.summaryRef)?.state === "withheld",
    );
    if (!withheld.length) return reduced;
    const records = new Map(reduced.records);
    for (const record of withheld)
      records.set(record.id, { ...record, visibility: "withheld" });
    return { ...reduced, records };
  }, [reduced, content, contentVersion]);
  const withheld = [...state.records.values()]
    .filter((record) => record.visibility === "withheld")
    .map((record) => record.id)
    .sort()
    .join("|");
  useEffect(() => {
    if (withheld) player.invalidateLive();
  }, [withheld]);
  const lines = useMemo(
    () =>
      logLines(state).filter(
        (line) => !muted.has(sourceKeyOf(line, state) ?? ""),
      ),
    [state, muted],
  );
  const toggle = (key: string) =>
    setMuted((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  return (
    <div className="station">
      <Header title={TITLE} status={status} framing={framing} />
      {transport}
      <p className={view.synthetic ? "provenance synthetic" : "provenance"}>
        {view.provenance}
        {view.boundaries.length > 0 &&
          ` · ${view.boundaries.length} reference${view.boundaries.length === 1 ? "" : "s"} outside this view`}
        {view.problems.length > 0 &&
          ` · ${view.problems.length} unreadable receipt${view.problems.length === 1 ? "" : "s"}`}
      </p>
      {extra}
      {/* Two rows, as the reader's Station reads (U7): what the listeners did, with the sources as
          switches in its header, beside the memory map; then the memory browser and the sounds.
          Every panel is the core's own, in its compact mode. */}
      <main className="station-rows">
        <div className="station-row station-row-first">
          <ListeningLog
            lines={lines}
            live={view.mode === "live"}
            content={content}
            compact
            aside={
              <SignalSwitches state={state} muted={muted} onToggle={toggle} />
            }
            withheld={
              new Set(
                [...state.records.values()]
                  .filter((record) => record.visibility === "withheld")
                  .map((record) => record.id),
              )
            }
          />
          <MemoryMap
            state={state}
            modeLabel={view.mode === "live" ? "Live" : "Replay"}
            compact
          />
        </div>
        <div className="station-row station-row-second">
          <MemoryBrowser
            state={state}
            content={content}
            sharing={sharing}
            inputs={inputs}
            compact
          />
          <SoundPlayer
            state={state}
            sharing={sharing}
            content={content}
            compact
          />
        </div>
      </main>
      <details className="limits">
        <summary>What this view cannot establish</summary>
        <ul>
          {view.limits.map((item) => (
            <li key={item}>{item}</li>
          ))}
          {view.boundaries.map((item) => (
            <li key={`${item.kind}:${item.id}`}>
              A {item.kind} named by a receipt is outside this view:{" "}
              {item.reason}.
            </li>
          ))}
        </ul>
      </details>
      <Footer state={state} framing={framing} />
    </div>
  );
}

// ── the three modes ─────────────────────────────────────────────────────────

/**
 * The replay cursor. Given `ids` (a connected Replay timeline, which is replaced as disclosure is
 * re-read), the cursor stays on the event it was on when that event is still shown, clamps when it
 * is not, and starts at the end for a newly selected session (`scope`). Without `ids` it starts at
 * the end whenever the timeline changes, as a fixed package does.
 */
function useReplay(total: number, ids?: string[], scope?: string) {
  const [cursor, setCursor] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<number>(SPEEDS[0]);
  const anchor = useRef<string | undefined>(undefined);
  const idsKey = ids?.join("|");
  useEffect(() => {
    anchor.current = undefined;
  }, [scope]);
  useEffect(() => {
    if (!ids) {
      setCursor(Math.max(total - 1, 0));
      return;
    }
    if (!ids.length) return;
    // Decided now, not inside the updater: the anchor effect below runs before React applies it.
    const anchored = anchor.current;
    const at = anchored === undefined ? -1 : ids.indexOf(anchored);
    setCursor((current) =>
      at >= 0
        ? at
        : anchored === undefined
          ? ids.length - 1
          : Math.min(current, ids.length - 1),
    );
  }, [total, idsKey]);
  useEffect(() => {
    if (ids?.length && cursor < ids.length) anchor.current = ids[cursor];
  }, [cursor, idsKey]);
  useEffect(() => {
    if (!playing) return;
    if (cursor >= total - 1) {
      setPlaying(false);
      return;
    }
    const timer = setTimeout(
      () => setCursor((value) => Math.min(value + 1, total - 1)),
      600 / speed,
    );
    return () => clearTimeout(timer);
  }, [playing, cursor, total, speed]);
  return {
    cursor,
    bar: (picker: ReactNode, at?: string) => (
      <TransportBar
        picker={picker}
        cursor={cursor}
        total={total}
        at={at}
        onCursor={(value) => {
          setPlaying(false);
          setCursor(value);
        }}
        playing={playing}
        onPlaying={(value) => {
          if (value && cursor >= total - 1) setCursor(0);
          setPlaying(value);
        }}
        speed={speed}
        onSpeed={setSpeed}
      />
    ),
  };
}

const sessionLabel = (row: SessionRow) => {
  const members = Object.entries(row.members ?? {})
    .map(([name, count]) => `${count} ${name}`)
    .join(", ");
  return `${dateText(row.started_at)} ${clockText(row.started_at)} · ${row.kind} · ${row.status ?? "?"}${members ? ` · ${members}` : ""}`;
};

function ReplayMode({
  modes,
  content,
}: {
  modes: ReactNode;
  content: ContentStore;
}) {
  const disclosure = useDisclosure(content, true);
  const [rows, setRows] = useState<SessionRow[] | null>(null);
  const [hello, setHello] = useState<Hello | null>(null);
  const [key, setKeyState] = useState(() => linkParam("session") ?? "");
  const setKey = (value: string | ((current: string) => string)) =>
    setKeyState((current) => {
      const next = typeof value === "function" ? value(current) : value;
      setLinkParams({ session: next || null });
      return next;
    });
  const source = useMemo(
    () =>
      new HistoryTimeline({
        load: (sessionKey, signal) =>
          loadTimeline(sessionKey, undefined, signal),
      }),
    [],
  );
  useEffect(() => {
    source.start();
    return () => source.stop();
  }, [source]);
  const history = useSyncExternalStore(
    source.subscribe,
    () => source.state,
    () => source.state,
  );
  const identity = disclosureIdentity(disclosure);
  useEffect(() => source.setIdentity(identity), [source, identity]);
  useEffect(() => source.select(key), [source, key]);
  const timeline = history.timeline;
  const [error, setError] = useState("");
  const [pageCursor, setPageCursor] = useState<string | undefined>();
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [indexNote, setIndexNote] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    Promise.all([
      loadSessions(undefined, controller.signal, pageCursor),
      loadHello(undefined, controller.signal),
    ])
      .then(([sessions, value]) => {
        if (controller.signal.aborted) return;
        setRows((previous) =>
          pageCursor
            ? [
                ...new Map(
                  [...(previous ?? []), ...sessions.sessions].map((row) => [
                    row.key,
                    row,
                  ]),
                ).values(),
              ]
            : sessions.sessions,
        );
        setNextCursor(sessions.next_cursor ?? null);
        setIndexNote(
          (sessions.problems ?? []).map((problem) => problem.reason).join("; "),
        );
        setHello(value);
        setKey((current) => current || sessions.sessions[0]?.key || "");
      })
      .catch(
        (e: unknown) =>
          !controller.signal.aborted &&
          setError(e instanceof Error ? e.message : "Sessions unavailable"),
      );
    return () => controller.abort();
  }, [refresh, pageCursor, identity]);
  useEffect(() => {
    if (refresh) source.retry();
  }, [source, refresh]);
  const view = useMemo(
    () =>
      timeline &&
      viewOfTimeline(
        timeline,
        "replay",
        `Reconstructed from Khipu's retained receipts${hello?.workspace ? ` (${hello.workspace.name})` : ""} · ${timeline.session.key}`,
        false,
      ),
    [timeline, hello],
  );
  const ids = useMemo(
    () => view?.events.map((event) => event.id) ?? [],
    [view],
  );
  const replay = useReplay(view?.events.length ?? 0, ids, key);
  const kinds = [...new Set((rows ?? []).map((row) => row.kind))];
  const picker = (
    <div className="transport-lead">
      {modes}
      <button
        type="button"
        onClick={() => {
          setPageCursor(undefined);
          setRefresh((value) => value + 1);
        }}
      >
        Refresh / retry sessions
      </button>
      {nextCursor && (
        <button type="button" onClick={() => setPageCursor(nextCursor)}>
          Load more sessions
        </button>
      )}
      {indexNote && <span role="status">{indexNote}</span>}
      <select
        aria-label="Session"
        value={key}
        onChange={(event) => setKey(event.target.value)}
        className="session-picker"
      >
        {kinds.map((kind) => (
          <optgroup key={kind} label={kind}>
            {(rows ?? [])
              .filter((row) => row.kind === kind)
              .map((row) => (
                <option key={row.key} value={row.key}>
                  {sessionLabel(row)}
                </option>
              ))}
          </optgroup>
        ))}
      </select>
    </div>
  );
  if (error || !view) {
    const waiting =
      error ||
      history.error ||
      (rows?.length === 0
        ? "No retained sessions yet. Refresh after Khipu runs a session."
        : history.status === "paused"
          ? "Replay is paused: this page is hidden or Khipu's sharing could not be confirmed. It is read again when Khipu answers."
          : history.status === "rechecking"
            ? "Reading this session again under Khipu's current sharing and permissions…"
            : "Reading Khipu's sessions…");
    return <Waiting modes={picker} text={waiting} />;
  }
  return (
    <StationView
      view={view}
      cursor={replay.cursor}
      status={{
        mark: "REPLAY",
        detail: `${timeline!.session.kind} · ${dateText(timeline!.session.started_at)}`,
        lit: false,
      }}
      transport={replay.bar(picker, view.events[replay.cursor]?.order_at)}
      extra={<CompositionPanel timeline={timeline!} open={false} />}
      content={content}
      sharing={disclosure?.sharing.audio as AudioSharing | undefined}
    />
  );
}

const packageLabel = (row: PackageRow) =>
  `${row.session?.started_at ? `${dateText(row.session.started_at)} ${clockText(row.session.started_at)} · ` : ""}${row.session?.kind ?? "?"} · ${row.name}`;

/** Package indexes are verified before replay; each sound is verified when played. */
function PackageMode({ modes }: { modes: ReactNode }) {
  const [rows, setRows] = useState<PackageRow[] | null>(null);
  const [name, setNameState] = useState(() => linkParam("package") ?? "");
  const setName = (value: string) => {
    setLinkParams({ package: value || null });
    setNameState(value);
  };
  const [pkg, setPkg] = useState<OpenedPackage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    listPackages(undefined, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setRows(value);
        setNameState((current) => current || value[0]?.name || "");
        if (!value.length)
          setError(
            "No packages in this workspace yet. The Station section (Stack → Station) writes one from a session.",
          );
      })
      .catch(
        (e: unknown) =>
          !controller.signal.aborted &&
          setError(e instanceof Error ? e.message : "Packages unavailable"),
      );
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!name) return;
    const controller = new AbortController();
    setPkg(null);
    setError("");
    player.stop();
    openPackage(name, undefined, controller.signal)
      .then((value) => !controller.signal.aborted && setPkg(value))
      .catch(
        (e: unknown) =>
          !controller.signal.aborted &&
          setError(
            `Refused: ${e instanceof Error ? e.message : "unreadable package"}`,
          ),
      );
    return () => {
      controller.abort();
      player.stop();
    };
  }, [name]);
  const view = useMemo(
    () =>
      pkg && {
        ...viewOfTimeline(
          pkg.timeline,
          "replay",
          packageProvenance(pkg),
          false,
        ),
        limits: pkg.manifest.cannot_establish,
      },
    [pkg],
  );
  const inputs = useMemo(() => (pkg ? packageInputs(pkg) : undefined), [pkg]);
  const replay = useReplay(view?.events.length ?? 0);
  const picker = (
    <div className="transport-lead">
      {modes}
      {rows && rows.length > 0 && (
        <select
          aria-label="Package"
          value={name}
          onChange={(event) => setName(event.target.value)}
          className="session-picker"
        >
          {rows.map((row) => (
            <option key={row.name} value={row.name}>
              {packageLabel(row)} ·{" "}
              {pkg?.name === row.name
                ? "indexes verified"
                : row.state === "invalid"
                  ? `invalid: ${row.reason ?? "unreadable"}`
                  : "awaiting verification"}
            </option>
          ))}
        </select>
      )}
    </div>
  );
  if (error) return <Waiting modes={picker} text={error} />;
  if (!pkg || !view)
    return (
      <Waiting
        modes={picker}
        text={rows ? "Verifying the package…" : "Reading Khipu's packages…"}
      />
    );
  const session = pkg.manifest.session;
  return (
    <AudioBackendContext.Provider value={pkg.backend}>
      <StationView
        view={view}
        cursor={replay.cursor}
        status={{
          mark: "REPLAY",
          detail: `Package · ${session.kind} · ${dateText(session.started_at ?? pkg.manifest.created_at)}`,
          lit: false,
        }}
        transport={replay.bar(picker, view.events[replay.cursor]?.order_at)}
        extra={
          <>
            <CompositionPanel timeline={pkg.timeline} open={false} />
            {pkg.omitted.length > 0 && (
              <p className="provenance">
                {pkg.omitted.length} sound{pkg.omitted.length === 1 ? "" : "s"}{" "}
                named but not in this package:{" "}
                {[...new Set(pkg.omitted.map((row) => row.reason))].join("; ")}
              </p>
            )}
          </>
        }
        content={pkg.content}
        inputs={inputs}
        sharing={{
          generated: Boolean(pkg.manifest.sharing.audio?.generated),
          input_excerpts: Boolean(pkg.manifest.sharing.audio?.input_excerpts),
        }}
      />
    </AudioBackendContext.Provider>
  );
}

function LiveMode({
  modes,
  content,
}: {
  modes: ReactNode;
  content: ContentStore;
}) {
  const disclosure = useDisclosure(content, true);
  const feed = useMemo(() => new LiveFeed(), []);
  const [live, setLive] = useState<LiveState>(feed.state);
  const [follow, setFollow] = useState(true);
  const [cursor, setCursor] = useState(0);
  const [anchor, setAnchor] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const off = feed.subscribe(setLive);
    feed.start();
    const tick = () => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        setNow(Date.now());
    };
    const clock = setInterval(tick, 5000);
    const onVis = () => {
      if (document.visibilityState !== "hidden") setNow(Date.now());
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVis);
    return () => {
      off();
      feed.stop();
      clearInterval(clock);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVis);
    };
  }, [feed]);
  const total = live.events.length;
  const anchored = anchor
    ? live.events.findIndex((event) => event.id === anchor)
    : -1;
  const at = follow
    ? total - 1
    : anchored >= 0
      ? anchored
      : Math.min(cursor, total - 1);
  const reducer = useMemo(() => new ReplayReducer(), []);
  const head = useMemo(() => reducer.read(live.events), [live.events, reducer]);
  const status = liveStatus(live, head, now);
  const hello = live.hello;
  const view: View = {
    events: live.events,
    mode: "live",
    provenance: hello
      ? `Live from Khipu (${hello.workspace?.name ?? "workspace"}) · journal ${hello.epoch.slice(0, 8)} · ${total} events`
      : live.detail,
    synthetic: false,
    boundaries: [],
    problems: [],
    limits: LIVE_LIMITS,
  };
  const bar = (
    <div className="transport" role="group" aria-label="Live">
      {modes}
      <input
        type="range"
        min={0}
        max={Math.max(total - 1, 0)}
        value={Math.max(at, 0)}
        aria-label="Position in the journal"
        onChange={(event) => {
          const value = Number(event.target.value);
          setCursor(value);
          setAnchor(live.events[value]?.id ?? null);
          setFollow(value >= total - 1);
        }}
        className="scrub-live"
      />
      <span className="position">
        {Math.max(at + 1, 0)} / {total}
      </span>
      <button type="button" disabled={follow} onClick={() => setFollow(true)}>
        {follow ? "Following live" : "Go live"}
      </button>
    </div>
  );
  return (
    <StationView
      view={view}
      cursor={at}
      reducedState={follow ? head : undefined}
      status={status}
      transport={bar}
      content={content}
      sharing={disclosure?.sharing.audio as AudioSharing | undefined}
    />
  );
}

function Waiting({ modes, text }: { modes: ReactNode; text: string }) {
  return (
    <div className="station">
      <Header
        title={TITLE}
        status={{ mark: "…", detail: text, lit: false }}
        framing={NO_FRAMING}
      />
      <div className="transport">{modes}</div>
      <p className="empty">{text}</p>
    </div>
  );
}

type Mode = "live" | "replay" | "package" | "inscriptions";

/**
 * Reading state that a link can carry: ?mode=live|replay|package&session=<kind>:<id>&package=<name>.
 * The Station's former `history` is read as `replay`, and its former `fixture` as `live`.
 */
export function modeOf(value: string | null): Mode {
  if (value === "inscriptions") return "inscriptions";
  if (value === "replay" || value === "history") return "replay";
  if (value === "package") return "package";
  return "live";
}
function linkParam(name: string): string | null {
  return typeof location === "undefined"
    ? null
    : new URLSearchParams(location.search).get(name);
}
function setLinkParams(values: Record<string, string | null>) {
  if (typeof history === "undefined") return;
  const url = new URL(location.href);
  for (const [key, value] of Object.entries(values)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  history.replaceState(null, "", url);
}

function Station() {
  const [mode, setModeState] = useState<Mode>(() => modeOf(linkParam("mode")));
  useEffect(() => {
    const onPopState = () => setModeState(modeOf(linkParam("mode")));
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);
  const setMode = (next: Mode) => {
    setLinkParams({
      mode: next,
      ...(next === "replay" ? {} : { session: null }),
      ...(next === "package" ? {} : { package: null }),
    });
    setModeState(next);
  };
  const content = useMemo(() => new ContentStore(), []);
  useEffect(() => player.stop(), [mode]);
  const choices: [Mode, string][] = [
    ["live", "Live"],
    ["replay", "Replay"],
    ["package", "Packages"],
    ["inscriptions", "Inscriptions"],
  ];
  const modes = (
    <div className="modes" role="radiogroup" aria-label="What to play">
      {choices.map(([value, label]) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={mode === value}
          onClick={() => setMode(value)}
        >
          {label}
        </button>
      ))}
    </div>
  );
  if (mode === "live") return <LiveMode modes={modes} content={content} />;
  if (mode === "replay") return <ReplayMode modes={modes} content={content} />;
  if (mode === "inscriptions") return <InscriptionMode modes={modes} />;
  return <PackageMode modes={modes} />;
}

function InscriptionMode({ modes }: { modes: ReactNode }) {
  const sharing = usePrivateRead<{ enabled: boolean; revision: number }>({
    key: "station-inscription-sharing",
    load: (signal) =>
      request("/api/owner/station/inscriptions/settings", { signal }),
  });
  const action = usePrivateAction();
  return (
    <section className="inscription-station" aria-label="Station inscriptions">
      <h1>Station</h1>
      {modes}
      <p>
        Read retained inscriptions. Station's local sharing must be enabled, and
        each artifact needs current local disclosure uses. Turning inscription
        sharing on or off requires access on this computer.
      </p>
      {sharing.value && (
        <label className="inscription-check">
          <input
            type="checkbox"
            checked={sharing.value.enabled}
            disabled={action.busy}
            onChange={(event) => {
              const enabled = event.target.checked;
              void action.run(async (signal) => {
                await request("/api/owner/station/inscriptions/settings", {
                  method: "PUT",
                  signal,
                  body: { enabled, expected_revision: sharing.value?.revision },
                });
                await sharing.refresh();
              });
            }}
          />
          Share inscriptions with local Station readers
        </label>
      )}
      <a href="/connections">Inspect Station's general sharing settings</a>
      {sharing.value?.enabled && (
        <InscriptionHistory station selected={linkParam("inscription") ?? ""} />
      )}
      {[sharing.error?.message, action.error]
        .filter(Boolean)
        .map((message, index) => (
          <p key={index} role="alert">
            {message}
          </p>
        ))}
    </section>
  );
}

export default function StationPage() {
  const [bound, setBound] = useState(false);
  useEffect(() => {
    const unbind = bindStation();
    setBound(true);
    return () => {
      unbind();
      player.stop();
    };
  }, []);
  return (
    <div id="main" className="station-host">
      {bound ? <Station /> : <p role="status">Opening the Station…</p>}
    </div>
  );
}
