/**
 * V01: connected History took one timeline snapshot and never revisited it, so a change of
 * sharing settings, identity or owner permission left the old graph, memories and events on
 * screen until a manual refresh. These tests drive the History timeline source with a controlled
 * clock, then mount History and repeat the verification audit's probe.
 */
import "./station-dom-first.ts";
import React from "react";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Timeline } from "../web/src/station/contracts/types.ts";
import {
  disclosureIdentity,
  HistoryTimeline,
} from "../web/src/station/sources/history.ts";

Object.assign(globalThis, { React });

const settle = async () => {
  for (let i = 0; i < 20; i++) await Promise.resolve();
};
const timeline = (key: string, ids: string[]) =>
  ({
    contract: "telar/station-timeline/v1",
    session: { key, kind: key.split(":")[0], id: key.split(":")[1] },
    events: ids.map((id) => ({ id })),
  }) as unknown as Timeline;

function harness() {
  let now = 0;
  let next = 1;
  const timers: { at: number; id: number; run: () => void }[] = [];
  const requests: {
    key: string;
    signal: AbortSignal;
    resolve: (t: Timeline) => void;
    reject: (e: Error) => void;
  }[] = [];
  const source = new HistoryTimeline({
    load: (key, signal) =>
      new Promise<Timeline>((resolve, reject) =>
        requests.push({ key, signal, resolve, reject }),
      ),
    now: () => now,
    schedule: (run, ms) => {
      const id = next++;
      timers.push({ at: now + ms, id, run });
      return id as unknown as ReturnType<typeof setTimeout>;
    },
    cancel: (id) => {
      const index = timers.findIndex(
        (timer) => timer.id === (id as unknown as number),
      );
      if (index >= 0) timers.splice(index, 1);
    },
  });
  const advance = async (ms: number) => {
    const until = now + ms;
    for (;;) {
      timers.sort((a, b) => a.at - b.at);
      const due = timers[0];
      if (!due || due.at > until) break;
      timers.shift();
      now = due.at;
      due.run();
      await settle();
    }
    now = until;
  };
  const answer = async (index: number, value: Timeline) => {
    requests[index].resolve(value);
    await settle();
  };
  const ids = () =>
    source.state.timeline?.events.map((event) => event.id) ?? null;
  return { source, requests, advance, answer, ids };
}

test("a timeline is read only under a current hello", async () => {
  const h = harness();
  h.source.select("swarm:s");
  assert.equal(h.source.state.status, "paused");
  assert.equal(h.requests.length, 0);
  h.source.setIdentity("one");
  assert.equal(h.requests.length, 1);
  await h.answer(0, timeline("swarm:s", ["a", "b"]));
  assert.deepEqual(h.ids(), ["a", "b"]);
});

test("a change of sharing clears the timeline at once, and a late answer to the old read is discarded", async () => {
  const h = harness();
  h.source.select("swarm:s");
  h.source.setIdentity("revision-1");
  await h.answer(0, timeline("swarm:s", ["a", "b", "c"]));
  h.source.setIdentity("revision-2");
  assert.equal(
    h.ids(),
    null,
    "nothing read under the old settings stays on screen",
  );
  assert.equal(h.source.state.status, "rechecking");
  assert.equal(
    h.requests[0].signal.aborted,
    false,
    "the completed read was not the one aborted",
  );
  h.source.setIdentity("revision-3");
  assert.equal(h.requests[1].signal.aborted, true);
  await h.answer(1, timeline("swarm:s", ["LATE"]));
  assert.equal(h.ids(), null);
  await h.answer(2, timeline("swarm:s", ["a"]));
  assert.deepEqual(h.ids(), ["a"]);
});

test("a periodic read replaces the timeline when an owner withdraws permission without any journal event", async () => {
  const h = harness();
  h.source.select("loop:l");
  h.source.setIdentity("one");
  await h.answer(0, timeline("loop:l", ["a", "decision", "b"]));
  await h.advance(10_000);
  assert.equal(h.requests.length, 2);
  assert.deepEqual(
    h.ids(),
    ["a", "decision", "b"],
    "the old view stays while its lease holds",
  );
  await h.answer(1, timeline("loop:l", ["a", "b"]));
  assert.deepEqual(h.ids(), ["a", "b"]);
});

test("a stalled refresh cannot keep a timeline past its lease", async () => {
  const h = harness();
  h.source.select("loop:l");
  h.source.setIdentity("one");
  await h.answer(0, timeline("loop:l", ["a"]));
  await h.advance(29_999);
  assert.deepEqual(h.ids(), ["a"]);
  await h.advance(1);
  assert.equal(h.ids(), null);
  assert.equal(h.source.state.status, "rechecking");
  await h.answer(1, timeline("loop:l", ["a"]));
  assert.deepEqual(h.ids(), ["a"]);
});

test("losing disclosure (a hidden page, an unreachable Khipu) clears and pauses; it is read again on return", async () => {
  const h = harness();
  h.source.select("run:r");
  h.source.setIdentity("one");
  await h.answer(0, timeline("run:r", ["a"]));
  await h.advance(10_000);
  h.source.setIdentity(null);
  assert.equal(h.ids(), null);
  assert.equal(h.source.state.status, "paused");
  assert.equal(h.requests[1].signal.aborted, true);
  await h.advance(60_000);
  assert.equal(h.requests.length, 2, "nothing is read while paused");
  h.source.setIdentity("one");
  assert.equal(h.requests.length, 3);
  await h.answer(2, timeline("run:r", ["a"]));
  assert.deepEqual(h.ids(), ["a"]);
});

test("a failed read is shown as an error, clears the view, and is tried again", async () => {
  const h = harness();
  h.source.select("run:r");
  h.source.setIdentity("one");
  h.requests[0].reject(new Error("Retained routing evidence is withheld"));
  await h.advance(0);
  assert.equal(h.source.state.status, "error");
  assert.match(h.source.state.error, /withheld/);
  await h.advance(10_000);
  assert.equal(h.requests.length, 2);
  await h.answer(1, timeline("run:r", ["a"]));
  assert.equal(h.source.state.status, "ready");
});

test("an answer for another session is refused", async () => {
  const h = harness();
  h.source.select("run:r");
  h.source.setIdentity("one");
  await h.answer(0, timeline("run:other", ["CANARY"]));
  assert.equal(h.ids(), null);
  assert.equal(h.source.state.status, "error");
});

test("identity covers workspace, generation, epoch, sharing revision and settings", () => {
  const base = {
    workspace: { id: "w", generation: "g" },
    epoch: "e",
    settings_revision: 1,
    sharing: { streams: { memory: true } },
  };
  const of = (patch: Record<string, unknown>) =>
    disclosureIdentity({ ...base, ...patch } as never);
  const reference = of({});
  for (const patch of [
    { workspace: { id: "x", generation: "g" } },
    { workspace: { id: "w", generation: "h" } },
    { epoch: "f" },
    { settings_revision: 2 },
    { sharing: { streams: { memory: false } } },
  ])
    assert.notEqual(of(patch), reference);
  assert.equal(disclosureIdentity(null), null);
});

// ── mounted: the verification audit's probe ─────────────────────────────────────────────────

const swarm = JSON.parse(
  readFileSync(
    "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
    "utf8",
  ),
);
const sessions = JSON.parse(
  readFileSync(
    "docs/contracts/station/fixtures/sessions.synthetic.json",
    "utf8",
  ),
);
const helloBody = (revision: number, streams: Record<string, boolean>) => ({
  contract: "telar/station-hello/v1",
  server_time: "2026-09-24T00:00:00Z",
  producer: { system: "Khipu", version: "0.4.0" },
  events: 0,
  high_water_offset: 0,
  projector: { state: "running" },
  epoch: "e",
  settings_revision: revision,
  workspace: { id: "w", slug: "testing", name: "Testing", generation: "g" },
  sharing: { audience: "local", streams, content: {}, audio: {} },
});
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

test("mounted History removes disclosed memories and graph when sharing changes, without a manual refresh", async () => {
  const window = new JSDOM('<div id="root"></div>', {
    url: `http://station/?mode=replay&session=${encodeURIComponent(swarm.session.key)}`,
  }).window;
  const original = globalThis.fetch;
  Object.assign(globalThis, {
    window,
    document: window.document,
    location: window.location,
    history: window.history,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  let revision = 1;
  const timelineRequests: number[] = [];
  globalThis.fetch = (async (input: string) => {
    const url = String(input);
    const json = (body: unknown) => new Response(JSON.stringify(body));
    if (url.includes("/hello"))
      return json(
        helloBody(
          revision,
          revision === 1
            ? { memory: true, graph: true }
            : { memory: false, graph: false },
        ),
      );
    if (url.includes("/timeline")) {
      timelineRequests.push(revision);
      return json(
        revision === 1
          ? swarm
          : {
              ...swarm,
              events: swarm.events.filter(
                (event: { family: string }) =>
                  !["memory", "graph"].includes(event.family),
              ),
            },
      );
    }
    if (url.includes("/sessions")) return json(sessions);
    if (url.includes("/content"))
      return json({
        contract: "telar/station-content/v1",
        audience: "local",
        items: [],
      });
    return new Response("{}", { status: 404 });
  }) as typeof fetch;
  const { default: App } = await import("../web/src/StationPage.tsx");
  const root = createRoot(window.document.getElementById("root")!);
  const circles = () =>
    window.document.querySelectorAll(".panel.map svg circle").length;
  const cards = () => window.document.querySelectorAll(".panel li.card").length;
  try {
    await act(async () => {
      root.render(
        <React.StrictMode>
          <App />
        </React.StrictMode>,
      );
      await wait(300);
    });
    assert.equal(
      timelineRequests.length,
      1,
      window.document.body.textContent!.slice(0, 400),
    );
    const before = { circles: circles(), cards: cards() };
    assert.ok(
      before.circles > 0 && before.cards > 0,
      `the synthetic Swarm shows memories and a graph (${JSON.stringify(before)})`,
    );
    revision = 2;
    await act(async () => {
      await wait(2600);
    });
    assert.ok(
      timelineRequests.includes(2),
      "the timeline was read again under the new sharing revision",
    );
    assert.equal(cards(), 0);
    assert.equal(circles(), 0);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
    window.close();
  }
});

test("mounted History keeps the scrub position on the same event when a re-read drops an earlier one", async () => {
  const window = new JSDOM('<div id="root"></div>', {
    url: `http://station/?mode=replay&session=${encodeURIComponent(swarm.session.key)}`,
  }).window;
  const original = globalThis.fetch;
  Object.assign(globalThis, {
    window,
    document: window.document,
    location: window.location,
    history: window.history,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  let revision = 1;
  const dropped = swarm.events[10].id;
  globalThis.fetch = (async (input: string) => {
    const url = String(input);
    const json = (body: unknown) => new Response(JSON.stringify(body));
    if (url.includes("/hello")) return json(helloBody(revision, {}));
    if (url.includes("/timeline")) {
      if (revision === 1) return json(swarm);
      const events = swarm.events
        .filter((event: { id: string }) => event.id !== dropped)
        .map((event: object, index: number) => ({ ...event, position: index }));
      return json({ ...swarm, events });
    }
    if (url.includes("/sessions")) return json(sessions);
    if (url.includes("/content"))
      return json({
        contract: "telar/station-content/v1",
        audience: "local",
        items: [],
      });
    return new Response("{}", { status: 404 });
  }) as typeof fetch;
  const { default: App } = await import("../web/src/StationPage.tsx");
  const root = createRoot(window.document.getElementById("root")!);
  const position = () =>
    window.document.querySelector(".transport .position")?.textContent ?? "";
  try {
    await act(async () => {
      root.render(
        <React.StrictMode>
          <App />
        </React.StrictMode>,
      );
      await wait(300);
    });
    assert.match(position(), /^97 \/ 97/);
    const scrub = window.document.querySelector<HTMLInputElement>(
      '.transport input[type="range"]',
    )!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )!.set!.call(scrub, "49");
      scrub.dispatchEvent(new window.Event("input", { bubbles: true }));
      scrub.dispatchEvent(new window.Event("change", { bubbles: true }));
      await wait(10);
    });
    assert.match(position(), /^50 \/ 97/);
    revision = 2;
    await act(async () => {
      await wait(2600);
    });
    assert.match(
      position(),
      /^49 \/ 96/,
      "the same event, one place earlier because an earlier one was withdrawn",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
    window.close();
  }
});

test("stop/start discards old reads and requires renewed disclosure", async () => {
  const h = harness();
  h.source.select("run:r");
  h.source.setIdentity("old");
  h.source.stop();
  assert.equal(h.requests[0].signal.aborted, true);
  h.source.start();
  h.source.retry();
  assert.equal(
    h.requests.length,
    1,
    "restart cannot reuse an old disclosure lease",
  );
  h.source.setIdentity("current");
  await h.answer(0, timeline("run:r", ["OLD"]));
  assert.equal(h.ids(), null);
  await h.answer(1, timeline("run:r", ["CURRENT"]));
  assert.deepEqual(h.ids(), ["CURRENT"]);
  h.source.stop();
  assert.equal(h.ids(), null);
  await h.advance(60_000);
  assert.equal(h.requests.length, 2);
});
