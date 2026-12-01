import "./station-dom-first.ts";
import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const dom = new JSDOM("<div id='root'></div>", {
  url: "http://localhost/connections",
  pretendToBeVisual: true,
});
Object.assign(globalThis, {
  React,
  window: dom.window,
  document: dom.window.document,
  location: dom.window.location,
  localStorage: dom.window.localStorage,
  Event: dom.window.Event,
  HTMLElement: dom.window.HTMLElement,
  IS_REACT_ACT_ENVIRONMENT: true,
});
const { AudioDecisionsPanel } = await import("../web/src/AudioDecisionsPanel");

test("the switches are shown as Oída has them and a change is sent to Oída", async () => {
  let settings = {
    contract: "oida/audio-decision-settings/v1",
    enabled: true,
    evidence_for_every_listening: false,
    every: 1,
  };
  const sent: unknown[] = [];
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    assert.equal(path, "/api/owner/reasoning/audio-decisions");
    if (init?.method === "PUT") {
      const body = JSON.parse(String(init.body));
      sent.push(body);
      settings = { ...settings, ...body };
    }
    return new Response(
      JSON.stringify({
        configured: true,
        available: true,
        model: "qwen-audio-3.1-jev-tiny",
        device: "mps",
        settings,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  }) as typeof fetch;
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => root.render(<AudioDecisionsPanel />));
    await act(async () => new Promise((r) => setTimeout(r, 30)));
    assert.match(
      document.body.textContent ?? "",
      /qwen-audio-3.1-jev-tiny answers on mps/,
    );
    const boxes = [
      ...document.querySelectorAll("input[type=checkbox]"),
    ] as HTMLInputElement[];
    assert.deepEqual(
      boxes.map((b) => b.checked),
      [true, false],
    );
    await act(async () => boxes[1].click());
    await act(async () => new Promise((r) => setTimeout(r, 30)));
    assert.deepEqual(sent, [{ evidence_for_every_listening: true }]);
    assert.equal(
      (document.querySelectorAll("input[type=checkbox]")[1] as HTMLInputElement)
        .checked,
      true,
    );
  } finally {
    await act(async () => root.unmount());
  }
});
