import "./station-dom-first.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import StationPage, { modeOf } from "../web/src/StationPage.tsx";
import { stationFetch } from "../web/src/stationRoutes.ts";
import { gate } from "../web/src/station/audio/playback.ts";
import { routes } from "../web/src/station/sources/khipu.ts";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";

Object.assign(globalThis, { React });
const settle = async () => {
  await new Promise((resolve) => setTimeout(resolve, 10));
};

/** Mount the page at `url` with a fetch that records every request and never answers. */
async function mount(url: string, answer?: (url: string) => Response) {
  const window = new JSDOM('<div id="root"></div>', { url }).window;
  Object.assign(globalThis, {
    window,
    document: window.document,
    location: window.location,
    history: window.history,
    CustomEvent: window.CustomEvent,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const original = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = (async (input: string) => {
    calls.push(String(input));
    return answer ? answer(String(input)) : new Promise<Response>(() => {});
  }) as typeof fetch;
  const root = createRoot(document.getElementById("root")!);
  await act(async () => {
    root.render(<StationPage />);
    await settle();
  });
  return {
    window,
    calls,
    checked: () =>
      document.querySelector('[role="radio"][aria-checked="true"]')
        ?.textContent,
    async unmount() {
      await act(async () => root.unmount());
      globalThis.fetch = original;
      window.close();
    },
  };
}

test("three modes, and the Station's former links still open", () => {
  assert.equal(modeOf("history"), "replay");
  assert.equal(modeOf("replay"), "replay");
  assert.equal(modeOf("package"), "package");
  assert.equal(modeOf("fixture"), "live");
  assert.equal(modeOf(null), "live");
});

test("the page reads Khipu's own Station routes and offers no fixture mode", async () => {
  const page = await mount("http://khipu/station");
  try {
    const labels = [...document.querySelectorAll('[role="radio"]')].map(
      (node) => node.textContent,
    );
    assert.deepEqual(labels, ["Live", "Replay", "Packages", "Inscriptions"]);
    assert.equal(page.checked(), "Live");
    assert.ok(page.calls.some((url) => url === "/api/station/v1/hello"));
    assert.ok(page.calls.every((url) => !url.startsWith("/khipu/")));
    assert.equal(routes.station, "/api/station/v1/");
  } finally {
    await page.unmount();
  }
  const packages = await mount("http://khipu/station?mode=package");
  try {
    assert.equal(packages.checked(), "Packages");
    assert.deepEqual(packages.calls, ["/api/owner/station/packages"]);
  } finally {
    await packages.unmount();
  }
  const replay = await mount("http://khipu/station?mode=history");
  try {
    assert.equal(replay.checked(), "Replay");
    assert.ok(
      replay.calls.some((url) => url.startsWith("/api/station/v1/sessions")),
    );
  } finally {
    await replay.unmount();
  }
});

test("a refusal says the page is not shared and where to share it", async () => {
  const page = await mount(
    "http://khipu/station",
    () =>
      new Response(
        JSON.stringify({
          detail: "Khipu is not sharing with the Listening Station",
        }),
        { status: 403 },
      ),
  );
  try {
    assert.match(document.body.textContent!, /NOT SHARING/);
    assert.match(document.body.textContent!, /Station section/);
  } finally {
    await page.unmount();
  }
});

test("the page's playback gate is Khipu's playback session", async () => {
  const page = await mount("http://khipu/station");
  const requests: unknown[] = [];
  const listen = (event: Event) =>
    requests.push((event as CustomEvent).detail?.enabled);
  page.window.addEventListener("khipu-playback-request", listen);
  try {
    assert.equal(gate.hosted, true);
    assert.equal(gate.enabled, false);
    gate.enable();
    assert.deepEqual(requests, [true]);
    assert.equal(gate.enabled, false, "only the session opens the gate");
    await act(async () => {
      page.window.dispatchEvent(
        new page.window.CustomEvent("khipu-playback-change", {
          detail: { enabled: true },
        }),
      );
    });
    assert.equal(gate.enabled, true);
    gate.disable();
    assert.equal(gate.enabled, false, "locking takes effect at once");
    assert.deepEqual(requests, [true, false]);
  } finally {
    page.window.removeEventListener("khipu-playback-request", listen);
    await page.unmount();
  }
  assert.equal(gate.hosted, false);
  assert.equal(gate.enabled, false);
});

test("an answer from another workspace generation is refused", async () => {
  const window = new JSDOM("", { url: "http://khipu/station" }).window;
  Object.assign(globalThis, { window, location: window.location });
  const original = globalThis.fetch;
  setWorkspaceContext({
    id: "ws_a",
    slug: "testing",
    name: "Testing",
    kind: "testing",
    generation: "g1",
  });
  try {
    globalThis.fetch = (async () =>
      new Response("{}", {
        headers: { "X-Khipu-Workspace": "ws_a", "X-Khipu-Generation": "g1" },
      })) as typeof fetch;
    assert.equal((await stationFetch("/api/station/v1/hello")).status, 200);
    globalThis.fetch = (async () =>
      new Response("{}", {
        headers: { "X-Khipu-Workspace": "ws_a", "X-Khipu-Generation": "g2" },
      })) as typeof fetch;
    await assert.rejects(
      stationFetch("/api/station/v1/hello"),
      /active workspace changed/,
    );
  } finally {
    setWorkspaceContext(null);
    globalThis.fetch = original;
    window.close();
  }
});
