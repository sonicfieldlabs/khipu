import React from "react";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { ReplayReducer } from "../web/src/station/store/replay.ts";
import { reduceEvents, createState } from "../web/src/station/store/reduce.ts";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import { layout } from "../web/src/station/graph/layout.ts";
import { MemoryMap } from "../web/src/station/panels/MemoryMap.tsx";

Object.assign(globalThis, { React });
const events = validateTimeline(
  JSON.parse(
    readFileSync(
      "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
      "utf8",
    ),
  ),
).events;

test("incremental replay matches batch reduction without mutating earlier snapshots", () => {
  const reducer = new ReplayReducer();
  const first = events.slice(0, 20);
  const before = reducer.read(first);
  assert.deepEqual(before, reduceEvents(first));
  const at = reducer.applied;
  assert.deepEqual(reducer.read(events), reduceEvents(events));
  assert.equal(reducer.applied - at, events.length - first.length);
  assert.deepEqual(before, reduceEvents(first));
  assert.deepEqual(reducer.read(events, 8), reduceEvents(events.slice(0, 9)));
  const changed = events.map((e, i) =>
    i === 5 ? { ...e, status: "withheld" } : e,
  );
  assert.deepEqual(reducer.read(changed), reduceEvents(changed));
  assert.deepEqual(
    reducer.read(events.slice(0, 2)),
    reduceEvents(events.slice(0, 2)),
  );
});

test("large graph layout stays deterministic and graph rendering has a visible page budget", () => {
  const state = createState();
  for (let i = 0; i < 2000; i++)
    state.nodes.set(String(i), { id: String(i), kind: "memory", stub: false });
  const nodes = [...state.nodes.values()];
  assert.deepEqual(layout(nodes, []), layout([...nodes].reverse(), []));
  const html = renderToStaticMarkup(
    <MemoryMap state={state} modeLabel="Replay" />,
  );
  assert.match(html, /200 of 2000/);
  assert.match(html, /Next nodes/);
  assert.equal((html.match(/class="node /g) ?? []).length, 200);
});
