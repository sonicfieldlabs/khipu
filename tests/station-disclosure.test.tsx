import React from "react";
import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import {
  ContentStore,
  useContent,
  type ContentRef,
} from "../web/src/station/content/content.ts";
import { gate, type AudioBackend } from "../web/src/station/audio/playback.ts";
import { Player, player } from "../web/src/station/audio/player.ts";
import { bounded, type Hello } from "../web/src/station/sources/khipu.ts";
import { DisclosureSession } from "../web/src/station/sources/disclosure.ts";
import { LiveFeed } from "../web/src/station/sources/live.ts";

Object.assign(globalThis, { React });

const ref = { kind: "record_summary", id: "akm_one" };
const answer = (text = "CANARY", state = "shared") =>
  new Response(
    JSON.stringify({
      contract: "telar/station-content/v1",
      audience: "local",
      items: [{ ref, state, ...(state === "shared" ? { text } : {}) }],
    }),
  );
const settle = async () => {
  for (let i = 0; i < 60; i++) await Promise.resolve();
};
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const hello = (revision = 1) =>
  ({
    contract: "telar/station-hello/v1",
    server_time: "2026-09-24T00:00:00Z",
    producer: { system: "Khipu", version: "0.4.0" },
    events: 0,
    high_water_offset: 0,
    projector: { state: "running" },
    epoch: "one",
    settings_revision: revision,
    workspace: { id: "w", slug: "testing", name: "Testing", generation: "g" },
    sharing: {
      audience: "local",
      audio: { generated: true },
      content: { record_summaries: true },
      streams: {},
    },
  }) as unknown as Hello;
function Text({
  store,
  refs = [ref],
}: {
  store: ContentStore;
  refs?: ContentRef[];
}) {
  useContent(store, refs);
  return <p>{store.get(ref)?.text ?? "Unavailable"}</p>;
}

function dom() {
  const window = new JSDOM('<div id="root"></div>', { url: "http://station" })
    .window;
  Object.assign(globalThis, {
    window,
    document: window.document,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  return window;
}

test("mounted content retires revoked text, retries an outage, and rejects late old responses", async () => {
  const window = dom();
  let response = () => Promise.resolve(answer());
  const store = new ContentStore(() => response());
  const root = createRoot(window.document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(<Text store={store} />);
    });
    await act(async () => {
      await store.flush();
    });
    assert.match(window.document.body.textContent!, /CANARY/);
    response = () => Promise.resolve(answer("", "withheld"));
    await act(async () => {
      store.refresh();
      await store.flush();
    });
    assert.doesNotMatch(window.document.body.textContent!, /CANARY/);
    response = () => Promise.resolve(new Response("{}", { status: 502 }));
    await act(async () => {
      store.refresh();
      await store.flush();
    });
    assert.equal(store.get(ref)?.state, "unavailable");
    response = () => Promise.resolve(answer("RESTORED"));
    await act(async () => {
      store.refresh();
      await store.flush();
    });
    assert.match(window.document.body.textContent!, /RESTORED/);
    let finish!: (response: Response) => void;
    response = () =>
      new Promise((resolve) => {
        finish = resolve;
      });
    store.refresh();
    const pending = store.flush();
    await act(async () => {
      store.invalidate(true);
      finish(answer("LATE_CANARY"));
      await pending;
    });
    assert.doesNotMatch(window.document.body.textContent!, /CANARY|RESTORED/);
  } finally {
    await act(async () => root.unmount());
    store.invalidate(true);
    window.close();
  }
});

test("a stalled refresh cannot extend a visible content lease", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const store = new ContentStore(async () => answer());
  store.want([ref]);
  await store.flush();
  assert.equal(store.get(ref)?.text, "CANARY");
  t.mock.timers.tick(5001);
  assert.equal(store.get(ref), undefined);
  store.invalidate(true);
});

test("session identity changes and refusal discard content, while offline copies remain frozen", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const store = new ContentStore();
  let value: Response = new Response(JSON.stringify(hello()));
  const session = new DisclosureSession(store, async () => value);
  session.start();
  await settle();
  assert.equal(session.hello?.epoch, "one");
  for (const changed of [
    hello(2),
    { ...hello(2), epoch: "two" },
    { ...hello(2), workspace: { ...hello(2).workspace!, generation: "new" } },
  ]) {
    store.prime(ref, { state: "shared", text: "CANARY" });
    value = new Response(JSON.stringify(changed));
    t.mock.timers.tick(2000);
    await settle();
    assert.equal(store.get(ref), undefined);
    assert.deepEqual(session.hello, changed);
  }
  store.prime(ref, { state: "shared", text: "CANARY" });
  value = new Response("{}", { status: 403 });
  t.mock.timers.tick(2000);
  await settle();
  assert.equal(store.get(ref), undefined);
  assert.equal(session.hello, null);
  session.stop();
  const offline = new ContentStore(undefined, "fixed package");
  offline.prime(ref, { state: "shared", text: "PACKAGE" });
  offline.invalidate(true);
  assert.equal(offline.get(ref)?.text, "PACKAGE");
});

class FakeAudio extends EventTarget {
  paused = true;
  src = "";
  preload = "";
  volume = 1;
  currentTime = 0;
  duration = 1;
  play() {
    this.paused = false;
    this.dispatchEvent(new Event("play"));
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
    this.dispatchEvent(new Event("pause"));
  }
  removeAttribute() {
    this.src = "";
  }
}

test("audio revalidates resume, releases URLs on revoke, and ignores late loading bytes", async (t) => {
  Object.assign(globalThis, { Audio: FakeAudio });
  const created: string[] = [],
    revoked: string[] = [];
  t.mock.method(URL, "createObjectURL", () => {
    const url = `blob:${created.length}`;
    created.push(url);
    return url;
  });
  t.mock.method(URL, "revokeObjectURL", (url: string) => revoked.push(url));
  gate.set(true);
  const p = new Player();
  let allowed = true,
    calls = 0;
  const backend: AudioBackend = {
    id: "khipu",
    peaks: async () => ({ state: "unavailable" }),
    audio: async () => {
      calls++;
      if (!allowed) throw new Error("Revoked");
      return new Blob(["audio"]);
    },
    authorize: async () => ({ authorized: allowed }),
  };
  try {
    await p.toggle("sound", backend);
    assert.equal(p.state.status, "playing");
    await p.toggle("sound", backend);
    assert.equal(p.state.status, "paused");
    allowed = false;
    await p.toggle("sound", backend);
    assert.equal(calls, 2);
    assert.equal(p.state.status, "error");
    assert.deepEqual(revoked, created);
    let finish!: (blob: Blob) => void;
    backend.audio = () =>
      new Promise((resolve) => {
        finish = resolve;
      });
    const loading = p.toggle("sound", backend);
    p.invalidateLive();
    finish(new Blob(["late"]));
    await loading;
    assert.equal(p.state.status, "idle");
    assert.equal(created.length, 1);
  } finally {
    p.stop();
    gate.set(false);
  }
});

test("playing and paused research samples expire at their own deadline", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: Date.now() });
  Object.assign(globalThis, { Audio: FakeAudio });
  gate.set(true);
  const p = new Player();
  const backend: AudioBackend = {
    id: "khipu",
    audio: async () => new Blob(["audio"]),
    peaks: async () => ({ state: "unavailable" }),
    authorize: async () => ({
      authorized: true,
      expires_at: new Date(Date.now() + 100).toISOString(),
    }),
  };
  try {
    for (const paused of [false, true]) {
      await p.toggle("sample", backend);
      if (paused) await p.toggle("sample", backend);
      t.mock.timers.tick(101);
      // Expiry releases the media and says why, rather than stopping silently (V03).
      assert.equal(p.state.status, "error");
      assert.equal(p.state.alias, undefined);
      assert.equal(p.state.failed, "sample");
      assert.match(p.state.error!, /expired/);
    }
  } finally {
    p.stop();
    gate.set(false);
  }
});

test("chunked overflow and stalled readers are cancelled before full buffering", async () => {
  let cancelled = false;
  const stream = new ReadableStream<Uint8Array>({
    pull(controller) {
      controller.enqueue(new Uint8Array(6));
    },
    cancel() {
      cancelled = true;
    },
  });
  await assert.rejects(bounded(new Response(stream), 10), /too large/);
  assert.equal(cancelled, true);
  cancelled = false;
  const stalled = new ReadableStream<Uint8Array>({
    cancel() {
      cancelled = true;
    },
  });
  const controller = new AbortController();
  const reading = bounded(new Response(stalled), 10, controller.signal);
  controller.abort(new Error("deadline"));
  await assert.rejects(reading, /deadline/);
  assert.equal(cancelled, true);
  cancelled = false;
  const oversized = new Response(
    new ReadableStream({
      cancel() {
        cancelled = true;
      },
    }),
    { headers: { "Content-Length": "11" } },
  );
  await assert.rejects(bounded(oversized, 10), /too large/);
  assert.equal(cancelled, true);
});

test("a refused live connection clears the prior hello and events", async () => {
  const feed = new LiveFeed({
    fetchImpl: async () => new Response("{}", { status: 403 }),
    schedule: () => 0,
    cancel: () => {},
  });
  feed.state.hello = hello();
  feed.state.offset = 40;
  await feed.poll();
  assert.equal(feed.state.hello, null);
  assert.equal(feed.state.events.length, 0);
  assert.equal(feed.state.offset, 0);
  feed.stop();
  player.stop();
  await tick();
});

test("mounted log and memory cards hide a withheld cached quote while retaining its ordinal", async () => {
  const { readFileSync } = await import("node:fs");
  const { StationView, viewOfTimeline, syntheticStatus } =
    await import("../web/src/StationPage.tsx");
  const { validateTimeline } =
    await import("../web/src/station/contracts/validate.ts");
  const timeline = validateTimeline(
    JSON.parse(
      readFileSync(
        "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
        "utf-8",
      ),
    ),
  );
  const view = viewOfTimeline(timeline, "replay", "Test", false);
  const record = view.events.find(
    (event) => event.kind === "memory.record_retained",
  )!;
  const account = view.events.find(
    (event) =>
      event.kind === "listening.account_retained" &&
      event.refs?.record === record.subject.id,
  );
  const window = dom();
  const store = new ContentStore(undefined, "test package");
  store.prime(record.content_ref!, {
    state: "shared",
    text: "WITHHELD_QUOTE_CANARY",
  });
  if (account?.content_ref)
    store.prime(account.content_ref, {
      state: "shared",
      text: "WITHHELD_QUOTE_CANARY",
    });
  const root = createRoot(window.document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(
        <StationView
          view={view}
          cursor={view.events.length - 1}
          status={syntheticStatus()}
          content={store}
        />,
      );
    });
    assert.match(window.document.body.textContent!, /WITHHELD_QUOTE_CANARY/);
    const withheld = {
      ...record,
      id: "ev_" + "a".repeat(24),
      kind: "memory.record_withheld",
      content_ref: undefined,
    };
    const changed = { ...view, events: [...view.events, withheld] };
    await act(async () => {
      root.render(
        <StationView
          view={changed}
          cursor={changed.events.length - 1}
          status={syntheticStatus()}
          content={store}
        />,
      );
    });
    assert.doesNotMatch(
      window.document.body.textContent!,
      /WITHHELD_QUOTE_CANARY/,
    );
    assert.match(
      window.document.body.textContent!,
      /Withheld under current policy/,
    );
    assert.ok(
      window.document.querySelector(".withheld-card .record-number") ||
        window.document
          .querySelector(".withheld-card")
          ?.textContent?.includes("#"),
    );
  } finally {
    await act(async () => root.unmount());
    window.close();
  }
});

test("StrictMode stop/start ignores the former connection's late failure", async () => {
  let rejectOld!: (error: Error) => void;
  let calls = 0;
  const store = new ContentStore();
  const session = new DisclosureSession(store, () => {
    calls++;
    return calls === 1
      ? new Promise<Response>((_, reject) => {
          rejectOld = reject;
        })
      : Promise.resolve(new Response(JSON.stringify(hello(2))));
  });
  session.start();
  session.stop();
  session.start();
  await settle();
  assert.equal(session.hello?.settings_revision, 2);
  rejectOld(new Error("Old aborted request"));
  await settle();
  assert.equal(session.hello?.settings_revision, 2);
  session.stop();
});
