import "./station-dom-first.ts";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import TrainPage from "../web/src/TrainPage.tsx";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";
import { trainUrl, viewOf } from "../web/src/train/state.ts";
import { railGroups } from "../web/src/Shell.tsx";

test("Train is a private Records view with bounded stable view URLs", () => {
  assert.ok(
    railGroups(true)
      .find((g) => g.label === "Records")
      ?.items.some((i) => i.href === "/train"),
  );
  assert.ok(
    !railGroups(false)
      .flatMap((g) => g.items)
      .some((i) => i.href === "/train"),
  );
  assert.equal(viewOf("/train?view=library"), "library");
  assert.equal(viewOf("/train?view=untrusted"), "corpus");
  assert.equal(trainUrl("cycles"), "/train?view=cycles");
});

test("opening Train only reads metadata and disables writes when encrypted storage is absent", async () => {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://127.0.0.1/train?view=explore",
    pretendToBeVisual: true,
  });
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    CustomEvent: dom.window.CustomEvent,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  setWorkspaceContext(null);
  const original = globalThis.fetch,
    calls: { url: string; method: string }[] = [];
  globalThis.fetch = (async (input, options = {}) => {
    const url = String(input);
    calls.push({ url, method: options.method ?? "GET" });
    return new Response(
      JSON.stringify(
        url.endsWith("/status")
          ? {
              storage: {
                state: "unavailable",
                reason: "Fixture encrypted mount absent",
              },
              roles: [
                {
                  id: "hmm-0",
                  available: false,
                  reason: "Fixture route unqualified",
                },
              ],
              recipes: [],
            }
          : {
              rows: [],
              total: 0,
              source_families: 0,
              withheld: 0,
              coverage: { state: "partial" },
            },
      ),
    );
  }) as typeof fetch;
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(<TrainPage route="/train?view=explore" />);
      await new Promise((r) => setTimeout(r, 10));
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
    assert.ok(
      document.body.textContent?.includes("Fixture encrypted mount absent"),
    );
    const start = [...document.querySelectorAll("button")].find(
      (b) => b.textContent === "Start metadata session",
    );
    assert.ok(start?.disabled);
    assert.equal(calls.filter((c) => c.method !== "GET").length, 0);
    assert.ok(!calls.some((c) => c.url.endsWith("/records")));
    assert.ok(!document.querySelector("audio[autoplay]"));
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
    dom.window.close();
  }
});

test("a withheld interrupted attempt remains recoverable without its source body", async () => {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://127.0.0.1/train?view=cycles",
    pretendToBeVisual: true,
  });
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    CustomEvent: dom.window.CustomEvent,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  setWorkspaceContext(null);
  const original = globalThis.fetch;
  globalThis.fetch = (async (input) =>
    new Response(
      JSON.stringify(
        String(input).endsWith("/status")
          ? {
              storage: { state: "ready" },
              roles: [],
              recipes: [],
              recovery: [
                {
                  id: "a".repeat(64),
                  kind: "cycle-attempt",
                  status: "interrupted",
                  content_state: "withheld",
                  receipt: null,
                  cancel_requested: false,
                },
              ],
            }
          : {
              rows: [],
              total: 0,
              source_families: 0,
              withheld: 1,
              coverage: { state: "complete" },
            },
      ),
    )) as typeof fetch;
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(<TrainPage route="/train?view=cycles" />);
      await new Promise((r) => setTimeout(r, 10));
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
    assert.match(document.body.textContent!, /Source content is withheld/);
    assert.ok(
      [...document.querySelectorAll("button")].some(
        (b) => b.textContent === "Reconcile" && !b.disabled,
      ),
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
    dom.window.close();
  }
});
