/**
 * A seeded force layout. The same nodes and edges always give the same picture,
 * so a replay at the same cursor draws the same map. Position is a drawing
 * choice: it says nothing about time, similarity, agreement or evidence.
 */
import type { GraphEdge, GraphNode } from "../store/reduce.ts";

export interface Point {
  x: number;
  y: number;
}

/** FNV-1a, 32-bit: a stable hash for seeding positions from ids. */
export function hash(text: string): number {
  let value = 0x811c9dc5;
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index);
    value = Math.imul(value, 0x01000193) >>> 0;
  }
  return value >>> 0;
}

export function layout(
  nodes: GraphNode[],
  edges: GraphEdge[],
  size = { width: 1, height: 1 },
): Map<string, Point> {
  const ids = nodes.map((node) => node.id).sort();
  // Large graphs use a deterministic grid, avoiding quadratic force work.
  if (ids.length > 100) {
    const columns = Math.ceil(Math.sqrt(ids.length));
    const rows = Math.ceil(ids.length / columns);
    return new Map(
      ids.map((id, i) => [
        id,
        {
          x: (((i % columns) + 0.5) / columns) * size.width,
          y: ((Math.floor(i / columns) + 0.5) / rows) * size.height,
        },
      ]),
    );
  }
  const index = new Map(ids.map((id, i) => [id, i]));
  const count = ids.length;
  const positions = ids.map((id) => {
    const seed = hash(id);
    const angle = ((seed & 0xffff) / 0xffff) * Math.PI * 2;
    const radius = 0.15 + ((seed >>> 16) / 0xffff) * 0.3;
    return {
      x: 0.5 + Math.cos(angle) * radius,
      y: 0.5 + Math.sin(angle) * radius,
    };
  });
  const links = edges
    .map((edge) => [index.get(edge.source), index.get(edge.target)] as const)
    .filter(
      (pair): pair is readonly [number, number] =>
        pair[0] !== undefined && pair[1] !== undefined && pair[0] !== pair[1],
    )
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (count > 1) {
    const k = Math.sqrt(1 / count) * 0.9;
    const iterations = count > 400 ? 40 : count > 150 ? 90 : 160;
    let temperature = 0.08;
    for (let step = 0; step < iterations; step += 1) {
      const dx = new Float64Array(count);
      const dy = new Float64Array(count);
      for (let i = 0; i < count; i += 1) {
        for (let j = i + 1; j < count; j += 1) {
          let x = positions[i].x - positions[j].x;
          let y = positions[i].y - positions[j].y;
          let distance = Math.hypot(x, y);
          if (distance < 1e-6) {
            x = ((i - j) % 7) * 1e-3 + 1e-3;
            y = ((j - i) % 5) * 1e-3 + 1e-3;
            distance = Math.hypot(x, y);
          }
          const force = (k * k) / distance;
          dx[i] += (x / distance) * force;
          dy[i] += (y / distance) * force;
          dx[j] -= (x / distance) * force;
          dy[j] -= (y / distance) * force;
        }
      }
      for (const [a, b] of links) {
        const x = positions[a].x - positions[b].x;
        const y = positions[a].y - positions[b].y;
        const distance = Math.max(Math.hypot(x, y), 1e-6);
        const force = (distance * distance) / k;
        dx[a] -= (x / distance) * force;
        dy[a] -= (y / distance) * force;
        dx[b] += (x / distance) * force;
        dy[b] += (y / distance) * force;
      }
      for (let i = 0; i < count; i += 1) {
        // A weak pull to the centre keeps disconnected pieces on the page.
        dx[i] += (0.5 - positions[i].x) * 0.02;
        dy[i] += (0.5 - positions[i].y) * 0.02;
        const length = Math.max(Math.hypot(dx[i], dy[i]), 1e-9);
        const move = Math.min(length, temperature);
        positions[i] = {
          x: positions[i].x + (dx[i] / length) * move,
          y: positions[i].y + (dy[i] / length) * move,
        };
      }
      temperature *= 0.97;
    }
  }
  // Fit into the unit square with a margin, then scale.
  const xs = positions.map((p) => p.x);
  const ys = positions.map((p) => p.y);
  const [minX, maxX, minY, maxY] = [
    Math.min(...xs),
    Math.max(...xs),
    Math.min(...ys),
    Math.max(...ys),
  ];
  const spanX = Math.max(maxX - minX, 1e-6);
  const spanY = Math.max(maxY - minY, 1e-6);
  const out = new Map<string, Point>();
  ids.forEach((id, i) => {
    const x =
      count === 1 ? 0.5 : 0.06 + ((positions[i].x - minX) / spanX) * 0.88;
    const y =
      count === 1 ? 0.5 : 0.06 + ((positions[i].y - minY) / spanY) * 0.88;
    out.set(id, {
      x: Math.round(x * size.width * 100) / 100,
      y: Math.round(y * size.height * 100) / 100,
    });
  });
  return out;
}
