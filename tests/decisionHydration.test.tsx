import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { KhipuProvider, useKhipu } from "../web/src/KhipuContext";
import { initialDecision } from "../web/src/khipuSettings";

const schema = JSON.parse(
  readFileSync(
    new URL(
      "../docs/contracts/model-routing/decision-settings.schema.json",
      import.meta.url,
    ),
    "utf8",
  ),
);

// K-01 (29 Sept 2026): Oída's routing config carried its own contract id and a
// `_revision` into options.decision, and Khipu's strict run contract refused both,
// so a fresh browser could neither preview nor start a Quick Setup run.
test("a fresh browser hydrates Oída's routing config into Khipu's own decision contract", async () => {
  const dom = new JSDOM("<div id='root'></div>", {
    url: "http://localhost/stack",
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
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const path = String(input);
    const value = path.endsWith("/routing/config")
      ? {
          contract: "oida/routing/settings/v1",
          enabled: false,
          provider_id: null,
          model_id: null,
          allowed_actions: [],
          fallback: "stop",
          fallback_provider_id: null,
          fallback_model_id: null,
          allow_external_text: false,
          limits: { ...initialDecision.limits, max_steps: 9 },
          _revision: "8145d89d",
        }
      : path === "/api/owner/capabilities"
        ? { owners: ["oida"] }
        : {};
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  let state: ReturnType<typeof useKhipu>;
  function Probe() {
    state = useKhipu();
    return null;
  }
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(
        <KhipuProvider>
          <Probe />
        </KhipuProvider>,
      );
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    const decision = state!.options.decision;
    assert.equal(state!.decisionLoaded, true);
    assert.deepEqual(
      Object.keys(decision).sort(),
      Object.keys(schema.properties).sort(),
    );
    assert.equal(decision.contract, schema.properties.contract.const);
    assert.equal(decision.revision, "8145d89d");
    assert.equal(decision.limits.max_steps, 9);
    assert.equal("_revision" in decision, false);
    // A later options update carrying a stray owner field is projected again.
    await act(async () => {
      state!.setOptions((o) => ({
        ...o,
        decision: { ...o.decision, _revision: "again" } as typeof o.decision,
      }));
    });
    assert.equal("_revision" in state!.options.decision, false);
    assert.equal(
      state!.options.decision.contract,
      schema.properties.contract.const,
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = originalFetch;
  }
});
