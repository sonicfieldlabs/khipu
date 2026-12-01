import assert from "node:assert/strict";
import { test } from "node:test";
import { liveStatus } from "../web/src/StationPage.tsx";
import type { StationEvent } from "../web/src/station/contracts/types.ts";
import type { LiveState } from "../web/src/station/sources/live.ts";
import { reduceEvents } from "../web/src/station/store/reduce.ts";

const now = Date.parse("2026-09-23T12:00:00Z");
const base: LiveState = {
  connection: "following",
  detail: "",
  hello: {
    projector: {
      state: "running",
      last_tick: "2026-09-23T11:59:58Z",
      last_error: null,
      owner_reads: "ok",
    },
  } as LiveState["hello"],
  events: [],
  epoch: "e",
  offset: 0,
  checkedAt: "2026-09-23T11:59:58Z",
};
const event = (
  id: string,
  kind: string,
  at: string,
  facts: Record<string, string> = {},
): StationEvent => ({
  contract: "telar/station-event/v1",
  id,
  family: kind.startsWith("transport") ? "transport" : "signal",
  kind,
  subject: { owner: "telar", kind: "run", id: "run-1" },
  basis: "observed_live",
  observed_at: at,
  order_at: at,
  actor: { role: "listener", lane: "listener-1" },
  refs: { run: "run-1" },
  facts,
  evidence: { store: "s", locator: "l" },
});

test("LIVE is lit only while something is running now and transport is not stopped", () => {
  const running = reduceEvents([
    event(
      "ev_000000000000000000000001",
      "run.admitted",
      "2026-09-23T11:59:30Z",
      { source_kind: "radio" },
    ),
  ]);
  assert.equal(liveStatus(base, running, now).mark, "LIVE");
  assert.equal(liveStatus(base, running, now).lit, true);
  const stopped = reduceEvents([
    ...running.events,
    event(
      "ev_000000000000000000000002",
      "transport.mode",
      "2026-09-23T11:59:40Z",
      { mode: "stopped" },
    ),
  ]);
  assert.equal(liveStatus(base, stopped, now).mark, "CONNECTED");
  const stale = reduceEvents([
    event(
      "ev_000000000000000000000003",
      "run.admitted",
      "2026-09-23T10:00:00Z",
      { source_kind: "radio" },
    ),
  ]);
  assert.equal(liveStatus(base, stale, now).mark, "CONNECTED");
  assert.equal(liveStatus(base, reduceEvents([]), now).lit, false);
});

test("connection problems name themselves", () => {
  const empty = reduceEvents([]);
  assert.equal(
    liveStatus(
      { ...base, connection: "offline", detail: "Khipu is not reachable." },
      empty,
      now,
    ).mark,
    "OFFLINE",
  );
  assert.equal(
    liveStatus(
      { ...base, connection: "refused", detail: "Khipu is not sharing" },
      empty,
      now,
    ).mark,
    "NOT SHARING",
  );
});

test("a started Swarm is live before its first run is admitted", () => {
  const swarmProgram = (id: string, n: string): StationEvent => ({
    ...event(id, "program.started", "2026-09-23T11:59:50Z", {
      program_kind: "chain",
    }),
    family: "program",
    subject: { owner: "telar", kind: "chain", id: `agent-${n}` },
    refs: { program: `agent-${n}`, swarm: "swarm-1" },
    clock: { kind: "execution", at: "2026-09-23T11:59:50Z" },
  });
  const state = reduceEvents([
    swarmProgram("ev_000000000000000000000011", "1"),
    swarmProgram("ev_000000000000000000000012", "2"),
  ]);
  const status = liveStatus(base, state, now);
  assert.equal(status.mark, "LIVE");
  assert.match(status.detail, /Swarm · 2 agents/);
  const old = reduceEvents([
    {
      ...swarmProgram("ev_000000000000000000000013", "3"),
      clock: { kind: "execution", at: "2026-09-22T01:00:00Z" },
      order_at: "2026-09-22T01:00:00Z",
    },
  ]);
  assert.equal(liveStatus(base, old, now).mark, "CONNECTED");
});

test("reachable is not live when projection health or freshness is missing", () => {
  const state = reduceEvents([
    event(
      "ev_000000000000000000000001",
      "run.admitted",
      "2026-09-23T11:59:30Z",
    ),
  ]);
  assert.equal(liveStatus({ ...base, hello: null }, state, now).mark, "STALE");
  assert.equal(liveStatus(base, state, now + 60_000).mark, "STALE");
  for (const [patch, expected] of [
    [{ state: "failed" }, "DEGRADED"],
    [{ owner_reads: "owner down" }, "DEGRADED"],
    [{ state: "paused: sharing is off" }, "PAUSED"],
    [{ last_tick: "2026-09-23T10:00:00Z" }, "STALE"],
  ] as const) {
    const hello = {
      ...base.hello!,
      projector: { ...base.hello!.projector, ...patch },
    };
    assert.equal(liveStatus({ ...base, hello }, state, now).mark, expected);
  }
});
