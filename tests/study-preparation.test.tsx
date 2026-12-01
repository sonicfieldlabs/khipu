import "./station-dom-first.ts";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import { test } from "node:test";
import Studies from "../web/src/benchmark/Studies.tsx";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";

const studyId = "a".repeat(32);
const expected = "b".repeat(64);
const row = {
  id: studyId,
  sha256: "c".repeat(64),
  body: {
    configuration: {
      name: "Generated recovery fixture",
      comparison_type: "process",
    },
    runnable: true,
    reasons: [],
    arms: [
      {
        id: "native",
        name: "Native",
        deployment: "khipu-conformance-v1",
        condition: "native",
      },
      {
        id: "guided",
        name: "Guided",
        deployment: "khipu-conformance-v1",
        condition: "guided",
      },
    ],
  },
  campaigns: { native: { id: "d".repeat(32), status: "frozen" } },
  worker_active: false,
  preparation: {
    status: "partial",
    retained: [{ arm_id: "native", campaign_id: "d".repeat(32) }],
    remaining: [{ arm_id: "guided", campaign_id: "e".repeat(32) }],
    can_complete: true,
    expected,
    note: "Preparation retains arm campaigns and their binding without dispatch. Start is a separate action.",
  },
};
const complete = {
  ...row,
  campaigns: {
    ...row.campaigns,
    guided: { id: "e".repeat(32), status: "frozen" },
  },
  preparation: {
    ...row.preparation,
    status: "prepared",
    can_complete: false,
    remaining: [],
  },
};
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });

async function mount(prepare: () => Response | Promise<Response>) {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://127.0.0.1/eval?view=studies",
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
  const writes: { url: string; options: RequestInit }[] = [];
  globalThis.fetch = (async (input, options = {}) => {
    const url = String(input);
    if (options.method === "POST") writes.push({ url, options });
    if (url.endsWith("/prepare")) return prepare();
    if (url.endsWith("/start")) return json(complete);
    if (url.endsWith("/studies/" + studyId))
      return json(writes.length ? complete : row);
    if (url.includes("/datasets")) return json({ rows: [] });
    return json({ studies: [row], study_comparisons: [], unavailable: 0 });
  }) as typeof fetch;
  const root = createRoot(document.getElementById("root")!);
  await act(async () => {
    root.render(<Studies />);
    await settle();
  });
  const select = [...document.querySelectorAll("select")].find((node) =>
    node.parentElement?.textContent?.startsWith("Frozen study"),
  )!;
  await act(async () => {
    select.value = studyId;
    select.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
    await settle();
  });
  return {
    writes,
    dom,
    async close() {
      await act(async () => root.unmount());
      globalThis.fetch = original;
      dom.window.close();
    },
  };
}
function button(name: string) {
  const result = [...document.querySelectorAll("button")].find(
    (node) => node.textContent === name,
  );
  assert.ok(result, name);
  return result;
}
async function click(name: string) {
  await act(async () => {
    button(name).click();
    await settle();
  });
}

test("interrupted study shows retained/remaining arms and completes without Start", async () => {
  const app = await mount(() => json(complete));
  try {
    assert.match(
      document.body.textContent!,
      /Retained arms: 1 · Remaining arms: 1/,
    );
    assert.equal(button("Start synthetic matrix").disabled, true);
    await click("Complete preparation without starting");
    assert.equal(app.writes.length, 1);
    assert.ok(app.writes[0].url.endsWith("/prepare"));
    assert.deepEqual(JSON.parse(String(app.writes[0].options.body)), {
      expected,
    });
    assert.match(
      document.body.textContent!,
      /Preparation complete. No work was dispatched/,
    );
    assert.equal(button("Start synthetic matrix").disabled, false);
    await click("Start synthetic matrix");
    assert.equal(app.writes.length, 2);
    assert.ok(app.writes[1].url.endsWith("/start"));
  } finally {
    await app.close();
  }
});

test("changed preparation refuses completion and keeps Start unavailable", async () => {
  const app = await mount(() =>
    json({ detail: "Preparation changed; inspect it again" }, 409),
  );
  try {
    await click("Complete preparation without starting");
    assert.match(
      document.querySelector('[role="alert"]')!.textContent!,
      /Preparation changed/,
    );
    assert.equal(button("Start synthetic matrix").disabled, true);
    assert.equal(app.writes.length, 1);
    assert.doesNotMatch(document.body.textContent!, /Preparation complete/);
  } finally {
    await app.close();
  }
});

test("hidden recovery aborts and its late response cannot restore private study data", async () => {
  let resolve!: (value: Response) => void;
  const pending = new Promise<Response>((done) => {
    resolve = done;
  });
  const app = await mount(() => pending);
  try {
    await click("Complete preparation without starting");
    const signal = app.writes[0].options.signal!;
    await act(async () => {
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        value: "hidden",
      });
      document.dispatchEvent(new app.dom.window.Event("visibilitychange"));
      await settle();
    });
    assert.equal(signal.aborted, true);
    await act(async () => {
      resolve(json(complete));
      await settle();
    });
    assert.doesNotMatch(
      document.body.textContent!,
      /Generated recovery fixture|Preparation complete/,
    );
    assert.match(document.body.textContent!, /Private evidence cleared/);
  } finally {
    await app.close();
  }
});
