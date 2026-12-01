import { test } from "node:test";
import assert from "node:assert/strict";
import {
  fieldLayout,
  processWorld,
  visibleWorld,
  moving,
  defaultTrajectory,
  lenses,
} from "../web/src/observatoryModel.ts";
import type { World, Trace } from "../web/src/observatoryModel.ts";

function world(
  nodes: Trace[],
  edges: World["edges"] = [],
  trajectories: World["trajectories"] = [],
): World {
  return {
    nodes,
    edges,
    trajectories,
    observed_at: "2026-09-10T00:00:00Z",
    parts: {},
    counts: {
      memories: 0,
      sounds: 0,
      listening_accounts: 0,
      absences: 0,
      active_loops: 0,
    },
    window: "test",
    memory_has_more: false,
  };
}

test("automatic following keeps the completed loop visible after it settles", () => {
  const w = world(
    [],
    [],
    [
      {
        id: "child",
        kind: "run",
        label: "Current child",
        status: "running",
        nodes: [],
        href: "/history",
      },
      {
        id: "current",
        kind: "loop",
        label: "Current",
        status: "running",
        nodes: [],
        href: "/history",
      },
      {
        id: "old",
        kind: "loop",
        label: "Older swarm",
        swarm_id: "older",
        status: "complete",
        nodes: [],
        href: "/history",
      },
    ],
  );
  const followed = defaultTrajectory(w, "");
  assert.equal(followed, "current");
  w.trajectories.forEach((t) => {
    t.status = "complete";
  });
  assert.equal(defaultTrajectory(w, followed), "current");
});
test("the six lenses merge signals with listening and use projection language", () => {
  assert.deepEqual(
    lenses.map((lens) => lens.label),
    [
      "Whole field",
      "Signals & listening",
      "Memory",
      "Attention",
      "Sound",
      "Evidence",
    ],
  );
  const view = visibleWorld(
    world([
      { id: "source", kind: "signal", label: "source" },
      { id: "ear", kind: "listening", label: "ear" },
    ]),
    "signal",
    null,
    true,
  );
  assert.deepEqual(
    view.nodes.map((node) => node.id),
    ["source", "ear"],
  );
});
test("the field keeps selected evidence and active work within its visual bound", () => {
  const nodes: Trace[] = Array.from({ length: 300 }, (_, i) => ({
    id: String(i),
    kind: "memory",
    label: String(i),
    status: "retained",
  }));
  nodes[299].status = "running";
  const view = visibleWorld(world(nodes), "field", "298", false);
  assert.equal(view.nodes.length, 240);
  assert(view.nodes.some((n) => n.id === "298"));
  assert(view.nodes.some((n) => n.id === "299"));
});
test("turning interpretive links off preserves recorded lineage", () => {
  const w = world(
    [
      { id: "m", kind: "memory", label: "memory" },
      { id: "s", kind: "sound", label: "sound" },
    ],
    [
      {
        id: "a",
        source: "m",
        target: "s",
        kind: "influence",
        basis: "recorded",
        reason: "Explicit reference",
      },
      {
        id: "b",
        source: "m",
        target: "s",
        kind: "shared_label",
        basis: "derived",
        reason: "Shared label",
      },
    ],
  );
  const view = visibleWorld(w, "sound", null, false);
  assert.deepEqual(
    view.edges.map((e) => e.id),
    ["a"],
  );
  assert.equal(view.nodes.length, 2);
});
test("archive geometry is reproducible and unlabelled records remain finite", () => {
  const nodes: Trace[] = [
    { id: "a", kind: "memory", label: "a", tags: [] },
    { id: "b", kind: "memory", label: "b", tags: ["pulse"] },
  ];
  const first = fieldLayout(nodes, "memory");
  assert.deepEqual(first, fieldLayout(nodes, "memory"));
  for (const p of first.values())
    assert(Number.isFinite(p.x) && Number.isFinite(p.y));
});
test("swarm lanes share one source and retain real branching edges", () => {
  const w = world(
    [
      { id: "s", kind: "signal", label: "source" },
      { id: "a", kind: "listening", label: "a" },
      { id: "b", kind: "listening", label: "b" },
    ],
    [
      {
        id: "sa",
        source: "s",
        target: "a",
        kind: "source",
        basis: "recorded",
        reason: "Source",
      },
      {
        id: "sb",
        source: "s",
        target: "b",
        kind: "source",
        basis: "recorded",
        reason: "Source",
      },
    ],
    [
      {
        id: "one",
        kind: "loop",
        label: "One",
        status: "running",
        swarm_id: "swarm",
        nodes: ["s", "a"],
        href: "/history",
      },
      {
        id: "two",
        kind: "loop",
        label: "Two",
        status: "paused",
        swarm_id: "swarm",
        nodes: ["s", "b"],
        href: "/history",
      },
    ],
  );
  const map = processWorld(w, "swarm:swarm");
  assert.equal(map.rows.length, 2);
  assert.equal(map.nodes.filter((n) => n.id === "s").length, 1);
  assert.equal(map.edges.length, 2);
  assert(map.points.get("a")!.y < map.points.get("b")!.y);
  assert(
    !moving({
      id: "w",
      kind: "listening",
      label: "Waiting",
      status: "running",
      waiting_for: "hardware",
    }),
  );
  assert(
    !moving({ id: "p", kind: "listening", label: "Paused", status: "paused" }),
  );
});
