import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import {
  applyEvent,
  createState,
  isFailure,
  reduceEvents,
} from "../web/src/station/store/reduce.ts";
import { nowListening } from "../web/src/station/panels/SignalsPanel.tsx";

const timeline = () =>
  validateTimeline(
    JSON.parse(
      readFileSync(
        "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
        "utf-8",
      ),
    ),
  );

test("the reduction agrees with Khipu's own counts", () => {
  const value = timeline();
  const state = reduceEvents(value.events);
  assert.equal(state.counts.events, value.counts.events);
  assert.equal(state.counts.records, value.counts.records);
  assert.equal(state.counts.sounds, value.counts.sounds);
  assert.equal(state.counts.failures, value.counts.failures);
  assert.equal(value.events.filter(isFailure).length, value.counts.failures);
  assert.equal(
    state.nodes.size,
    value.events.filter((e) => e.kind === "graph.node_added").length,
  );
});

test("an event applied twice changes nothing, and pages equal one batch", () => {
  const events = timeline().events;
  const batch = reduceEvents(events);
  const paged = createState();
  for (let start = 0; start < events.length; start += 7) {
    for (const event of events.slice(Math.max(0, start - 3), start + 7))
      applyEvent(paged, event);
  }
  assert.deepEqual([...paged.records.keys()], [...batch.records.keys()]);
  assert.deepEqual(paged.counts, batch.counts);
  assert.deepEqual([...paged.lanes.entries()], [...batch.lanes.entries()]);
  assert.equal(paged.events.length, events.length);
});

test("lanes follow the Swarm's agents and a mid-cursor view has a current listener", () => {
  const events = timeline().events;
  const state = reduceEvents(events);
  assert.deepEqual([...state.lanes.keys()].sort(), [
    "listener-1",
    "listener-2",
  ]);
  const index = events.findIndex(
    (e) => e.kind === "run.stage_completed" && e.facts?.stage === "listening",
  );
  const mid = reduceEvents(events.slice(0, index + 1));
  assert.equal(nowListening(mid)?.stage, "listening");
  assert.equal(nowListening(reduceEvents(events)), undefined);
});

test("record numbers are this view's order unless Khipu supplies its own", () => {
  const state = reduceEvents(timeline().events);
  const numbers = [...state.records.values()].map((r) => [
    r.ordinal,
    r.ordinalScope,
  ]);
  assert.deepEqual(numbers, [
    [1, "view"],
    [2, "view"],
  ]);
});

test("sources are the kinds a session admitted, with control traffic apart", () => {
  const state = reduceEvents(timeline().events);
  const sources = [...state.sources.values()]
    .map((s) => [s.key, s.traffic])
    .sort();
  assert.deepEqual(sources, [
    ["control:modulation", "control"],
    ["provider:Internet Archive", "audio"],
    ["provider:Wikimedia Commons", "audio"],
    ["source:library", "audio"],
    ["source:radio", "audio"],
  ]);
});
