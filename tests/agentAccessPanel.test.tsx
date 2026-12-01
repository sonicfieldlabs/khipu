import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const dom = new JSDOM("<div id='root'></div>", {
  url: "http://localhost/settings",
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
const { AgentAccessPanel } = await import("../web/src/AgentAccessPanel");

const DEFAULTS = {
  contract: "khipu/agent-access/v2",
  revision: 0,
  sources: { radio: true, pools: true, inputs: false },
  deciders: { local: true, external: false },
  generation: false,
  discovery: false,
  persons_notes: false,
  sessions: { own_word_hours: 3 },
  reports: true,
};

const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });

function owner(first: unknown) {
  const sent: { method: string; body: any }[] = [];
  let value: any = first;
  globalThis.fetch = (async (_input: unknown, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "PUT") {
      const body = JSON.parse(String(init?.body));
      sent.push({ method, body });
      const next = structuredClone(value);
      for (const [key, given] of Object.entries(body.changes))
        next[key] =
          typeof given === "object"
            ? { ...next[key], ...(given as object) }
            : given;
      next.revision += 1;
      value = next;
    }
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return sent;
}

function box(label: string) {
  const found = [...document.querySelectorAll("label")].find((l) =>
    l.textContent?.trim().startsWith(label),
  );
  assert.ok(found, label);
  return found!.querySelector("input") as HTMLInputElement;
}

test("every switch is shown as it is, and a change is sent with the revision read", async () => {
  const original = globalThis.fetch;
  const sent = owner(DEFAULTS);
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => root.render(<AgentAccessPanel />));
    await settle();
    assert.equal(box("Radio stations").checked, true);
    assert.equal(box("Pools").checked, true);
    assert.equal(box("The computer's inputs").checked, false);
    assert.equal(box("Other deciders").checked, false);
    assert.match(
      document.body.textContent ?? "",
      /receives the file names and station labels/,
    );
    assert.equal(box("Reports").checked, true);
    const hours = document.querySelector(
      "input[type=number]",
    ) as HTMLInputElement;
    assert.equal(hours.value, "3");
    await act(async () => box("The computer's inputs").click());
    await settle();
    assert.deepEqual(sent[0].body, {
      changes: { sources: { inputs: true } },
      expected_revision: 0,
    });
    assert.equal(box("The computer's inputs").checked, true);
    assert.equal(box("Radio stations").checked, true);
    await act(async () => box("Reports").click());
    await settle();
    assert.deepEqual(sent[1].body, {
      changes: { reports: false },
      expected_revision: 1,
    });
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("an answer that is not agent access v2 is said unavailable, not guessed", async () => {
  const original = globalThis.fetch;
  owner({
    contract: "khipu/agent-access/v1",
    revision: 0,
    persons_notes: false,
  });
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => root.render(<AgentAccessPanel />));
    await settle();
    const alert = document.querySelector("[role=alert]");
    assert.equal(
      alert?.textContent,
      "Agent access is unavailable from this Khipu",
    );
    assert.equal(document.querySelector("input"), null);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});
