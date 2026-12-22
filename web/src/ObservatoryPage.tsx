import { MOVE_WORDS, ear } from "./circuit";
import { withEvidence } from "./evidenceModel";
import { EvidenceInspector } from "./EvidenceInspector";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AuditumModal } from "./MemoryPanel";
import { harnessName } from "./ListeningAccounts";
import type { Card } from "./MemoryPanel";
import { request } from "./api";
import { usePrivateRead } from "./usePrivateRead";
import { usePageVisible } from "./useKhipuFeed";
import {
  alive,
  moving,
  curve,
  fieldLayout,
  kindNames,
  lenses,
  neighbors,
  processWorld,
  defaultTrajectory,
  visibleWorld,
} from "./observatoryModel";
import type { Connection, Lens, Point, Trace, World } from "./observatoryModel";
import "./observatory.css";

function useField(paused: boolean) {
  const hidden = !usePageVisible();
  const retained = usePrivateRead<World>({
    key: "observatory",
    poll: !paused,
    interval: 3000,
    load: async (signal) => {
      const data = await request<World>("/api/owner/observatory", {
        signal,
        timeout: 10000,
      });
      if (
        !Array.isArray(data.nodes) ||
        !Array.isArray(data.edges) ||
        !Array.isArray(data.trajectories) ||
        !data.parts ||
        !data.counts
      )
        throw new Error("The field could not be read.");
      return data;
    },
  });
  return {
    world: retained.value,
    error: retained.error?.message ?? "",
    hidden,
  };
}

const short = (value: string, n = 58) =>
  value.length > n ? value.slice(0, n - 1) + "…" : value;
const readable = (value?: string) =>
  (value || "Not recorded").replaceAll("_", " ");
const clock = (value?: string) =>
  value
    ? new Date(value).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "—";

/** DESIGN.md §3: hue never identifies an owner alone, so every owner mark carries its letter. */
export const OWNER_LETTER: Partial<Record<Trace["kind"], string>> = {
  signal: "S",
  modulation: "S",
  listening: "L",
  aperture: "L",
  spectral_view: "L",
  memory: "M",
  attention: "R",
  action: "R",
  sound: "G",
};

function Mark({ node }: { node: Trace }) {
  const radius =
    node.kind === "memory" ? 5 + Math.min(5, (node.accounts || 0) * 0.8) : 6;
  return (
    <>
      {alive(node) && (
        <circle className={moving(node) ? "obs-pulse" : "obs-held"} r="17" />
      )}
      {node.absences ? (
        <circle className="obs-absence" r={radius + 6} strokeDasharray="2 5" />
      ) : null}
      {node.kind === "attention" || node.kind === "action" ? (
        <path className="obs-mark" d="M0,-8 L8,0 L0,8 L-8,0 Z" />
      ) : node.kind === "sound" ? (
        <rect
          className="obs-mark"
          x="-6"
          y="-6"
          width="12"
          height="12"
          rx="2"
        />
      ) : (
        <circle className="obs-mark" r={radius} />
      )}
      {node.kind === "listening" && <circle className="obs-inner" r="2" />}
      {node.landmark && (
        <path className="obs-landmark" d="M-3,-18 L0,-22 L3,-18 L0,-14 Z" />
      )}
      {OWNER_LETTER[node.kind] && (
        <text
          className="obs-owner-letter"
          x={radius + 4}
          y={-radius + 1}
          aria-hidden="true"
        >
          {OWNER_LETTER[node.kind]}
        </text>
      )}
    </>
  );
}

function Drawing({
  nodes,
  edges,
  points,
  selected,
  onSelect,
  process = false,
}: {
  nodes: Trace[];
  edges: Connection[];
  points: Map<string, Point>;
  selected: string | null;
  onSelect: (id: string, connection?: Connection) => void;
  process?: boolean;
}) {
  const related = useMemo(
    () => (selected ? neighbors(selected, edges) : null),
    [selected, edges],
  );
  const active = new Set(nodes.filter(moving).map((n) => n.id));
  const labelIds = useMemo(() => {
    if (process) return new Set(nodes.map((node) => node.id));
    const adjacent = selected ? neighbors(selected, edges) : new Set<string>();
    const ranked = [...nodes].sort(
      (a, b) =>
        Number(b.id === selected) - Number(a.id === selected) ||
        Number(adjacent.has(b.id)) - Number(adjacent.has(a.id)) ||
        Number(alive(b)) - Number(alive(a)) ||
        (b.at || "").localeCompare(a.at || ""),
    );
    const accepted = new Set<string>(),
      boxes: { x: number; y: number }[] = [];
    for (const node of ranked) {
      if (accepted.size >= 48) break;
      const point = points.get(node.id);
      if (!point) continue;
      const required =
        node.id === selected || adjacent.has(node.id) || alive(node);
      const collides = boxes.some(
        (box) =>
          Math.abs(box.x - point.x) < 105 && Math.abs(box.y - point.y) < 30,
      );
      if (!collides || required) {
        accepted.add(node.id);
        boxes.push(point);
      }
    }
    return accepted;
  }, [nodes, edges, points, selected, process]);
  const keyboard = (
    event: React.KeyboardEvent<SVGGElement>,
    index: number,
    id: string,
  ) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(id);
    }
    if (
      [
        "ArrowRight",
        "ArrowDown",
        "ArrowLeft",
        "ArrowUp",
        "Home",
        "End",
      ].includes(event.key)
    ) {
      event.preventDefault();
      const next =
        event.key === "Home"
          ? 0
          : event.key === "End"
            ? nodes.length - 1
            : (index +
                (event.key === "ArrowLeft" || event.key === "ArrowUp"
                  ? -1
                  : 1) +
                nodes.length) %
              nodes.length;
      const root = event.currentTarget.closest("svg");
      root?.querySelectorAll<SVGGElement>("[data-trace]")[next]?.focus();
    }
  };
  return (
    <>
      <g className="obs-connections">
        {edges.map((e) => {
          const a = points.get(e.source),
            b = points.get(e.target);
          if (!a || !b) return null;
          const focused = e.source === selected || e.target === selected;
          const d = curve(
            a,
            b,
            process && b.x <= a.x ? -60 : e.kind === "shared_label" ? 18 : -15,
          );
          return (
            <g
              key={e.id}
              className={`obs-edge ${e.basis} ${focused ? "focused" : ""} ${active.has(e.target) && e.status === "running" ? "flowing" : ""}`}
            >
              <path d={d} className="obs-edge-line" />
              {focused && (
                <path
                  d={d}
                  className="obs-edge-hit"
                  onClick={() => onSelect(e.target, e)}
                >
                  <title>{`[${(e.traffic_type || "traffic").toUpperCase()}] [${e.edge_type || e.kind}] (${e.basis}): ${e.reason}`}</title>
                </path>
              )}
            </g>
          );
        })}
      </g>
      <g className="obs-traces">
        {nodes.map((n, index) => {
          const p = points.get(n.id);
          if (!p) return null;
          const focused = selected === n.id;
          return (
            <g
              key={n.id}
              data-trace={n.id}
              role="button"
              tabIndex={
                focused ||
                (!selected && index === 0) ||
                (selected && !points.has(selected) && index === 0)
                  ? 0
                  : -1
              }
              aria-label={`${kindNames[n.kind]}: ${short(n.label, 130)}${n.status ? ", " + readable(n.status) : ""}`}
              aria-pressed={focused}
              onKeyDown={(e) => keyboard(e, index, n.id)}
              onClick={() => onSelect(n.id)}
              transform={`translate(${p.x},${p.y})`}
              className={`obs-node ${n.kind} ${n.status || ""} ${n.stub ? "stub" : ""} ${focused ? "selected" : ""} ${related && !related.has(n.id) ? "recede" : ""}`}
            >
              <title>
                {n.label}
                {n.reason ? " · " + n.reason : ""}
              </title>
              <circle className="obs-hit" r="20" />
              <circle className="obs-selection" r="22" />
              <Mark node={n} />
              {labelIds.has(n.id) && (
                <text
                  y="-28"
                  textAnchor={
                    p.x > 1000 ? "end" : p.x < 150 ? "start" : "middle"
                  }
                  className="obs-node-label"
                >
                  {short(n.label, 43)}
                </text>
              )}
              {n.waiting_for && (
                <text className="obs-wait-label" y="32" textAnchor="middle">
                  Waiting
                </text>
              )}
              {n.findings?.some((f) =>
                [
                  "convergence",
                  "agreement",
                  "divergence",
                  "disagreement",
                ].includes(f.kind),
              ) && (
                <text className="obs-finding-label" y="32" textAnchor="middle">
                  {
                    n.findings.find((f) =>
                      [
                        "convergence",
                        "agreement",
                        "divergence",
                        "disagreement",
                      ].includes(f.kind),
                    )?.kind
                  }
                </text>
              )}
            </g>
          );
        })}
      </g>
    </>
  );
}

function Evidence({
  node,
  connection,
  world,
  onSelect,
  onOpen,
}: {
  node?: Trace;
  connection?: Connection;
  world: World;
  onSelect: (id: string, edge?: Connection) => void;
  onOpen: (card: Card) => void;
}) {
  const links = node
    ? world.edges.filter((e) => e.source === node.id || e.target === node.id)
    : [];
  const nodeMap = useMemo(
    () => new Map(world.nodes.map((n) => [n.id, n])),
    [world.nodes],
  );
  if (!node)
    return (
      <div className="obs-evidence-content">
        <p className="obs-eyebrow">Reading the field</p>
        <h2>Follow a trace.</h2>
        <p>
          Choose a point to inspect the sound, account or attention event it
          represents. Follow its connections to see what it carried forward.
        </p>
        <div className="obs-reading-key">
          <p>
            <i className="obs-key-memory" /> Circles hold retained accounts.
          </p>
          <p>
            <i className="obs-key-attention" /> Diamonds mark attention and next
            moves.
          </p>
          <p>
            <i className="obs-key-sound" /> Squares carry sound and its lineage.
          </p>
        </div>
        <p className="obs-small">
          A broken grey ring marks acknowledged evidence limits. A halo moves
          only while activity is reported.
        </p>
        <p className="obs-small">
          Use arrow keys within a map, then Enter to inspect a trace.
        </p>
      </div>
    );
  return (
    <div className="obs-evidence-content" key={node.id}>
      <p className="obs-eyebrow">
        {kindNames[node.kind]} · {readable(node.status)}
      </p>
      <h2>{short(node.label, 145)}</h2>
      {node.detail &&
        node.detail !== node.label &&
        node.detail !== node.reason && <p>{node.detail}</p>}
      {connection && (
        <div className="obs-reason">
          <span>
            {connection.basis === "derived"
              ? "Interpretive connection"
              : connection.basis === "proposed"
                ? "Proposed connection"
                : "Recorded connection"}
            {connection.edge_type
              ? ` · ${connection.edge_type.replace(/_/g, " ")}`
              : ""}
            {connection.traffic_type
              ? ` · [Traffic: ${connection.traffic_type.toUpperCase()}]`
              : ""}
          </span>
          <p>{connection.reason || readable(connection.kind)}</p>
        </div>
      )}
      {node.reason && (
        <div className="obs-reason">
          <span>
            {node.kind === "action"
              ? "Reason for this move"
              : "Attention / action basis"}
          </span>
          <p>{node.reason}</p>
        </div>
      )}
      {node.basis && <p className="obs-small">{node.basis}</p>}
      {node.circuit_move && (
        <div className="obs-reason obs-circuit">
          <span>Circuit move</span>
          <p>
            {MOVE_WORDS[node.circuit_move] ?? readable(node.circuit_move)}
            {node.layer ? ` · ${node.layer}` : ""}
            {node.ear ? ` · ear: ${ear(node.ear)}` : ""}
            {node.confidence ? ` · ${node.confidence} confidence` : ""}
            {node.decider ? ` · decided by ${node.decider}` : ""}
            {node.held ? " · held window" : ""}
          </p>
          {node.alternative_reading && (
            <p className="obs-small">Alternative: {node.alternative_reading}</p>
          )}
        </div>
      )}
      {node.circuit_station && (
        <p className="obs-small">
          A station this circuit heard anew; each tie leads to a record heard
          there.
        </p>
      )}
      {node.circuit_sounding && (
        <p className="obs-small">
          A sounding this circuit made, and then listened to.
        </p>
      )}
      {node.kind === "memory" && !node.stub && (
        <div className="obs-account-note">
          <strong>{node.accounts || 0} listening accounts</strong>
          {node.card?.harness_id && (
            <span>
              {harnessName(node.card.harness_id)} ·{" "}
              {node.card.model_id || "model unconfirmed"} · external audio
            </span>
          )}
          <span>{node.listeners || 0} distinct listener identities</span>
          <span>
            {node.absences || 0} acknowledged absences ·{" "}
            {node.disagreements || 0} recorded disagreements
          </span>
          {node.landmark && <b>Preserved memory landmark</b>}
        </div>
      )}
      {node.model && (
        <p className="obs-small">
          {node.kind === "listening" ? "Configured model" : "Attributed model"}:{" "}
          <strong>{node.model}</strong>
          {node.provider ? " · " + node.provider : ""}
          {node.harness_id &&
            " · " + harnessName(node.harness_id) + " · external text"}
          {node.effort && " · " + node.effort + " effort"}
        </p>
      )}
      {node.modality && (
        <p className="obs-small">Modality: {readable(node.modality)}</p>
      )}
      {node.waiting_for && (
        <p className="obs-small">
          Waiting for {readable(node.waiting_for)}. The halo is held while this
          resource is occupied.
        </p>
      )}
      {node.findings?.length ? (
        <ul className="obs-findings">
          {node.findings.map((f, i) => (
            <li key={i}>
              <strong>{readable(f.kind)}</strong>
              <p>{f.text}</p>
            </li>
          ))}
        </ul>
      ) : null}
      {node.tags?.length ? (
        <div className="obs-tags">
          {node.tags.map((t) => (
            <span key={t}>{t}</span>
          ))}
        </div>
      ) : null}
      {node.audio_key && /^[a-f0-9]{64}$/.test(node.audio_key) && (
        <div className="obs-audition">
          <span>Listen to this retained sound</span>
          <audio
            key={node.audio_key}
            controls
            preload="none"
            src={`/api/owner/generation/audio/${node.audio_key}`}
          />
        </div>
      )}
      {node.card && (
        <button onClick={() => onOpen(node.card!)}>Open Auditum</button>
      )}
      {node.href && (
        <a className="obs-history-link" href={node.href}>
          Inspect saved trajectory ↗
        </a>
      )}
      {node.at && (
        <p className="obs-small obs-date">
          Recorded {new Date(node.at).toLocaleString()}
        </p>
      )}
      {!!links.length && (
        <div className="obs-evidence-links">
          <h3>
            Connections <span>{links.length}</span>
          </h3>
          {links.slice(0, 30).map((e) => {
            const other = nodeMap.get(
              e.source === node.id ? e.target : e.source,
            );
            if (!other) return null;
            return (
              <button
                key={e.id}
                onClick={() => onSelect(other.id, e)}
                className="obs-evidence-link"
              >
                <span>
                  {e.basis === "derived" ? "Shared label" : readable(e.kind)}{" "}
                  {e.target === node.id ? "↖" : "↗"}
                </span>
                <strong>{short(other.label, 85)}</strong>
              </button>
            );
          })}
          {links.length > 30 && (
            <p className="obs-small">
              Showing the first 30 connections in this window.
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function Trajectories({
  world,
  selected,
  onSelect,
}: {
  world: World;
  selected: string | null;
  onSelect: (id: string, edge?: Connection) => void;
}) {
  const [choice, setChoice] = useState("");
  const swarms = useMemo(
    () => [
      ...new Set(
        world.trajectories
          .map((t) => t.swarm_id)
          .filter((id): id is string => !!id),
      ),
    ],
    [world.trajectories],
  );
  const [followed, setFollowed] = useState("");
  const fallback = defaultTrajectory(world, followed);
  useEffect(() => {
    setFollowed(fallback);
  }, [fallback]);
  const validChoice =
    world.trajectories.some((t) => t.id === choice) ||
    swarms.some((s) => choice === "swarm:" + s);
  const chosen = validChoice ? choice : fallback;
  const map = useMemo(() => processWorld(world, chosen), [world, chosen]);
  return (
    <section className="obs-trajectories" aria-labelledby="obs-process-title">
      <div className="obs-section-top">
        <div>
          <p className="obs-eyebrow">Across the stack</p>
          <h2 id="obs-process-title">Trajectories of attention</h2>
        </div>
        <span className="obs-small">
          {map.rows.some(alive) ? "Active trajectory" : "Retained trajectory"}
        </span>
      </div>
      <p className="obs-section-description">
        A source can divide into parallel accounts. Re-listening returns through
        another modality; explicit memory and sound references carry the path
        forward.
      </p>
      {world.trajectories.length ? (
        <>
          <label className="obs-trajectory-picker">
            Follow a run, chain, loop or swarm
            <select value={chosen} onChange={(e) => setChoice(e.target.value)}>
              {swarms.length > 0 && (
                <optgroup label="Swarms">
                  {swarms.map((s, i) => (
                    <option key={s} value={"swarm:" + s}>
                      Swarm {s.slice(-6)} ·{" "}
                      {
                        world.trajectories.filter((t) => t.swarm_id === s)
                          .length
                      }{" "}
                      agents{!i ? " · latest" : ""}
                    </option>
                  ))}
                </optgroup>
              )}
              <optgroup label="Saved and active paths">
                {world.trajectories.map((t) => (
                  <option key={t.id} value={t.id}>
                    {readable(t.kind)} · {short(t.label || t.id, 65)} ·{" "}
                    {readable(t.status)} · {t.id.slice(-6)}
                  </option>
                ))}
              </optgroup>
            </select>
          </label>
          <div
            className="obs-process-scroll"
            tabIndex={0}
            role="region"
            aria-label="Branching process map; scroll horizontally on small screens"
          >
            <svg
              viewBox={`0 0 1140 ${map.height}`}
              className="obs-process-map"
              role="group"
              aria-label="Recorded paths through the stack"
            >
              {[
                "Signal",
                "Listening",
                "Memory",
                "Attention / next move",
                "Sound",
              ].map((label, i) => (
                <text
                  key={label}
                  x={[145, 340, 530, 775, 990][i]}
                  y="26"
                  textAnchor="middle"
                  className="obs-column-label"
                >
                  {label}
                </text>
              ))}
              {map.rows.map((row, i) => (
                <g key={row.id}>
                  <rect
                    x="15"
                    y={row.y}
                    width="1110"
                    height={row.height - 12}
                    rx="6"
                    className={i % 2 ? "obs-lane alternate" : "obs-lane"}
                  />
                  <text x="28" y={row.y + 22} className="obs-lane-title">
                    {short(row.label || row.kind, 75)} · {readable(row.status)}
                    {row.cycles
                      ? ` · cycle ${row.cycle || 0} / ${row.cycles}`
                      : ""}
                  </text>
                </g>
              ))}
              <Drawing
                {...map}
                selected={selected}
                onSelect={onSelect}
                process
              />
            </svg>
          </div>
          <div className="obs-path-notes">
            {map.rows.map((row) => (
              <div key={row.id}>
                <span className={`obs-status-dot ${row.status}`} />
                <p>
                  <strong>{row.label || readable(row.kind)}</strong>
                  <span>
                    {row.reason ||
                      (alive(row)
                        ? readable(String(row.stage || "Listening path active"))
                        : "Saved process and its confirmed traces")}
                  </span>
                </p>
                <a href={row.href}>History ↗</a>
              </div>
            ))}
          </div>
        </>
      ) : (
        <p className="obs-empty">
          No saved runs or loops are available in this window yet. Begin a
          listening run in Stack to leave a trajectory here.
        </p>
      )}
      <p className="obs-small">
        Connections record shared sources and explicit actions. A shared source
        is not evidence of agreement. Reported convergence or divergence appears
        on its attention event.
      </p>
    </section>
  );
}

export default function ObservatoryPage() {
  const [paused, setPaused] = useState(false);
  const [motion, setMotion] = useState(
    () => !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const [interpretation, setInterpretation] = useState(false);
  const [viewMode, setViewMode] = useState<"graph" | "table">("graph");
  const [lens, setLens] = useState<Lens>("field");
  const [selected, setSelected] = useState<string | null>(null);
  const [connection, setConnection] = useState<Connection>();
  const [opened, setOpened] = useState<Card | null>(null);
  const [zoom, setZoom] = useState(1);
  const evidence = useRef<HTMLElement>(null);
  const { world: rawWorld, error, hidden } = useField(paused);
  const [evidenceData, setEvidenceData] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [traceQuery, setTraceQuery] = useState("");
  useEffect(() => {
    if (!rawWorld) {
      setConnection(undefined);
      setOpened(null);
      setEvidenceData(null);
    }
  }, [rawWorld]);
  const world = useMemo(
    () => withEvidence(rawWorld, evidenceData),
    [rawWorld, evidenceData],
  );
  const lensTotals = useMemo(
    () =>
      Object.fromEntries(
        lenses.map((l) => [
          l.id,
          world ? visibleWorld(world, l.id, selected, interpretation).total : 0,
        ]),
      ) as Record<Lens, number>,
    [world, selected, interpretation],
  );
  const view = useMemo(
    () => (world ? visibleWorld(world, lens, selected, interpretation) : null),
    [world, lens, selected, interpretation],
  );
  const points = useMemo(
    () => fieldLayout(view?.nodes || [], lens),
    [view, lens],
  );
  const node = world?.nodes.find((n) => n.id === selected);
  const degraded =
    !!error ||
    Object.values(world?.parts || {}).some((p) => p.state !== "live");
  const animate = motion && !paused && !hidden && !degraded;
  const active =
    world?.trajectories.filter(
      (t) => t.status === "running" && ["loop", "chain"].includes(t.kind),
    ).length || 0;
  const hasActivity = world?.nodes.some(moving);
  const memoryGroups = useMemo(
    () =>
      lens === "memory"
        ? [
            ...new Set(
              (view?.nodes || [])
                .filter((n) => n.kind === "memory")
                .map((n) => n.tags?.[0] || "Unlabelled"),
            ),
          ].sort()
        : [],
    [view, lens],
  );
  const choose = useCallback((id: string, edge?: Connection) => {
    setSelected(id);
    setConnection(edge);
    if (window.matchMedia("(max-width: 900px)").matches)
      requestAnimationFrame(() => {
        evidence.current?.focus({ preventScroll: true });
        evidence.current?.scrollIntoView({
          behavior: "instant",
          block: "start",
        });
      });
  }, []);
  const description = lenses.find((l) => l.id === lens)!.description;
  return (
    <main id="main" className={`observatory ${animate ? "obs-animate" : ""}`}>
      <div className="obs-intro">
        <div>
          <p className="obs-eyebrow">
            A live interpretation of the listening stack
          </p>
          <h1>Observatory</h1>
          <p className="obs-question">
            What kind of attentional world is taking shape?
          </p>
        </div>
        <a className="obs-return" href="/stack">
          Set the conditions in Stack ↗
        </a>
      </div>
      <div className="obs-live-bar">
        <div role="status" className="obs-live-status">
          <i className={active && animate ? "in-motion" : ""} />
          <span>
            {error
              ? "Private view unavailable"
              : paused
                ? "View held"
                : !world
                  ? "Reading the field…"
                  : degraded
                    ? "Partial view · some traces are stale or unavailable"
                    : active
                      ? `${active} listening ${active === 1 ? "loop" : "loops"} in motion`
                      : hasActivity
                        ? "Live attention in motion"
                        : "Live view · between listening moves"}
          </span>
          {world && (
            <time dateTime={world.observed_at}>
              Observed {clock(world.observed_at)}
            </time>
          )}
        </div>
        <div className="obs-view-controls">
          <button
            onClick={() =>
              setViewMode((m) => (m === "graph" ? "table" : "graph"))
            }
            aria-pressed={viewMode === "table"}
          >
            {viewMode === "graph" ? "Tabular view" : "Graph view"}
          </button>
          <button onClick={() => setPaused((v) => !v)} aria-pressed={paused}>
            {paused ? "Resume view" : "Pause view"}
          </button>
          <button onClick={() => setMotion((v) => !v)} aria-pressed={motion}>
            Motion {motion ? "on" : "off"}
          </button>
        </div>
      </div>
      {paused && (
        <p className="obs-view-notice">
          The view is held until its access check expires. Resume to check
          current access. Runs and loops continue in Stack.
        </p>
      )}
      {error && (
        <p className="obs-view-notice" role="alert">
          {error}
        </p>
      )}
      <div className="obs-workspace">
        <div className="obs-main-field">
          <section id="observatory-field" aria-label="Attentional field">
            <div
              className="obs-lenses"
              role="radiogroup"
              aria-label="Visual lenses"
            >
              {lenses.map((l) => (
                <button
                  key={l.id}
                  type="button"
                  role="radio"
                  onClick={() => {
                    setLens(l.id);
                    setSelected(null);
                    setConnection(undefined);
                  }}
                  aria-checked={lens === l.id}
                >
                  {l.label} <span>{lensTotals[l.id] ?? 0}</span>
                </button>
              ))}
            </div>
            <div className="obs-lens-caption">
              <p>{description}</p>
              <button
                className="obs-link-toggle"
                onClick={() => setInterpretation((v) => !v)}
                aria-pressed={interpretation}
              >
                Shared-label links {interpretation ? "on" : "off"}
              </button>
            </div>
            <div className="obs-atlas-tools">
              <div className="obs-trace-search">
                <label htmlFor="obs-trace-query">Find a trace</label>
                <input
                  id="obs-trace-query"
                  type="search"
                  value={traceQuery}
                  onChange={(event) => setTraceQuery(event.target.value)}
                  placeholder="Sound, memory, event…"
                />
                {traceQuery.trim() && (
                  <ul aria-label="Trace search results">
                    {(world?.nodes || [])
                      .filter(
                        (item) =>
                          !item.stub &&
                          `${kindNames[item.kind]} ${item.label}`
                            .toLowerCase()
                            .includes(traceQuery.trim().toLowerCase()),
                      )
                      .slice(0, 25)
                      .map((item) => (
                        <li key={item.id}>
                          <button
                            onClick={() => {
                              choose(item.id);
                              setTraceQuery("");
                            }}
                          >
                            {kindNames[item.kind]} · {short(item.label, 80)}
                          </button>
                        </li>
                      ))}
                  </ul>
                )}
              </div>
              <div>
                <button
                  aria-label="Zoom out"
                  disabled={zoom <= 1}
                  onClick={() => setZoom((z) => Math.max(1, z - 0.5))}
                >
                  −
                </button>
                <button
                  aria-label="Reset field zoom"
                  onClick={() => setZoom(1)}
                >
                  {Math.round(zoom * 100)}%
                </button>
                <button
                  aria-label="Zoom in"
                  disabled={zoom >= 2.5}
                  onClick={() => setZoom((z) => Math.min(2.5, z + 0.5))}
                >
                  +
                </button>
              </div>
            </div>
            {viewMode === "table" ? (
              <div
                className="table-wrap obs-tabular-field"
                role="region"
                aria-label="Synchronized tabular view of visible traces"
              >
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Lens / Type</th>
                      <th scope="col">Trace Label &amp; Detail</th>
                      <th scope="col">Status</th>
                      <th scope="col">Observed / Recorded</th>
                      <th scope="col">Edge Types &amp; Neighborhood</th>
                    </tr>
                  </thead>
                  <tbody>
                    {view?.nodes.map((n) => {
                      const nodeEdges = (view?.edges || []).filter(
                        (e) => e.source === n.id || e.target === n.id,
                      );
                      const focused = selected === n.id;
                      return (
                        <tr
                          key={n.id}
                          data-selected={focused}
                          onClick={() => choose(n.id)}
                        >
                          <td>
                            <strong>{kindNames[n.kind]}</strong>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="link-button"
                              aria-pressed={focused}
                              onClick={(e) => {
                                e.stopPropagation();
                                choose(n.id);
                              }}
                            >
                              {short(n.label, 80)}
                            </button>
                            {n.detail && n.detail !== n.label && (
                              <small className="mono break">
                                {short(n.detail, 100)}
                              </small>
                            )}
                          </td>
                          <td>{readable(n.status)}</td>
                          <td>
                            {n.at ? new Date(n.at).toLocaleString() : "—"}
                          </td>
                          <td>
                            {nodeEdges.length ? (
                              <ul className="obs-table-edges">
                                {nodeEdges.map((e) => (
                                  <li key={e.id}>
                                    <span className="mono obs-edge-type">
                                      {readable(e.edge_type || e.kind)}
                                    </span>{" "}
                                    {e.traffic_type && (
                                      <span className="mono obs-edge-traffic">
                                        [{e.traffic_type.toUpperCase()}]
                                      </span>
                                    )}
                                    <small>({e.basis})</small>:{" "}
                                    {short(e.reason, 60)}
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {!view?.nodes.length && (
                  <p className="obs-no-traces">
                    {!world
                      ? "Reading the listening field…"
                      : degraded
                        ? "This part of the field is unavailable."
                        : "No retained traces in this lens yet."}
                  </p>
                )}
              </div>
            ) : (
              <div
                className="obs-field-scroll"
                tabIndex={0}
                role="region"
                aria-label="Attentional atlas; use zoom to explore the field"
              >
                <svg
                  viewBox="0 0 1140 640"
                  style={{ width: `${zoom * 100}%` }}
                  className="obs-field"
                  role="group"
                  aria-label={`${lenses.find((l) => l.id === lens)!.label} constellation`}
                >
                  <defs>
                    <pattern
                      id="obs-grid"
                      width="24"
                      height="24"
                      patternUnits="userSpaceOnUse"
                    >
                      <circle cx="1" cy="1" r=".65" className="obs-grid-dot" />
                    </pattern>
                  </defs>
                  <rect width="1140" height="640" fill="url(#obs-grid)" />
                  <g className="obs-terrain" aria-hidden="true">
                    <ellipse cx="560" cy="330" rx="380" ry="240" />
                    <ellipse cx="560" cy="330" rx="490" ry="285" />
                    <path d="M45 535 Q340 25 625 500 T1100 165" />
                  </g>
                  {memoryGroups.map((tag, i) => {
                    const angle =
                      (i / memoryGroups.length) * Math.PI * 2 - Math.PI / 2;
                    const x = 570 + Math.cos(angle) * 230,
                      y = 330 + Math.sin(angle) * 180;
                    return (
                      <g
                        key={tag}
                        className="obs-memory-cluster"
                        aria-hidden="true"
                      >
                        <circle cx={x} cy={y} r="82" />
                        <text x={x} y={y - 92} textAnchor="middle">
                          {short(tag, 32)}
                        </text>
                      </g>
                    );
                  })}
                  {lens === "field" ? (
                    <g className="obs-territories" aria-hidden="true">
                      <text x="62" y="95">
                        01 / SIGNAL
                      </text>
                      <text x="290" y="140">
                        02 / LISTENING
                      </text>
                      <text x="490" y="570">
                        03 / MEMORY
                      </text>
                      <text x="775" y="105">
                        04 / ATTENTION
                      </text>
                      <text x="940" y="545">
                        05 / SOUND
                      </text>
                    </g>
                  ) : (
                    <text className="obs-territory-title" x="42" y="48">
                      {lenses.find((l) => l.id === lens)!.label}
                    </text>
                  )}
                  {view && (
                    <Drawing
                      {...view}
                      points={points}
                      selected={selected}
                      onSelect={choose}
                    />
                  )}
                  {!view?.nodes.length && (
                    <text
                      x="570"
                      y="320"
                      textAnchor="middle"
                      className="obs-no-traces"
                    >
                      {!world
                        ? "Reading the listening field…"
                        : degraded
                          ? "This part of the field is unavailable."
                          : "No retained traces in this lens yet."}
                    </text>
                  )}
                </svg>
              </div>
            )}
            <div className="obs-legend">
              <span className="obs-legend-owners">
                Owners:{" "}
                {(
                  [
                    ["S", "signals", "signals"],
                    ["L", "listening", "listening"],
                    ["M", "memory", "memory"],
                    ["R", "reasoning", "reasoning"],
                    ["G", "generation", "generation"],
                  ] as const
                ).map(([letter, owner, name]) => (
                  <span key={letter}>
                    <b className={`obs-owner-swatch ${owner}`} />
                    <code>{letter}</code> {name}
                  </span>
                ))}
              </span>
              <span>
                <i /> Recorded relation
              </span>
              <span>
                <i className="derived" /> Shared saved label (opt-in)
              </span>
              <span>
                <i className="proposed" /> Proposed move
              </span>
              <span className="obs-legend-types">
                Types: <code>source_input</code> · <code>derivation</code> ·{" "}
                <code>reuse</code> · <code>account_context</code> ·{" "}
                <code>operator_config</code> · <code>execution_succession</code>
              </span>
              <span className="obs-legend-types">
                Traffic: <strong>🔊 Audio</strong> (sound bytes) ·{" "}
                <strong>📜 Context</strong> (metadata/account) ·{" "}
                <strong>⚙️ Control</strong> (directive/schedule)
              </span>
            </div>
            <p className="obs-map-note">
              Positions are interpretive, not geographic or a measured acoustic
              spectrum.{" "}
              {lens === "memory"
                ? "Clusters follow saved labels, not measured semantic similarity. "
                : ""}
              Memory rings grow with the number of retained listening accounts.{" "}
              {view && view.total > view.nodes.length
                ? `Showing ${view.nodes.length} of ${view.total} traces in this lens; selected neighbors and active traces take priority.`
                : ""}
            </p>
          </section>
          {world && (
            <Trajectories world={world} selected={selected} onSelect={choose} />
          )}
        </div>
        <aside
          ref={evidence}
          className="obs-evidence"
          aria-label="Trace evidence"
          tabIndex={-1}
        >
          <a className="obs-back-field" href="#observatory-field">
            Back to the field ↑
          </a>
          {selected && (
            <button
              className="obs-clear"
              onClick={() => {
                setSelected(null);
                setConnection(undefined);
              }}
            >
              Clear selection ×
            </button>
          )}
          {world ? (
            <>
              <Evidence
                node={node}
                connection={connection}
                world={world}
                onSelect={choose}
                onOpen={setOpened}
              />
              {node?.kind === "memory" && node.record_id && (
                <EvidenceInspector
                  recordId={node.record_id}
                  onEvidence={setEvidenceData}
                />
              )}
            </>
          ) : (
            <p className="obs-small">
              Evidence will appear with the first field reading.
            </p>
          )}
        </aside>
      </div>
      {world && (
        <section className="obs-field-notes" aria-label="Scope of this view">
          <p className="obs-eyebrow">The projection window</p>
          <p>
            {world.parts.memory?.observed_at ? (
              <>
                <strong>{world.counts.memories} retained memories</strong> hold{" "}
                {world.counts.listening_accounts} listening accounts and{" "}
                {world.counts.absences} acknowledged absences.{" "}
              </>
            ) : (
              "Memory has not been read. "
            )}
            {world.parts.library?.observed_at ? (
              <>
                <strong>{world.counts.sounds} sounds</strong> carry the
                available audio traces.
              </>
            ) : (
              "The sound Library has not been read."
            )}
          </p>
          <p className="obs-small">
            {world.window} Counts describe this projection window. The field
            refreshes about every three seconds; memory and Library metadata
            refresh about every ten seconds. Viewing does not start listening,
            reasoning or generation.
          </p>
          {(world.memory_has_more ||
            world.attention_has_more ||
            world.programs_have_more) && (
            <p className="obs-small">
              Older retained material exists outside this window. Open History
              for archive search and exact records.
            </p>
          )}
          <details>
            <summary>Reading times and evidence limits</summary>
            <ul>
              {Object.entries(world.parts).map(([name, part]) => (
                <li key={name}>
                  {readable(name)}: {part.state} ·{" "}
                  {part.observed_at
                    ? `last read ${clock(part.observed_at)}`
                    : "no successful reading"}
                </li>
              ))}
            </ul>
            <p>
              Only recorded references form solid connections. Dotted
              connections compare saved labels. Proposed moves remain open until
              an execution receipt confirms the action. Missing ancestors are
              marked as outside this window.
            </p>
            <a href="/monitor">Open operational Monitor ↗</a>
          </details>
        </section>
      )}
      {opened && (
        <AuditumModal record={opened} onClose={() => setOpened(null)} />
      )}
    </main>
  );
}
