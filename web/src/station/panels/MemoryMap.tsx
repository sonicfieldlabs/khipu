import { useEffect, useMemo, useRef, useState } from "react";
import { layout } from "../graph/layout.ts";
import type { GraphEdge, GraphNode, StationState } from "../store/reduce.ts";

const DASH: Record<string, string | undefined> = {
  recorded: undefined,
  derived: "1.2 0.9",
  proposed: "0.3 0.8",
};

function Mark({
  node,
  x,
  y,
  scale,
}: {
  node: GraphNode;
  x: number;
  y: number;
  scale: number;
}) {
  const r = 1.3 * scale;
  const label = `${node.kind}${node.status ? `, ${node.status}` : ""}${node.stub ? ", outside this view" : ""}`;
  const common = {
    className: `node kind-${node.kind}${node.stub ? " stub" : ""}`,
    role: "img",
    "aria-label": label,
  };
  switch (node.kind) {
    case "sound":
      return (
        <rect
          {...common}
          x={x - r}
          y={y - r}
          width={r * 2}
          height={r * 2}
          transform={`rotate(45 ${x} ${y})`}
        />
      );
    case "listening":
      return <circle {...common} cx={x} cy={y} r={r * 0.7} />;
    case "attention":
    case "action":
      return (
        <polygon
          {...common}
          points={`${x},${y - r} ${x + r},${y + r * 0.8} ${x - r},${y + r * 0.8}`}
        />
      );
    case "memory":
      return <circle {...common} cx={x} cy={y} r={r} />;
    default:
      return (
        <rect
          {...common}
          x={x - r * 0.8}
          y={y - r * 0.8}
          width={r * 1.6}
          height={r * 1.6}
        />
      );
  }
}

function Figure({
  nodes,
  edges,
  scale = 1,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  scale?: number;
}) {
  const geometry = JSON.stringify([
    nodes.map((n) => n.id).sort(),
    edges.map((e) => [e.source, e.target]).sort(),
  ]);
  const points = useMemo(
    () => layout(nodes, edges, { width: 100, height: 100 }),
    [geometry],
  );
  return (
    <svg
      viewBox="0 0 100 100"
      className="graph"
      role="img"
      aria-label={`${nodes.length} nodes and ${edges.length} relations`}
    >
      {edges.map((edge) => {
        const a = points.get(edge.source);
        const b = points.get(edge.target);
        if (!a || !b) return null;
        return (
          <line
            key={edge.id}
            x1={a.x}
            y1={a.y}
            x2={b.x}
            y2={b.y}
            className={`edge edge-${edge.edgeType}`}
            strokeDasharray={DASH[edge.basis ?? "recorded"]}
          />
        );
      })}
      {nodes.map((node) => {
        const p = points.get(node.id);
        return p ? (
          <Mark key={node.id} node={node} x={p.x} y={p.y} scale={scale} />
        ) : null;
      })}
    </svg>
  );
}

export function MemoryMap({
  state,
  modeLabel,
  compact = false,
}: {
  state: StationState;
  modeLabel: string;
  /** A denser rendering for an embedding: a short count and icon buttons. */
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [interpretive, setInterpretive] = useState(false);
  const dialog = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(0);
  const allNodes = useMemo(
    () => [...state.nodes.values()].sort((a, b) => a.id.localeCompare(b.id)),
    [state.nodes],
  );
  const currentPage = Math.min(
    page,
    Math.max(0, Math.ceil(allNodes.length / 200) - 1),
  );
  const nodes = useMemo(
    () => allNodes.slice(currentPage * 200, (currentPage + 1) * 200),
    [allNodes, currentPage],
  );
  const edges = useMemo(() => {
    const ids = new Set(nodes.map((n) => n.id));
    return [...state.edges.values()]
      .filter(
        (edge) =>
          (interpretive || edge.edgeType !== "interpretive") &&
          ids.has(edge.source) &&
          ids.has(edge.target),
      )
      .slice(0, 1000);
  }, [state.edges, nodes, interpretive]);
  useEffect(() => {
    if (!open) return;
    const previous =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    dialog.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        return;
      }
      if (event.key !== "Tab" || !dialog.current) return;
      const focusables = [
        ...dialog.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), a[href], select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ];
      if (!focusables.length) {
        event.preventDefault();
        dialog.current.focus();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey) {
        if (
          document.activeElement === first ||
          document.activeElement === dialog.current
        ) {
          event.preventDefault();
          last.focus();
        }
      } else if (document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previous?.focus();
    };
  }, [open]);
  const hidden = [...state.edges.values()].filter(
    (edge) => edge.edgeType === "interpretive",
  ).length;
  return (
    <section
      className="panel map"
      aria-labelledby="map-title"
      data-density={compact ? "compact" : undefined}
    >
      <header>
        <h2 id="map-title">
          <span className="panel-number">{compact ? "2." : "3."}</span>{" "}
          {compact ? "Akousmata Map" : "Memory map"}
        </h2>
        <p>
          {compact
            ? "Retained memories, sounds and relations"
            : "Retained memories, sounds and the relations the receipts name"}
        </p>
      </header>
      {nodes.length ? (
        <Figure nodes={nodes} edges={edges} />
      ) : (
        <p className="empty">No memory at this point.</p>
      )}
      <footer className="panel-foot">
        {compact ? (
          <span title="At most 1000 relations are drawn within a page">
            {nodes.length} of {allNodes.length} nodes
          </span>
        ) : (
          <span>
            Nodes: {nodes.length} of {allNodes.length} · at most 1000 relations
            within this page
          </span>
        )}
        {allNodes.length > 200 && (
          <>
            <button
              type="button"
              disabled={currentPage === 0}
              onClick={() => setPage(currentPage - 1)}
              aria-label={compact ? "Previous nodes" : undefined}
              title={compact ? "Previous nodes" : undefined}
            >
              {compact ? <span aria-hidden="true">‹</span> : "Previous nodes"}
            </button>
            <span>
              {compact ? "page " : "Page "}
              {currentPage + 1} {compact ? "of" : "/"}{" "}
              {Math.ceil(allNodes.length / 200)}
            </span>
            <button
              type="button"
              disabled={(currentPage + 1) * 200 >= allNodes.length}
              onClick={() => setPage(currentPage + 1)}
              aria-label={compact ? "Next nodes" : undefined}
              title={compact ? "Next nodes" : undefined}
            >
              {compact ? <span aria-hidden="true">›</span> : "Next nodes"}
            </button>
          </>
        )}
        {compact ? (
          <span
            className="mode-mark"
            role="img"
            aria-label={modeLabel}
            title={modeLabel}
          >
            {/^live/i.test(modeLabel) ? "●" : "▷"}
          </span>
        ) : (
          <span>{modeLabel}</span>
        )}
        <button
          type="button"
          className="link"
          onClick={() => setOpen(true)}
          disabled={!nodes.length}
          aria-label={compact ? "Expand the Akousmata Map" : undefined}
          title={compact ? "Expand the Akousmata Map" : undefined}
        >
          {compact ? <span aria-hidden="true">⤢</span> : "Expand"}
        </button>
      </footer>
      {open && (
        <div className="overlay" onClick={() => setOpen(false)}>
          <div
            className="dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="map-dialog-title"
            tabIndex={-1}
            ref={dialog}
            onClick={(event) => event.stopPropagation()}
          >
            <header className="dialog-head">
              <h2 id="map-dialog-title">
                {compact ? "Akousmata Map" : "Memory map"}
              </h2>
              <label>
                <input
                  type="checkbox"
                  checked={interpretive}
                  onChange={(event) => setInterpretive(event.target.checked)}
                />{" "}
                Show interpretive relations{hidden ? ` (${hidden} hidden)` : ""}
              </label>
              <button type="button" onClick={() => setOpen(false)}>
                Close
              </button>
            </header>
            <div className="dialog-body">
              <Figure nodes={nodes} edges={edges} scale={0.8} />
              <div className="legend">
                <p>
                  Circle: memory · diamond: sound · dot: listening · triangle:
                  attention · square: signal or other. Solid: recorded relation
                  · dashed: derived · dotted: proposed. Position is a drawing
                  choice and carries no meaning.
                </p>
                <table>
                  <caption>Relations ({edges.length})</caption>
                  <thead>
                    <tr>
                      <th scope="col">Type</th>
                      <th scope="col">Traffic</th>
                      <th scope="col">Basis</th>
                      <th scope="col">From</th>
                      <th scope="col">To</th>
                    </tr>
                  </thead>
                  <tbody>
                    {edges.map((edge) => (
                      <tr key={edge.id}>
                        <td>{edge.edgeType}</td>
                        <td>{edge.traffic ?? "unknown"}</td>
                        <td>{edge.basis ?? "unknown"}</td>
                        <td>{edge.source.split(":")[0]}</td>
                        <td>{edge.target.split(":")[0]}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
