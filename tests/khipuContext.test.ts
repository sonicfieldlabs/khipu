import assert from "node:assert/strict";
import { test } from "node:test";
import { reducer } from "../web/src/KhipuContext";
import { initial } from "../web/src/khipuSettings";

type State = Parameters<typeof reducer>[0];
const start = (ref: string): State => ({
  options: { ...initial, source: { ...initial.source, kind: "library", ref } },
  choices: {},
  swarm: false,
  details: null,
  dirtyReasoning: false,
  dirtyDecision: [],
  decisionLoaded: false,
  generationMode: "prompt",
  files: [],
});
const withRef = (state: State, ref: string) =>
  reducer(state, {
    type: "options",
    value: (o) => ({ ...o, source: { ...o.source, ref } }),
  });

test("Swarm holds when the library's default fills an empty signal", () => {
  const swarm = reducer(start(""), { type: "mode", value: 5 });
  assert.equal(swarm.swarm, true);
  assert.equal(withRef(swarm, "lib_first").swarm, true);
});

test("choosing another signal or kind still leaves Swarm", () => {
  const swarm = reducer(start("lib_first"), { type: "mode", value: 5 });
  assert.equal(withRef(swarm, "lib_second").swarm, false);
  assert.equal(reducer(swarm, { type: "mode", value: 0 }).swarm, false);
});
