import assert from "node:assert/strict";
import { test } from "node:test";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import { StationPanel } from "../web/src/StationPanel";
Object.assign(globalThis, { React });

test("Station polling shares an in-flight refresh and aborts it on unmount", async (t) => {
  const window = new JSDOM('<div id="root"></div>', { url: "http://localhost" })
    .window;
  Object.assign(globalThis, {
    window,
    document: window.document,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const original = globalThis.fetch;
  const calls: { url: string; signal: AbortSignal }[] = [];
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), signal: options!.signal! });
    return new Promise<Response>(() => {});
  };
  t.mock.timers.enable({ apis: ["setInterval"] });
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => root.render(<StationPanel />));
    assert.equal(calls.length, 3);
    await act(async () => t.mock.timers.tick(30000));
    assert.equal(calls.length, 3);
    assert.ok(calls.every(({ url }) => !url.includes("verify_files")));
    await act(async () => root.unmount());
    assert.ok(calls.every(({ signal }) => signal.aborted));
  } finally {
    globalThis.fetch = original;
    window.close();
  }
});
