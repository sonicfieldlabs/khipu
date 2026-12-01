import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import { layout } from "../web/src/station/graph/layout.ts";
import { reduceEvents } from "../web/src/station/store/reduce.ts";

const graph = () => {
  const state = reduceEvents(
    validateTimeline(
      JSON.parse(
        readFileSync(
          "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
          "utf-8",
        ),
      ),
    ).events,
  );
  return { nodes: [...state.nodes.values()], edges: [...state.edges.values()] };
};

test("the same graph always draws the same picture, whatever the input order", () => {
  const { nodes, edges } = graph();
  const first = layout(nodes, edges, { width: 100, height: 100 });
  const again = layout([...nodes].reverse(), [...edges].reverse(), {
    width: 100,
    height: 100,
  });
  assert.deepEqual([...first.entries()].sort(), [...again.entries()].sort());
  for (const point of first.values()) {
    assert.ok(point.x >= 0 && point.x <= 100 && point.y >= 0 && point.y <= 100);
  }
  assert.equal(first.size, nodes.length);
});

test("a single node and an empty graph are drawn without error", () => {
  assert.equal(layout([], []).size, 0);
  const one = layout([{ id: "memory:a", kind: "memory", stub: false }], []);
  assert.deepEqual(one.get("memory:a"), { x: 0.5, y: 0.5 });
});
