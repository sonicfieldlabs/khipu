import { test } from "node:test";
import assert from "node:assert/strict";
import { readWindow, withWindowRoute } from "../web/src/windowMode.ts";
import { emptyModulation } from "../web/src/modulation.ts";
test("range control adds one visible route and can restore fixed mode", () => {
  const range = { mode: "range" as const, minimum: 12, maximum: 18, seed: 17 };
  const rack = withWindowRoute(range, emptyModulation());
  assert.equal(rack.routes[0].destination, "listening.seconds");
  assert.deepEqual(withWindowRoute(range, rack), rack);
  assert.equal(
    withWindowRoute({ ...range, mode: "fixed" }, rack).routes.length,
    0,
  );
  assert.deepEqual(readWindow(range), range);
  assert.equal(readWindow({ ...range, maximum: 70 }), undefined);
  assert.equal(readWindow({ ...range, seed: 1.5 }), undefined);
});
