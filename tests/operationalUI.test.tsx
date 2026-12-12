import "./station-dom-first";
import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { PrivateRead } from "../web/src/privateRead";
import { managePreviews } from "../web/src/mediaPreviews";
import { useAudioLibrary } from "../web/src/AudioLibrary";
import { LineList } from "../web/src/LineList";
import { readNow } from "../web/src/NowPage";
import { OrderControls } from "../web/src/remote/OrderControls";
import type { Arrival } from "../web/src/arrivals";
import { Confirmed, retryHere } from "../web/src/remote/remoteShared";
import { sendArrival } from "../web/src/remote/remoteApi";
import { setWorkspaceContext } from "../web/src/workspaceContext";
import { TransportToolbar } from "../web/src/TransportToolbar";
import { useKhipuFeed } from "../web/src/useKhipuFeed";
import { Reservations } from "../web/src/MonitoringPanel";
import type { PendingTake } from "../web/src/remote/pendingTakes";

const { window } = new JSDOM("<!doctype html><body></body>", {
  url: "https://fixture.test/stack",
  pretendToBeVisual: true,
});
Object.assign(globalThis, {
  React,
  window,
  document: window.document,
  location: window.location,
  Event: window.Event,
  CustomEvent: window.CustomEvent,
  HTMLElement: window.HTMLElement,
  IS_REACT_ACT_ENVIRONMENT: true,
});
const mount = async (node: React.ReactNode) => {
  document.body.innerHTML = '<div id="test"></div>';
  const root = createRoot(document.getElementById("test")!);
  await act(async () => root.render(node));
  return root;
};
const reply = (value: unknown) =>
  new Response(JSON.stringify(value), {
    headers: { "Content-Type": "application/json" },
  });
const body = () => document.body.textContent ?? "";
const click = async (label: string) => {
  const button = [...document.querySelectorAll("button")].find(
    (b) => b.textContent === label,
  );
  assert.ok(button);
  await act(async () => button.click());
};

test("Stack uses one operational snapshot and defers agenda and snapshots until opened", async (t) => {
  const calls: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: string) => {
    calls.push(input);
    return reply({
      transport: {
        mode: "running",
        admission: "running",
        active: 4,
        actions: [],
      },
    });
  });
  function Second() {
    const feed = useKhipuFeed();
    return <p>{feed.data?.transport.mode}</p>;
  }
  const root = await mount(
    <>
      <TransportToolbar
        capture={() => {
          throw new Error("unexpected capture");
        }}
        load={() => {}}
      >
        Ready
      </TransportToolbar>
      <Second />
    </>,
  );
  try {
    assert.match(body(), /running · 4 active/);
    assert.deepEqual(calls, ["/api/owner/monitoring/state"]);
  } finally {
    await act(async () => root.unmount());
  }
});

test("a changed revision invalidates an in-flight snapshot and starts one trailing read", async () => {
  const seen: string[] = [];
  let resolve!: (s: string) => void;
  let reads = 0;
  const reader = new PrivateRead<string>({
    change: (s) => {
      if (s.value) seen.push(s.value);
    },
    load: async () =>
      ++reads === 1
        ? new Promise<string>((done) => {
            resolve = done;
          })
        : "current",
  });
  try {
    const first = reader.refresh();
    await Promise.resolve();
    const changes = Array.from({ length: 12 }, () => reader.revalidate());
    assert.equal(reads, 1);
    resolve("superseded");
    await Promise.all([first, ...changes]);
    assert.equal(reads, 2);
    assert.deepEqual([...new Set(seen)], ["current"]);
  } finally {
    reader.stop();
  }
});

test("a different brief cannot be attached to the current session", async (t) => {
  t.mock.method(globalThis, "fetch", async (path: string) =>
    reply(
      path.endsWith("/line")
        ? { current: { kind: "session", id: "new" }, waiting: [], settled: [] }
        : path.endsWith("/brief")
          ? { session: "old" }
          : { id: "new" },
    ),
  );
  await assert.rejects(
    readNow(new AbortController().signal),
    /session changed/,
  );
  assert.equal(
    (await readNow(new AbortController().signal, false)).brief,
    null,
  );
});

test("a removal expires on a change to the order, even when its ID remains", async () => {
  const view = (state: string) => (
    <LineList
      line={{
        contract: "khipu/listening-line/v1",
        transport: "running",
        current: null,
        waiting: [{ id: "lq_same", state, next: false, kind: "listening" }],
        agenda: [],
        yielded: [],
        settled: [],
        elsewhere: [],
        background: null,
      }}
      onChanged={() => {}}
    />
  );
  const root = await mount(view("waiting"));
  try {
    await click("Remove");
    assert.ok(document.querySelector("dialog"));
    await act(async () => root.render(view("dispatching")));
    assert.equal(document.querySelector("dialog"), null);
    await act(async () => root.render(view("waiting")));
    assert.equal(document.querySelector("dialog"), null);
    await click("Remove");
    await act(async () => {
      window.dispatchEvent(new window.Event("offline"));
    });
    assert.equal(document.querySelector("dialog"), null);
  } finally {
    await act(async () => root.unmount());
  }
});

test("Remote clears its armed action when disconnected or backgrounded", async () => {
  const root = await mount(
    <Confirmed
      label="End"
      confirm="Confirm"
      onConfirm={() => assert.fail("stale command")}
    />,
  );
  try {
    for (const event of ["pagehide", "offline", "khipu-workspace-change"]) {
      await click("End");
      assert.match(body(), /Confirm/);
      await act(async () => {
        window.dispatchEvent(new window.Event(event));
      });
      assert.doesNotMatch(body(), /Confirm/);
    }
  } finally {
    await act(async () => root.unmount());
  }
});

test("a delayed Remote preview cannot queue after leaving Send or changing the window", async (t) => {
  const orders: { dry_run?: boolean }[] = [];
  let resolve!: (value: Response) => void;
  t.mock.method(globalThis, "fetch", async (_: string, init: RequestInit) => {
    orders.push(JSON.parse(String(init.body)));
    return new Promise<Response>((done) => {
      resolve = done;
    });
  });
  const root = await mount(
    <OrderControls
      arrival={{ id: "sample", measured: { duration_seconds: 20 } } as Arrival}
      presets={[{ id: "p", name: "Local", kind: "run" }]}
      device=""
      onPlaced={() => assert.fail("stale order")}
    />,
  );
  try {
    for (const event of ["hashchange", "edit", "offline"]) {
      await click("Listen");
      await act(async () => {
        if (event === "edit")
          document
            .querySelectorAll<HTMLInputElement>('input[type="radio"]')[1]
            .click();
        else window.dispatchEvent(new window.Event(event));
        resolve(
          reply({
            outside: event === "offline" ? ["external"] : [],
            passes: 1,
          }),
        );
      });
      assert.doesNotMatch(body(), /Confirm and queue/);
    }
    assert.deepEqual(
      orders.map((o) => o.dry_run),
      [true, true, true],
    );
  } finally {
    await act(async () => root.unmount());
  }
});

test("automatic redelivery is bound to the original workspace and sent state", () => {
  const workspace = {
    id: "w1",
    slug: "w",
    name: "W",
    generation: "g1",
    kind: "testing" as const,
  };
  setWorkspaceContext(workspace);
  try {
    const take = { state: "sent", destination: "w1" } as PendingTake;
    assert.ok(retryHere(take));
    for (const state of ["unsent", "refused"] as const)
      assert.equal(retryHere({ ...take, state }), false);
    assert.equal(retryHere({ ...take, destination: undefined }), false);
    setWorkspaceContext({ ...workspace, generation: "g2" });
    assert.ok(retryHere(take));
    setWorkspaceContext({ ...workspace, id: "w2" });
    assert.equal(retryHere(take), false);
  } finally {
    setWorkspaceContext(null);
  }
});

test("a reconnect and foreground retry join one delivery of the same take", async () => {
  let sent = 0;
  let finish!: () => void;
  class XHR {
    upload = {};
    open() {}
    setRequestHeader() {}
    getResponseHeader() {
      return null;
    }
    status = 200;
    responseText = '{"id":"received"}';
    onload = () => {};
    send() {
      sent++;
      finish = () => this.onload();
    }
  }
  const original = globalThis.XMLHttpRequest;
  Object.assign(globalThis, { XMLHttpRequest: XHR });
  try {
    const send = () =>
      sendArrival(
        new Blob(["tone"]),
        {} as PendingTake["sheet"],
        "fixture-key",
      );
    const one = send(),
      two = send();
    assert.equal(sent, 1);
    finish();
    assert.deepEqual(await one, await two);
  } finally {
    globalThis.XMLHttpRequest = original;
  }
});

test("Quick Setup loads recent sounds and independently resolves an older selection", async (t) => {
  const key = "b".repeat(64);
  const calls: URL[] = [];
  t.mock.method(globalThis, "fetch", async (path: string) => {
    const url = new URL(path, location.href);
    calls.push(url);
    return reply(
      url.searchParams.has("key")
        ? { revision: "direct", items: [{ key }] }
        : {
            revision: "compact",
            items: [{ key: "a".repeat(64) }],
            total_count: 5100,
            has_more: true,
          },
    );
  });
  function Probe() {
    const library = useAudioLibrary(0, true, key);
    return (
      <div>
        {library.items.map((i) => i.key).join(",")} {library.total}
      </div>
    );
  }
  const root = await mount(<Probe />);
  try {
    assert.ok(body().includes(key));
    assert.ok(body().includes("5100"));
    assert.equal(calls.length, 2);
    assert.equal(calls[0].searchParams.get("limit"), "32");
    assert.equal(calls[1].searchParams.get("key"), key);
    assert.ok(!calls[1].searchParams.has("revision"));
  } finally {
    await act(async () => root.unmount());
  }
});

test("preview playback is exclusive, bounds decoder retention and releases hidden sources", async () => {
  document.body.innerHTML =
    "<section>" +
    '<audio controls src="/audio"></audio>'.repeat(3) +
    "</section>";
  const players = [...document.querySelectorAll("audio")];
  const released: number[] = [];
  const paused = new Set<number>();
  players.forEach((p, i) => {
    p.pause = () => {
      paused.add(i);
    };
    p.load = () => released.push(i);
    Object.defineProperty(p, "paused", { get: () => paused.has(i) });
  });
  const dispose = managePreviews(document, () => true);
  try {
    players.forEach((p) => p.dispatchEvent(new window.Event("play")));
    assert.deepEqual([...paused], [0, 1]);
    assert.deepEqual(released, [0]);
    document.querySelector("section")!.hidden = true;
    await Promise.resolve();
    assert.deepEqual(released, [0, 1, 2]);
    assert.ok(
      players.every(
        (p) => p.preload === "none" && p.getAttribute("src") === "/audio",
      ),
    );
  } finally {
    dispose();
  }
});

test("Monitor distinguishes reserved, unavailable, idle and unloading models", () => {
  const html = renderToStaticMarkup(
    <Reservations
      value={{
        budget_mib: 4096,
        models: ["a", "b", "c"].map((model, i) => ({
          model,
          owner: "oida",
          reserved_mib: 256,
          active: Number(i === 0),
          unloading: Number(i === 1),
        })),
      }}
    />,
  );
  assert.match(html, /value="768"/);
  for (const text of ["idle", "active", "unloading"])
    assert.ok(html.includes(text));
  assert.match(renderToStaticMarkup(<Reservations />), /unavailable/);
});
