import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { LiveFeed } from "../web/src/station/sources/live.ts";

const events = JSON.parse(
  readFileSync(
    "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
    "utf-8",
  ),
).events;

/** A fake Khipu journal at its Station routes. */
function khipu() {
  const journal = {
    epoch: "e1",
    events: events.slice(0, 30) as unknown[],
    status: 200,
  };
  const calls: string[] = [];
  const respond = (status: number, body: unknown) =>
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    });
  const fetchImpl = async (url: string) => {
    calls.push(url);
    if (journal.status !== 200)
      return respond(journal.status, {
        detail: "Khipu is not sharing with the Listening Station",
      });
    const path = new URL(url, "http://station").pathname;
    const query = new URL(url, "http://station").searchParams;
    if (path === "/api/station/v1/hello")
      return respond(200, {
        contract: "telar/station-hello/v1",
        epoch: journal.epoch,
        high_water_offset: journal.events.length,
        events: journal.events.length,
        sharing: {
          audience: "local",
          streams: {},
          content: {},
          audio: { generated: false, input_excerpts: false },
        },
        projector: { state: "running" },
        workspace: { id: "ws", slug: "testing", name: "Testing" },
        server_time: "2026-09-24T00:00:00Z",
        producer: { system: "Khipu", version: "0.4.0" },
      });
    if (path === "/api/station/v1/feed") {
      if (query.get("epoch") && query.get("epoch") !== journal.epoch)
        return respond(409, { detail: "reset" });
      const after = Number(query.get("after"));
      const page = journal.events.slice(after, after + 20);
      return respond(200, {
        epoch: journal.epoch,
        after,
        offset: after + page.length,
        high_water_offset: journal.events.length,
        has_more: after + page.length < journal.events.length,
        events: page,
      });
    }
    return respond(404, { detail: "no" });
  };
  return { journal, calls, fetchImpl };
}

const manual = (fetchImpl: typeof fetch) =>
  new LiveFeed({
    fetchImpl,
    schedule: () => 0,
    cancel: () => {},
    visible: () => true,
    now: () => Date.parse("2026-09-23T12:00:00Z"),
  });

test("the live feed reads the whole journal in pages, then only what is new", async () => {
  const fake = khipu();
  const feed = manual(fake.fetchImpl as typeof fetch);
  await feed.poll();
  assert.equal(feed.state.connection, "following");
  assert.equal(feed.state.events.length, 30);
  assert.equal(fake.calls.filter((c) => c.includes("/feed")).length, 2);
  fake.journal.events = events.slice(0, 45);
  await feed.poll();
  assert.equal(feed.state.events.length, 45);
  assert.deepEqual(
    feed.state.events.map((e) => e.id),
    events.slice(0, 45).map((e: { id: string }) => e.id),
  );
});

test("a reset journal is read again from nothing", async () => {
  const fake = khipu();
  const feed = manual(fake.fetchImpl as typeof fetch);
  await feed.poll();
  fake.journal.epoch = "e2";
  fake.journal.events = events.slice(0, 5);
  await feed.poll();
  assert.equal(feed.state.epoch, "e2");
  assert.equal(feed.state.events.length, 5);
});

test("refusal and outage are states, not empty screens", async () => {
  const fake = khipu();
  const feed = manual(fake.fetchImpl as typeof fetch);
  fake.journal.status = 403;
  await feed.poll();
  assert.equal(feed.state.connection, "refused");
  assert.match(feed.state.detail, /not sharing/i);
  const down = manual((async () => {
    throw new TypeError("fetch failed");
  }) as unknown as typeof fetch);
  await down.poll();
  assert.equal(down.state.connection, "offline");
});

test("a hidden page does not poll", async () => {
  const fake = khipu();
  const feed = new LiveFeed({
    fetchImpl: fake.fetchImpl as typeof fetch,
    schedule: () => 0,
    cancel: () => {},
    visible: () => false,
  });
  await feed.poll();
  assert.equal(fake.calls.length, 0);
});

test("periodic reconciliation replaces old disclosure and removes disabled stream events", async () => {
  const fake = khipu();
  let now = 0;
  const feed = new LiveFeed({
    fetchImpl: fake.fetchImpl,
    now: () => now,
    schedule: () => 0,
    cancel: () => {},
  });
  await feed.poll();
  const id = feed.state.events[0].id;
  fake.journal.events = [
    { ...events[0], status: "withheld", facts: undefined },
  ];
  now = 6000;
  await feed.poll();
  assert.equal(feed.state.events.length, 1);
  assert.equal(feed.state.events[0].id, id);
  assert.equal(feed.state.events[0].status, "withheld");
  fake.journal.events = events.slice(0, 30);
  now = 12000;
  await feed.poll();
  assert.equal(feed.state.events.length, 30);
  assert.equal(JSON.stringify(feed.state.events[0]), JSON.stringify(events[0]));
});

test("a sharing revision reconciles immediately even before the periodic refresh", async () => {
  const fake = khipu();
  let revision = 1;
  const fetchImpl = async (url: string) => {
    const response = await fake.fetchImpl(url);
    const value = await response.json();
    value.settings_revision = revision;
    return new Response(JSON.stringify(value), { status: response.status });
  };
  const feed = manual(fetchImpl as typeof fetch);
  await feed.poll();
  fake.journal.events = events.slice(0, 2);
  revision++;
  await feed.poll();
  assert.equal(feed.state.events.length, 2);
  assert.equal(feed.state.offset, 2);
});
