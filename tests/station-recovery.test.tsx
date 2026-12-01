import React from "react";
import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import App from "../web/src/StationPage.tsx";

Object.assign(globalThis, { React });
const settle = async () => {
  await new Promise((resolve) => setTimeout(resolve, 10));
};

for (const failure of ["http", "malformed"])
  test(`empty history retains retry controls after ${failure} and recovers`, async () => {
    const window = new JSDOM('<div id="root"></div>', {
      url: "http://station/?mode=replay",
    }).window;
    const original = globalThis.fetch;
    Object.assign(globalThis, {
      window,
      document: window.document,
      location: window.location,
      history: window.history,
      IS_REACT_ACT_ENVIRONMENT: true,
    });
    let fail = true;
    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url.includes("sessions") && fail)
        return new Response("{}", { status: failure === "http" ? 503 : 200 });
      return new Response(
        JSON.stringify(
          url.includes("sessions")
            ? {
                contract: "telar/station-sessions/v1",
                sessions: [],
                counts: {},
              }
            : {
                contract: "telar/station-hello/v1",
                server_time: "2026-09-24T00:00:00Z",
                producer: { system: "Khipu", version: "0.4.0" },
                events: 0,
                high_water_offset: 0,
                projector: { state: "running" },
                epoch: "e",
                sharing: {
                  audience: "local",
                  streams: {},
                  content: {},
                  audio: {},
                },
                workspace: { id: "w", slug: "testing", name: "Testing" },
              },
        ),
      );
    };
    const root = createRoot(document.getElementById("root")!);
    try {
      await act(async () => {
        root.render(<App />);
        await settle();
      });
      assert.match(
        document.body.textContent!,
        failure === "http" ? /503/ : /unknown contract/,
      );
      const retry = [...document.querySelectorAll("button")].find((button) =>
        button.textContent?.includes("Refresh / retry"),
      )!;
      assert.ok(retry);
      fail = false;
      await act(async () => {
        retry.click();
        await settle();
      });
      assert.match(document.body.textContent!, /No retained sessions yet/);
      assert.ok(document.querySelector('select[aria-label="Session"]'));
      assert.ok(
        [...document.querySelectorAll("button")]
          .filter((button) => ["Live", "Replay"].includes(button.textContent!))
          .every((button) => !button.disabled),
      );
    } finally {
      await act(async () => root.unmount());
      globalThis.fetch = original;
      window.close();
    }
  });

test("an explicit package link opens without waiting for Khipu", async () => {
  const window = new JSDOM('<div id="root"></div>', {
    url: "http://station/?mode=package",
  }).window;
  const original = globalThis.fetch;
  Object.assign(globalThis, {
    window,
    document: window.document,
    location: window.location,
    history: window.history,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const calls: string[] = [];
  globalThis.fetch = async (input) => {
    calls.push(String(input));
    return new Promise<Response>(() => {});
  };
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(<App />);
      await settle();
    });
    assert.ok(calls.some((url) => url.includes("packages")));
    assert.ok(!calls.some((url) => url.includes("/api/station/v1/")));
    assert.equal(
      document.querySelector('[role="radio"][aria-checked="true"]')
        ?.textContent,
      "Packages",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
    window.close();
  }
});
