import test from "node:test";
import assert from "node:assert/strict";
import { initial, selectGenerator } from "../web/src/khipuSettings.ts";
test("changing generators preserves previous Stable Audio controls", () => {
  const old = {
    ...initial,
    duration: 100,
    generation_steps: 24,
    generation_guidance: 3,
    generation_negative: "harsh noise",
  };
  const ace = selectGenerator(old, "ace-turbo");
  assert.equal(ace.duration, 30);
  const back = selectGenerator({ ...ace, duration: 15 }, "sm-sfx");
  assert.equal(back.duration, 100);
  assert.equal(back.generation_steps, 24);
  assert.equal(back.generation_guidance, 3);
  assert.equal(back.generation_negative, "harsh noise");
  assert.equal(selectGenerator(back, "ace-turbo").duration, 15);
});
