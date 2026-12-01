import "./station-dom-first.ts";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import { test } from "node:test";
import { registerHooks } from "node:module";
import { refreshRuntime, runtime, RuntimeError } from "../web/src/runtime";
import {
  workspaceContext,
  setWorkspaceContext,
} from "../web/src/workspaceContext";
registerHooks({
  load(url, context, next) {
    return url.endsWith(".css")
      ? { format: "module", source: "", shortCircuit: true }
      : next(url, context);
  },
});
Object.assign(globalThis, { HTMLMediaElement: window.HTMLMediaElement });
const { default: App } = await import("../web/src/App.tsx");
const good = {
  dashboard: true,
  owner_controls: false,
  intake: false,
  ingress: "loopback",
  workspace: null,
  workspace_mode: "legacy",
};
const answer = (value: unknown) => new Response(JSON.stringify(value));
const settle = async () => {
  for (let i = 0; i < 80; i++) await Promise.resolve();
};

async function mount(
  respond: (url: string, init: RequestInit) => Response | Promise<Response>,
) {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://khipu.test/settings",
    pretendToBeVisual: true,
  });
  const original = {
    fetch: globalThis.fetch,
    set: globalThis.setTimeout,
    clear: globalThis.clearTimeout,
    now: Date.now,
  };
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    history: dom.window.history,
    localStorage: dom.window.localStorage,
    Element: dom.window.Element,
    Event: dom.window.Event,
    CustomEvent: dom.window.CustomEvent,
    PopStateEvent: dom.window.PopStateEvent,
    matchMedia: () => ({
      matches: false,
      addEventListener() {},
      removeEventListener() {},
    }),
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  let time = 1000,
    next = 0;
  const timers = new Map<number, { at: number; work: () => void }>();
  Date.now = () => time;
  globalThis.setTimeout = ((work: () => void, ms = 0) => {
    const id = ++next;
    timers.set(id, { at: time + ms, work });
    return id;
  }) as unknown as typeof setTimeout;
  globalThis.clearTimeout = ((id: number) =>
    timers.delete(id)) as unknown as typeof clearTimeout;
  const calls: { url: string; init: RequestInit }[] = [];
  globalThis.fetch = ((url, init = {}) => {
    calls.push({ url: String(url), init });
    return Promise.resolve(respond(String(url), init));
  }) as typeof fetch;
  setWorkspaceContext(null);
  // Prime this test's shared runtime promise so prior test caches cannot mask its bootstrap.
  const prime = refreshRuntime().catch(() => null);
  const root = createRoot(document.getElementById("root")!);
  await act(async () => {
    root.render(<App />);
    await settle();
  });
  return {
    calls,
    prime,
    dom,
    async advance(ms: number) {
      await act(async () => {
        const end = time + ms;
        for (;;) {
          const due = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
          if (!due || due[1].at > end) break;
          time = due[1].at;
          timers.delete(due[0]);
          due[1].work();
          await settle();
        }
        time = end;
      });
    },
    async close() {
      await act(async () => root.unmount());
      globalThis.fetch = original.fetch;
      globalThis.setTimeout = original.set;
      globalThis.clearTimeout = original.clear;
      Date.now = original.now;
      setWorkspaceContext(null);
      dom.window.close();
    },
  };
}
const text = () => document.body.textContent ?? "";

for (const [kind, response] of [
  ["connection", () => Promise.reject(new TypeError("fixture offline"))],
  ["build", () => answer({ ...good, served_artifact: { status: "mismatch" } })],
  ["workspace", () => answer({ ...good, workspace_mode: "workspace" })],
  ["build", () => answer({})],
] as const) {
  test(`runtime ${kind} failure has accessible recovery and gates owner surfaces`, async () => {
    let recovered = false;
    const h = await mount((url) =>
      url === "/runtime.json"
        ? recovered
          ? answer(good)
          : response()
        : answer({}),
    );
    try {
      assert.equal(
        document
          .querySelector('[role="alert"]')
          ?.getAttribute("data-runtime-error"),
        kind,
      );
      const button = [...document.querySelectorAll("button")].find(
        (b) => b.textContent === "Retry connection",
      );
      assert.ok(button && !button.disabled);
      assert.doesNotMatch(text(), /Settings need Khipu/);
      assert.equal(
        h.calls.some((c) => c.url.startsWith("/api/owner/")),
        false,
      );
      recovered = true;
      await act(async () => {
        button.click();
        await settle();
      });
      assert.equal(document.querySelector("[data-runtime-error]"), null);
      assert.match(text(), /Settings need Khipu/); // Runtime works; owner controls are independently unavailable.
    } finally {
      await h.close();
    }
  });
}

test("runtime retries use bounded backoff, pause while hidden and recover on focus without overlaps", async () => {
  const h = await mount(() => Promise.reject(new TypeError("offline")));
  try {
    const start = h.calls.length;
    for (const delay of [1000, 2000, 4000, 8000, 16000, 30000, 30000]) {
      const before = h.calls.length;
      await h.advance(delay - 1);
      assert.equal(h.calls.length, before);
      await h.advance(1);
      assert.equal(h.calls.length, before + 1);
    }
    assert.equal(h.calls.length, start + 7);
    await act(async () => {
      Object.defineProperty(document, "visibilityState", {
        value: "hidden",
        configurable: true,
      });
      document.dispatchEvent(new window.Event("visibilitychange"));
    });
    const hidden = h.calls.length;
    await h.advance(60000);
    assert.equal(h.calls.length, hidden);
    await act(async () => {
      Object.defineProperty(document, "visibilityState", {
        value: "visible",
        configurable: true,
      });
      document.dispatchEvent(new window.Event("visibilitychange"));
      window.dispatchEvent(new window.Event("focus"));
      await settle();
    });
    assert.equal(h.calls.length, hidden + 1);
  } finally {
    await h.close();
  }
});

test("a failed runtime refresh removes controls and reports the last successful connection", async () => {
  let allowed = true;
  const h = await mount((url) =>
    url === "/runtime.json"
      ? allowed
        ? answer(good)
        : Promise.reject(new TypeError("offline"))
      : answer({}),
  );
  try {
    assert.match(text(), /Settings need Khipu/);
    allowed = false;
    await h.advance(10000);
    assert.match(text(), /Last connected:/);
    assert.doesNotMatch(text(), /Settings need Khipu/);
    assert.ok(document.querySelector("time[datetime]"));
    allowed = true;
    await h.advance(1000);
    assert.match(text(), /Settings need Khipu/);
  } finally {
    await h.close();
  }
});

test("concurrent bootstrap readers share one bounded request and invalid identity never replaces workspace", async () => {
  let reply!: (value: Response) => void;
  const h = await mount(
    () =>
      new Promise<Response>((resolve) => {
        reply = resolve;
      }),
  );
  try {
    const first = runtime(),
      second = refreshRuntime();
    assert.equal(first, second);
    assert.equal(h.calls.length, 1);
    assert.ok(h.calls[0].init.signal);
    const old = {
      id: "ws_old",
      name: "Old",
      slug: "old",
      kind: "testing" as const,
      generation: "g1",
    };
    // No in-flight mutation is sent; a malformed runtime must not clear a known identity.
    await act(async () => {
      reply(
        answer({
          ...good,
          workspace: { id: "broken" },
          workspace_mode: "workspace",
        }),
      );
      await assert.rejects(
        first,
        (error: unknown) =>
          error instanceof RuntimeError && error.kind === "workspace",
      );
      await settle();
      setWorkspaceContext(old);
    });
    assert.deepEqual(workspaceContext(), old);
  } finally {
    await h.close();
  }
});

test("build marker changes gate controls until an explicit file check; focus does not hash assets", async () => {
  let checked = false;
  const h = await mount((url) => {
    if (url === "/build-status.json") {
      checked = true;
      return answer({ status: "verified" });
    }
    return answer({
      ...good,
      served_artifact: checked
        ? { status: "verified", verification: "cached_receipt" }
        : { status: "unrecorded", verification: "markers_changed" },
    });
  });
  try {
    assert.match(text(), /build record changed/);
    await act(async () => {
      window.dispatchEvent(new window.Event("focus"));
      await settle();
    });
    assert.equal(
      h.calls.filter((c) => c.url === "/build-status.json").length,
      0,
    );
    const button = [...document.querySelectorAll("button")].find(
      (b) => b.textContent === "Check served files",
    )!;
    assert.ok(button);
    await act(async () => {
      button.click();
      await settle();
    });
    assert.equal(
      h.calls.filter((c) => c.url === "/build-status.json").length,
      1,
    );
    assert.match(text(), /Settings need Khipu/);
  } finally {
    await h.close();
  }
});
