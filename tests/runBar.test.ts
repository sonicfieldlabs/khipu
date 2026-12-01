import assert from "node:assert/strict";
import { test } from "node:test";
import { transportTone } from "../web/src/TransportToolbar";

test("the run bar's dot: ink when running, caution when held, failure on error", () => {
  assert.equal(transportTone(null), "unknown");
  assert.equal(transportTone({ admission: "running" }), "ok");
  assert.equal(transportTone({ admission: "stopped" }), "warn");
  assert.equal(transportTone({ admission: "paused" }), "warn");
  assert.equal(
    transportTone({
      admission: "running",
      scheduler_error: "agenda unreadable",
    }),
    "bad",
  );
});
