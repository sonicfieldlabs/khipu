import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import { compose } from "../web/src/station/replay/composition.ts";

test("the composition counts agree with Khipu's timeline counts", () => {
  const timeline = validateTimeline(
    JSON.parse(
      readFileSync(
        "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
        "utf-8",
      ),
    ),
  );
  const value = compose(timeline.events);
  assert.equal(value.counts.runs, timeline.counts.runs);
  assert.equal(value.counts.records, timeline.counts.records);
  assert.equal(value.counts.renders, timeline.counts.sounds);
  assert.equal(value.counts.failures, timeline.counts.failures);
  assert.equal(value.counts.reuses, 1);
  assert.deepEqual(value.sources, [
    ["library", 2],
    ["radio", 1],
  ]);
  assert.ok(
    value.deployments.some(
      (d) => d.role === "route" && d.model === "MOSS-Audio-4B-Instruct",
    ),
  );
  assert.deepEqual(value.modulation, [["source.seconds", 1]]);
  assert.equal(value.programs.length, 2);
});
