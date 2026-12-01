import test from "node:test";
import assert from "node:assert/strict";
import { PlaybackSessionState } from "../web/src/playbackSessionState.ts";

test("playback is single-flight and late responses cannot unlock a disposed session", async () => {
  let finish!: () => void;
  let calls = 0;
  let signal!: AbortSignal;
  const gates: boolean[] = [];
  const session = new PlaybackSessionState(
    async (_, s) => {
      calls++;
      signal = s;
      await new Promise<void>((resolve) => {
        finish = resolve;
      });
    },
    () => {},
    (value) => gates.push(value),
  );
  const first = session.change();
  await session.change();
  assert.equal(calls, 1);
  assert.equal(session.state.busy, true);
  session.dispose();
  assert.equal(signal.aborted, true);
  finish();
  await first;
  assert.deepEqual(gates, [false]);
});

test("network failures are visible and never enable playback", async () => {
  const gates: boolean[] = [];
  const session = new PlaybackSessionState(
    async () => {
      throw Error("Offline");
    },
    () => {},
    (value) => gates.push(value),
  );
  await session.change();
  assert.deepEqual(session.state, {
    enabled: false,
    busy: false,
    error: "Offline",
  });
  assert.deepEqual(gates, [false]);
  session.dispose();
});

test("public consent is explicit, expires, and locks immediately on revoke failure", async () => {
  let fail = false;
  const gates: boolean[] = [];
  const session = new PlaybackSessionState(
    async () => {
      if (fail) throw Error("Offline");
    },
    () => {},
    (value) => gates.push(value),
    10,
  );
  assert.equal(session.state.enabled, false);
  await session.change();
  assert.equal(session.state.enabled, true);
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(session.state.enabled, false);
  await session.change();
  fail = true;
  const locking = session.change();
  assert.equal(session.state.enabled, false);
  await locking;
  assert.equal(session.state.error, "Offline");
  session.dispose();
});
