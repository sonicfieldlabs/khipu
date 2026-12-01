import "./station-dom-first.ts";
import React, { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import test from "node:test";
import { PrivateRead } from "../web/src/privateRead";
import { usePrivateRead } from "../web/src/usePrivateRead";
import { PanelActivity } from "../web/src/PanelActivity";
import { setWorkspaceContext } from "../web/src/workspaceContext";

const settle = async () => {
  for (let n = 0; n < 30; n++) await Promise.resolve();
};
function clock() {
  let now = 0,
    id = 0;
  const timers = new Map<number, { at: number; run: () => void }>();
  const schedule = (run: () => void, ms: number) => {
    timers.set(++id, { at: now + ms, run });
    return id as unknown as ReturnType<typeof setTimeout>;
  };
  const cancel = (value: ReturnType<typeof setTimeout> | undefined) => {
    timers.delete(value as unknown as number);
  };
  const advance = async (ms: number) => {
    const end = now + ms;
    for (;;) {
      const due = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (!due || due[1].at > end) break;
      timers.delete(due[0]);
      now = due[1].at;
      due[1].run();
      await settle();
    }
    now = end;
    await settle();
  };
  return { now: () => now, schedule, cancel, advance, timers };
}

test("twelve-second reads complete without overlap; retries wait after completion", async () => {
  const time = clock();
  let calls = 0,
    concurrent = 0,
    maximum = 0;
  const reader = new PrivateRead({
    ...time,
    interval: 10000,
    change: () => {},
    load: (signal) => {
      calls++;
      maximum = Math.max(maximum, ++concurrent);
      return new Promise<string>((resolve) =>
        time.schedule(() => {
          assert.equal(signal.aborted, false);
          concurrent--;
          resolve("fresh");
        }, 12000),
      );
    },
  });
  reader.resume();
  await settle();
  await time.advance(10000);
  assert.equal(calls, 1);
  assert.equal(reader.state.value, null);
  await time.advance(2000);
  assert.equal(reader.state.value, "fresh");
  await time.advance(10000);
  assert.equal(calls, 2);
  await time.advance(12000);
  assert.equal(maximum, 1);
  assert.equal(reader.state.value, "fresh");
  reader.stop();
});

test("lease expiry clears old evidence without cancelling a fresh check; hide fences its reply", async () => {
  const time = clock();
  let reply!: (value: string) => void;
  let signal!: AbortSignal;
  let first = true;
  const reader = new PrivateRead({
    ...time,
    change: () => {},
    load: (s) => {
      if (first) {
        first = false;
        return Promise.resolve("old");
      }
      signal = s;
      return new Promise<string>((resolve) => {
        reply = resolve;
      });
    },
  });
  await reader.refresh();
  await time.advance(30000);
  assert.equal(reader.state.value, null);
  assert.equal(signal.aborted, false);
  assert.equal(reader.state.loading, true);
  reader.suspend();
  assert.equal(signal.aborted, true);
  reply("late");
  await settle();
  assert.equal(reader.state.value, null);
  reader.stop();
  assert.equal(time.timers.size, 0);
});

test("retry delay is bounded and pausing preserves the current disclosure deadline", async () => {
  const time = clock();
  let calls = 0;
  const reader = new PrivateRead({
    ...time,
    change: () => {},
    load: async () => {
      calls++;
      throw Error("denied");
    },
  });
  reader.resume();
  await settle();
  assert.equal(calls, 1);
  await time.advance(19999);
  assert.equal(calls, 1);
  await time.advance(1);
  assert.equal(calls, 2);
  await time.advance(40000);
  assert.equal(calls, 3);
  await time.advance(60000);
  assert.equal(calls, 4);
  assert.equal(reader.state.value, null);
  reader.stop();
});

test("active subscribers share one read, hidden panels keep drafts, last detach fences late replies", async () => {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://fixture/stack/signals",
    pretendToBeVisual: true,
  });
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    Event: dom.window.Event,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  setWorkspaceContext(null);
  let reads = 0,
    reply!: (value: string) => void,
    request!: AbortSignal;
  let switchPanel!: (active: boolean) => void, removeOne!: () => void;
  const load = (signal: AbortSignal) => {
    reads++;
    request = signal;
    return new Promise<string>((resolve) => {
      reply = resolve;
    });
  };
  function Reader({ name }: { name: string }) {
    const read = usePrivateRead({ key: "same-resource", load, poll: false });
    const [draft] = useState("authored draft");
    return (
      <p>
        {name}:{draft}:{read.value}
      </p>
    );
  }
  function Panels() {
    const [active, setActive] = useState(true),
      [two, setTwo] = useState(true);
    switchPanel = setActive;
    removeOne = () => setTwo(false);
    return (
      <>
        <PanelActivity.Provider value={active}>
          <Reader name="a" />
          {two && <Reader name="b" />}
        </PanelActivity.Provider>
        <PanelActivity.Provider value={false}>
          <Reader name="hidden" />
        </PanelActivity.Provider>
      </>
    );
  }
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(<Panels />);
      await settle();
    });
    assert.equal(reads, 1);
    await act(async () => {
      removeOne();
      await settle();
    });
    assert.equal(request.aborted, false);
    await act(async () => {
      reply("private");
      await settle();
    });
    assert.match(document.body.textContent!, /a:authored draft:private/);
    assert.doesNotMatch(
      document.body.textContent!,
      /hidden:authored draft:private/,
    );
    await act(async () => {
      switchPanel(false);
      await settle();
    });
    assert.doesNotMatch(document.body.textContent!, /private/);
    assert.match(document.body.textContent!, /a:authored draft/);
    await act(async () => {
      switchPanel(true);
      await settle();
    });
    assert.equal(reads, 2);
    const late = reply;
    await act(async () => {
      switchPanel(false);
      await settle();
    });
    assert.equal(request.aborted, true);
    await act(async () => {
      late("late private");
      await settle();
    });
    assert.doesNotMatch(document.body.textContent!, /private/);
  } finally {
    await act(async () => root.unmount());
    dom.window.close();
  }
});

test("leaving LISTENING.md aborts its pending read and retains a loaded draft on return", async () => {
  const { ListeningDocEditor } = await import("../web/src/ListeningDocEditor");
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://fixture/stack/listening.md",
    pretendToBeVisual: true,
  });
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    Event: dom.window.Event,
    CustomEvent: dom.window.CustomEvent,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  setWorkspaceContext(null);
  const old = globalThis.fetch;
  const requests: {
    signal: AbortSignal;
    resolve: (value: Response) => void;
  }[] = [];
  globalThis.fetch = async (_input, options) =>
    new Promise<Response>((resolve) =>
      requests.push({ signal: options!.signal!, resolve }),
    );
  let select!: (value: boolean) => void;
  function Panel() {
    const [active, setActive] = useState(true);
    select = setActive;
    return (
      <PanelActivity.Provider value={active}>
        <ListeningDocEditor />
      </PanelActivity.Provider>
    );
  }
  const root = createRoot(document.getElementById("root")!);
  const revision = {
    text: "current draft basis",
    sha256: "a".repeat(64),
    editable: true,
    active: true,
    max_characters: 4000,
    starter: "default",
    source: "oida",
  };
  try {
    await act(async () => {
      root.render(<Panel />);
      await settle();
    });
    assert.equal(requests.length, 1);
    await act(async () => {
      select(false);
      await settle();
    });
    assert.equal(requests[0].signal.aborted, true);
    await act(async () => {
      requests[0].resolve(
        new Response(JSON.stringify({ ...revision, text: "late basis" })),
      );
      await settle();
    });
    assert.doesNotMatch(document.body.textContent!, /late basis/);
    await act(async () => {
      select(true);
      await settle();
    });
    assert.equal(requests.length, 2);
    await act(async () => {
      requests[1].resolve(new Response(JSON.stringify(revision)));
      await settle();
    });
    assert.equal(
      document.querySelector("textarea")?.value,
      "current draft basis",
    );
    await act(async () => {
      select(false);
      await settle();
      select(true);
      await settle();
    });
    assert.equal(requests.length, 2);
    assert.equal(
      document.querySelector("textarea")?.value,
      "current draft basis",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = old;
    dom.window.close();
  }
});
