import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  ContractError,
  validateEvent,
  validateSessions,
  validateTimeline,
} from "../web/src/station/contracts/validate.ts";

const load = (name: string) =>
  JSON.parse(readFileSync(`docs/contracts/station/fixtures/${name}`, "utf-8"));

test("Khipu's parity fixtures validate", () => {
  assert.equal(
    validateTimeline(load("timeline.swarm.synthetic.json")).events.length,
    97,
  );
  assert.ok(
    validateTimeline(load("timeline.run.synthetic.json")).events.length > 0,
  );
  assert.equal(
    validateSessions(load("sessions.synthetic.json")).sessions.length,
    9,
  );
});

test("unknown contracts and vocabulary are refused", () => {
  const good = load("timeline.swarm.synthetic.json").events[0];
  for (const change of [
    { contract: "telar/station-event/v2" },
    { family: "gossip" },
    { basis: "guessed" },
    { id: "ev_not-hex" },
    { order_basis: "vibes" },
    { clock: { kind: "execution", at: "not a time" } },
    { basis: "observed_live" },
  ])
    assert.throws(
      () => validateEvent({ ...good, ...change }),
      ContractError,
      JSON.stringify(change),
    );
  assert.throws(
    () =>
      validateTimeline({
        ...load("timeline.swarm.synthetic.json"),
        contract: "x",
      }),
    ContractError,
  );
});

test("a timeline with a repeated event id is refused", () => {
  const value = load("timeline.swarm.synthetic.json");
  value.events.push(value.events[0]);
  assert.throws(() => validateTimeline(value), /duplicate event/);
});

test("facts and refs become prototype-free maps", () => {
  const event = validateEvent({
    ...load("timeline.swarm.synthetic.json").events[0],
    facts: { agents: 2 },
  });
  assert.equal(Object.getPrototypeOf(event.facts), null);
  assert.equal((event.facts as Record<string, unknown>).toString, undefined);
});
