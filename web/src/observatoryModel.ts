import type { Card } from "./MemoryPanel";
export type Kind =
  | "signal"
  | "listening"
  | "memory"
  | "attention"
  | "sound"
  | "action"
  | "modulation"
  | "aperture"
  | "spectral_view"
  | "pack"
  | "agenda"
  | "snapshot";
export type Lens =
  "field" | "signal" | "memory" | "attention" | "sound" | "evidence";
export type Trace = {
  id: string;
  kind: Kind;
  label: string;
  detail?: string;
  at?: string;
  status?: string;
  tags?: string[];
  reason?: string;
  basis?: string;
  model?: string;
  harness_id?: string;
  effort?: string;
  modality?: string;
  provider?: string;
  href?: string;
  record_id?: string;
  card?: Card;
  accounts?: number;
  listeners?: number;
  absences?: number;
  disagreements?: number;
  sound_kind?: string;
  sound_id?: string;
  audio_key?: string;
  duration?: number;
  source_kind?: string;
  findings?: { kind: string; text: string }[];
  landmark?: boolean;
  stage?: string;
  waiting_for?: string;
  /** A circuit's marks (N6): a station it heard anew, a sounding it made, and a move's reading. */
  circuit_station?: boolean;
  circuit_sounding?: boolean;
  circuit_move?: string;
  layer?: string;
  ear?: string;
  confidence?: string;
  decider?: string;
  alternative_reading?: string;
  station?: string;
  held?: boolean;
  stub?: boolean;
};
export type TrafficType = "audio" | "context" | "control";

export type EdgeType =
  | "source_input"
  | "derivation"
  | "reuse"
  | "account_context"
  | "operator_config"
  | "execution_succession"
  /** Our reading of two records, never their lineage. Off by default. */
  | "interpretive";

export type Connection = {
  id: string;
  source: string;
  target: string;
  kind: string;
  edge_type?: EdgeType | string;
  traffic_type?: TrafficType | string;
  basis: "recorded" | "derived" | "proposed";
  reason: string;
  status?: string;
};
export type Trajectory = {
  id: string;
  label: string;
  kind: string;
  status: string;
  at?: string;
  nodes: string[];
  href: string;
  parent_id?: string;
  swarm_id?: string;
  cycle?: number;
  cycles?: number;
  stage?: string | number;
  reason?: string;
};
export type World = {
  observed_at: string;
  nodes: Trace[];
  edges: Connection[];
  trajectories: Trajectory[];
  parts: Record<string, { state: string; observed_at?: string }>;
  counts: {
    memories: number;
    sounds: number;
    listening_accounts: number;
    absences: number;
    active_loops: number;
  };
  window: string;
  memory_has_more: boolean;
  attention_has_more?: boolean;
  programs_have_more?: boolean;
};
export type Point = { x: number; y: number };
export const kindNames: Record<Kind, string> = {
  signal: "Signal",
  listening: "Listening",
  memory: "Memory",
  attention: "Attention",
  action: "Next move",
  sound: "Sound",
  modulation: "Modulation",
  aperture: "Aperture",
  spectral_view: "Spectral view",
  pack: "Pack",
  agenda: "Agenda",
  snapshot: "Snapshot",
};
export const lenses: { id: Lens; label: string; description: string }[] = [
  {
    id: "field",
    label: "Whole field",
    description:
      "A living atlas of sources, retained accounts and the routes between them.",
  },
  {
    id: "signal",
    label: "Signals & listening",
    description:
      "Sources and the recorded ways of attending to them. Shared sources do not imply identical captures.",
  },
  {
    id: "memory",
    label: "Memory",
    description:
      "An archive constellation. Shared saved labels draw records into interpretive clusters.",
  },
  {
    id: "attention",
    label: "Attention",
    description:
      "Events, comparisons and next moves. An open node marks a proposal, not a completed action.",
  },
  {
    id: "sound",
    label: "Sound",
    description:
      "Retained sound, audio ancestry and explicit memory influence.",
  },
  {
    id: "evidence",
    label: "Evidence",
    description:
      "Requested apertures, inspected views, packs and pinned configurations, each with its retained status.",
  },
];
export const alive = (n: { status?: string }) =>
  ["running", "paused", "pausing", "stopping"].includes(n.status || "");
export const moving = (n: Trace) => n.status === "running" && !n.waiting_for;
export function hash(value: string): number {
  let n = 2166136261;
  for (const c of value) n = Math.imul(n ^ c.charCodeAt(0), 16777619);
  return n >>> 0;
}
export function neighbors(id: string, edges: Connection[]) {
  const ids = new Set([id]);
  edges.forEach((e) => {
    if (e.source === id) ids.add(e.target);
    if (e.target === id) ids.add(e.source);
  });
  return ids;
}
const focusKinds: Record<Lens, Kind[]> = {
  evidence: ["aperture", "spectral_view", "pack", "agenda", "snapshot"],
  field: [
    "aperture",
    "spectral_view",
    "pack",
    "agenda",
    "snapshot",
    "signal",
    "listening",
    "memory",
    "attention",
    "action",
    "sound",
    "modulation",
  ],
  signal: ["signal", "listening"],
  memory: ["memory"],
  attention: ["attention", "action"],
  sound: ["sound"],
};
export function visibleWorld(
  world: World,
  lens: Lens,
  selected: string | null,
  interpretation: boolean,
) {
  // Interpretive relations are ours, not the record's. They stay hidden until
  // the reader asks for them, whether they are typed as interpretive or simply
  // derived from something we noticed.
  let edges = world.edges.filter(
    (e) =>
      interpretation ||
      (e.basis !== "derived" && e.edge_type !== "interpretive"),
  );
  let ids = new Set(
    world.nodes
      .filter((n) => focusKinds[lens].includes(n.kind))
      .map((n) => n.id),
  );
  const primary = new Set(ids);
  if (lens !== "field")
    edges.forEach((e) => {
      if (primary.has(e.source) || primary.has(e.target)) {
        ids.add(e.source);
        ids.add(e.target);
      }
    });
  const related = selected ? neighbors(selected, edges) : new Set<string>();
  related.forEach((id) => ids.add(id));
  const all = world.nodes.filter((n) => ids.has(n.id));
  const nodes = all
    .sort(
      (a, b) =>
        Number(related.has(b.id)) - Number(related.has(a.id)) ||
        Number(alive(b)) - Number(alive(a)) ||
        Number(!b.stub) - Number(!a.stub) ||
        (b.at || "").localeCompare(a.at || ""),
    )
    .slice(0, 240);
  ids = new Set(nodes.map((n) => n.id));
  edges = edges.filter((e) => ids.has(e.source) && ids.has(e.target));
  return { nodes, edges, total: all.length };
}
const centers: Record<Kind, Point> = {
  aperture: { x: 280, y: 100 },
  spectral_view: { x: 500, y: 100 },
  pack: { x: 750, y: 100 },
  agenda: { x: 850, y: 500 },
  snapshot: { x: 560, y: 500 },
  signal: { x: 130, y: 280 },
  modulation: { x: 240, y: 175 },
  listening: { x: 330, y: 290 },
  memory: { x: 565, y: 340 },
  attention: { x: 800, y: 275 },
  action: { x: 860, y: 455 },
  sound: { x: 1005, y: 365 },
};
export function fieldLayout(nodes: Trace[], lens: Lens): Map<string, Point> {
  const points = new Map<string, Point>();
  const primary = nodes.filter((n) => n.kind === lens);
  const tags = [
    ...new Set(primary.map((n) => n.tags?.[0] || "Unlabelled")),
  ].sort();
  const groups = new Map<string, Trace[]>();
  for (const node of nodes) {
    const group =
      lens === "memory" && node.kind === "memory"
        ? "tag:" + (node.tags?.[0] || "Unlabelled")
        : node.kind;
    groups.set(group, [...(groups.get(group) || []), node]);
  }
  for (const [group, members] of groups) {
    const kind = members[0].kind;
    let center = centers[kind];
    if (group.startsWith("tag:")) {
      const index = tags.indexOf(group.slice(4));
      const angle =
        (index / Math.max(tags.length, 1)) * Math.PI * 2 - Math.PI / 2;
      center = {
        x: 570 + Math.cos(angle) * 230,
        y: 330 + Math.sin(angle) * 180,
      };
    } else if (lens !== "field" && focusKinds[lens].includes(kind))
      center = { x: 570, y: 330 };
    const radius =
      lens !== "field" && kind === lens
        ? lens === "memory"
          ? 65
          : 205
        : kind === "memory"
          ? 150
          : kind === "sound"
            ? 94
            : 80;
    for (const n of members) {
      const angle = ((hash(n.id) % 3600) / 3600) * Math.PI * 2;
      const r =
        Math.sqrt(((hash(n.id + ":radius") % 900) + 100) / 1000) * radius;
      let point = {
        x: center.x + Math.cos(angle) * r,
        y: center.y + Math.sin(angle) * r,
      };
      for (let i = 0; i < 10; i++) {
        const clash = [...points.values()].find(
          (p) => Math.hypot(p.x - point.x, p.y - point.y) < 16,
        );
        if (!clash) break;
        point = {
          x: point.x + Math.cos(angle + i) * 13,
          y: point.y + Math.sin(angle + i) * 13,
        };
      }
      points.set(n.id, {
        x: Math.max(34, Math.min(1106, point.x)),
        y: Math.max(60, Math.min(594, point.y)),
      });
    }
  }
  return points;
}
export function curve(a: Point, b: Point, bend = 0) {
  const dx = b.x - a.x;
  return `M${a.x},${a.y} C${a.x + dx * 0.42},${a.y + bend} ${b.x - dx * 0.42},${b.y + bend} ${b.x},${b.y}`;
}
export function processWorld(world: World, selected: string) {
  const direct = world.trajectories.find((t) => t.id === selected);
  const members = selected.startsWith("swarm:")
    ? world.trajectories.filter((t) => t.swarm_id === selected.slice(6))
    : direct
      ? [direct]
      : world.trajectories.filter((t) => alive(t));
  const basis = members.length
    ? members
    : world.trajectories
        .filter((t) => ["loop", "chain", "discovery"].includes(t.kind))
        .slice(0, 3);
  const ids = new Set(basis.flatMap((t) => t.nodes));
  const nodes = world.nodes.filter((n) => ids.has(n.id));
  const edges = world.edges.filter(
    (e) => ids.has(e.source) && ids.has(e.target) && e.basis !== "derived",
  );
  const points = new Map<string, Point>(),
    buckets = new Map<string, Trace[]>();
  const cols: Record<Kind, number> = {
    aperture: 250,
    spectral_view: 440,
    pack: 640,
    agenda: 740,
    snapshot: 850,
    signal: 145,
    modulation: 250,
    listening: 340,
    memory: 530,
    attention: 740,
    action: 815,
    sound: 990,
  };
  for (const n of nodes) {
    const row = Math.max(
      0,
      basis.findIndex((t) => t.nodes.includes(n.id)),
    );
    const key = `${row}:${n.kind}`;
    buckets.set(key, [...(buckets.get(key) || []), n]);
  }
  const heights = basis.map((_, row) =>
    Math.max(
      160,
      ...[...buckets.entries()]
        .filter(([k]) => k.startsWith(row + ":"))
        .map(([, ns]) => Math.ceil(ns.length / 3) * 52 + 72),
    ),
  );
  const offsets = heights.map((_, i) =>
    heights.slice(0, i).reduce((a, b) => a + b, 60),
  );
  for (const [key, ns] of buckets) {
    const row = Number(key.split(":")[0]);
    ns.sort((a, b) => (a.at || "").localeCompare(b.at || ""));
    ns.forEach((n, i) =>
      points.set(n.id, {
        x: cols[n.kind] + ((i % 3) - 1) * 39,
        y: offsets[row] + 55 + Math.floor(i / 3) * 52,
      }),
    );
  }
  return {
    nodes,
    edges,
    points,
    rows: basis.map((t, i) => ({ ...t, y: offsets[i], height: heights[i] })),
    height: Math.max(
      280,
      heights.reduce((a, b) => a + b, 100),
    ),
  };
}

export function defaultTrajectory(world: World, previous: string): string {
  const active =
    world.trajectories.find(
      (t) => alive(t) && ["loop", "chain"].includes(t.kind),
    ) || world.trajectories.find(alive);
  if (active) return active.swarm_id ? "swarm:" + active.swarm_id : active.id;
  if (
    world.trajectories.some(
      (t) =>
        t.id === previous || (t.swarm_id && "swarm:" + t.swarm_id === previous),
    )
  )
    return previous;
  const swarm = world.trajectories.find((t) => t.swarm_id)?.swarm_id;
  return swarm ? "swarm:" + swarm : world.trajectories[0]?.id || "";
}
