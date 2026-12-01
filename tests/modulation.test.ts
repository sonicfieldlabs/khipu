import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  curveValue,
  lfoValue,
  mapValue,
  sanitizeModulation,
  sequencerValue,
  slewValue,
} from "../web/src/modulation.ts";

const vectors = JSON.parse(
  readFileSync(
    new URL("./fixtures/modulation-vectors.json", import.meta.url),
    "utf8",
  ),
);
const near = (a: number, b: number) => Math.abs(a - b) <= 1e-9;

test("lfo curves agree with the Central to 1e-9", () => {
  for (const entry of vectors.lfo) {
    for (const caseValue of entry.cases) {
      if (entry.spec.waveform === "sample_hold") continue;
      const sampled = lfoValue(entry.spec, caseValue.seconds, caseValue.steps);
      assert.ok(typeof sampled.value === "number");
      assert.ok(near(sampled.value, caseValue.value), entry.spec.id);
      assert.equal(sampled.basis, caseValue.basis, entry.spec.id);
    }
  }
});

test("sequencer curves agree with the Central to 1e-9", () => {
  for (const entry of vectors.sequencer) {
    for (const caseValue of entry.cases) {
      const sampled = sequencerValue(
        entry.spec,
        caseValue.seconds,
        caseValue.steps,
      );
      assert.ok(typeof sampled.value === "number");
      assert.ok(near(sampled.value, caseValue.value), entry.spec.id);
      assert.equal(sampled.basis, caseValue.basis, entry.spec.id);
    }
  }
});

test("curve shaping agrees with the Central to 1e-9", () => {
  for (const caseValue of vectors.curve)
    assert.ok(
      near(curveValue(caseValue.curve, caseValue.value), caseValue.result),
      caseValue.curve,
    );
});

test("slew smoothing agrees with the Central to 1e-9", () => {
  for (const caseValue of vectors.slew)
    assert.ok(
      near(
        slewValue(
          caseValue.previous,
          caseValue.target,
          caseValue.dt,
          caseValue.seconds,
        ),
        caseValue.result,
      ),
    );
});

test("mapping agrees with the Central to 1e-9", () => {
  for (const caseValue of vectors.mapping) {
    const result = mapValue(
      caseValue.route,
      caseValue.value,
      caseValue.destination,
      caseValue.base,
    );
    if (typeof caseValue.result === "number") {
      assert.ok(typeof result === "number");
      assert.ok(near(result, caseValue.result), caseValue.route.id);
    } else {
      assert.deepEqual(result, caseValue.result);
    }
  }
});

test("a stored draft drops what the Central would refuse", () => {
  const draft = sanitizeModulation({
    enabled: true,
    clock: { heartbeat_seconds: 1, start_phase_reset: true },
    notes: "",
    sources: [
      { id: "lfo-1", type: "lfo", waveform: "sine" },
      { id: "llm-1", type: "agent", kind: "llm", brief: "widen" },
      { id: "ghost", type: "oscillator" },
      { type: "lfo" },
    ],
    routes: [
      { id: "r1", source_id: "lfo-1", destination: "listening.seconds" },
      { id: "r2", source_id: "llm-1", destination: "listening.seconds" },
      { id: "r3", source_id: "ghost", destination: "listening.seconds" },
    ],
  });
  assert.ok(draft);
  // The retired model-backed kind, an unknown type and a source without an id go.
  assert.deepEqual(
    draft.sources.map((s) => s.id),
    ["lfo-1"],
  );
  // Routes pointing at sources that no longer exist go with them.
  assert.deepEqual(
    draft.routes.map((r) => r.id),
    ["r1"],
  );
});

test("a function agent survives a stored draft", () => {
  const draft = sanitizeModulation({
    enabled: false,
    sources: [{ id: "a-1", type: "agent", kind: "function", expression: "t" }],
    routes: [],
  });
  assert.equal(draft?.sources.length, 1);
});

test("malformed storage is not a modulation", () => {
  for (const value of [null, {}, "text", { enabled: true }, { sources: [] }])
    assert.equal(sanitizeModulation(value), null);
});

test("the drawn curve follows swing, which the editor used to ignore", () => {
  const base = {
    type: "sequencer" as const,
    id: "seq",
    values: [0, 1, 0, 1],
    step_length_steps: 1,
    step_length_seconds: null,
    loop: "forward" as const,
    interpolate: "linear" as const,
  };
  const straight = { ...base, swing: 0 };
  const swung = { ...base, swing: 0.5 };
  // The editor draws with this evaluator, so a swung sequence is drawn swung.
  const differs = [0.5, 1.0, 1.5, 2.5].some(
    (steps) =>
      Math.abs(
        (sequencerValue(straight, 0, steps).value ?? 0) -
          (sequencerValue(swung, 0, steps).value ?? 0),
      ) > 1e-6,
  );
  assert.ok(differs);
});
