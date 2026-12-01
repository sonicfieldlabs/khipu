import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { KhipuProvider, useKhipu } from "../web/src/KhipuContext";
import { RoutingPanel } from "../web/src/RoutingPanel";
import { initialDecision } from "../web/src/khipuSettings";
import { refreshRuntime } from "../web/src/runtime";
import {
  defaultAttention,
  defaultBoundaries,
} from "../web/src/AttentionControls";
import type { SituatedSettings } from "../web/src/ReasoningPanel";

const config: SituatedSettings = {
  enabled: false,
  provider_id: "local_structured",
  model_id: null,
  context: { sound: false, memories: false, web: false },
  attention: defaultAttention,
  boundaries: defaultBoundaries,
  relistening: { enabled: false, modalities: [] },
  rules: {
    autonomous: false,
    loop: false,
    relisten: "never",
    relisten_route: "basic",
    continuation: "never",
    branch: false,
    generate: false,
    max_steps: 12,
    max_relistens: 4,
    max_branches: 5,
    max_generations: 3,
    generation_model: "sm-sfx",
    generation_seconds: 10,
  },
};

for (const ingress of [
  "loopback",
  "tailnet",
  "unknown",
  "failure",
  "pending",
]) {
  test(`sensitive routing controls follow ${ingress} ingress while cancellation stays available`, async () => {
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
    const original = globalThis.fetch;
    const mutations: string[] = [];
    let resolveRuntime: (value: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => {
      resolveRuntime = resolve;
    });
    const json = (value: unknown) =>
      new Response(JSON.stringify(value), {
        headers: { "Content-Type": "application/json" },
      });
    globalThis.fetch = async (input, init) => {
      const path = String(input);
      if (
        init?.method === "POST" ||
        init?.method === "PUT" ||
        init?.method === "DELETE"
      )
        mutations.push(path);
      if (path === "/runtime.json") {
        if (ingress === "failure")
          throw new Error("fixture runtime unavailable");
        if (ingress === "pending") return pending;
        return json({
          dashboard: true,
          owner_controls: true,
          intake: false,
          workspace_mode: "legacy",
          ingress,
          workspace: null,
        });
      }
      if (path.endsWith("/capabilities"))
        return json({ owners: ["oida", "germ"] });
      if (path.endsWith("/models"))
        return json({
          rows: [],
          sources: {},
          catalogs: {
            routing: {
              providers: [
                {
                  id: "typesafe",
                  name: "Jev",
                  available: true,
                  credential_configured: true,
                },
              ],
            },
            listening: {},
            reasoning: { providers: [] },
            generation: {},
            research: {},
          },
        });
      if (path.endsWith("/routing/config"))
        return json({ ...initialDecision, _revision: "fixture" });
      if (path.endsWith("/reasoning/config")) return json(config);
      if (path.endsWith("/routing/costs"))
        return json({
          revision: "fixture",
          config: { workspace_ceiling_usd: null, prices: [] },
          committed_usd: 0,
          unpriced_attempts: 0,
        });
      if (path.endsWith("/routing/queue"))
        return json({
          jobs: [
            {
              id: "fixture",
              agent: "fixture",
              status: "running",
              cancel_requested: false,
              queue_wait_ms: 0,
              execution_ms: 0,
            },
          ],
        });
      return json({});
    };
    const runtimeReady = refreshRuntime().catch(() => null);
    if (ingress !== "pending") await runtimeReady;
    function Hydrate() {
      const state = useKhipu();
      useEffect(() => {
        state.hydrateReasoning(config);
      }, []);
      return null;
    }
    const container = document.getElementById("root")!;
    const root = createRoot(container);
    const button = (label: string) =>
      [...container.querySelectorAll<HTMLButtonElement>("button")].find(
        (item) => item.textContent?.trim() === label,
      )!;
    try {
      await act(async () => {
        root.render(
          <KhipuProvider>
            <Hydrate />
            <RoutingPanel connected />
          </KhipuProvider>,
        );
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 30));
      });
      assert.ok(button("Save ceiling"));
      assert.ok(button("Check Jev protocol"));
      assert.equal(button("Save ceiling").disabled, ingress !== "loopback");
      assert.equal(
        button("Check Jev protocol").disabled,
        ingress !== "loopback",
      );
      assert.equal(
        !!container.querySelector('input[type="password"]'),
        ingress === "loopback",
      );
      if (ingress !== "loopback") {
        await act(async () => {
          button("Save ceiling").click();
          button("Check Jev protocol").click();
        });
        assert.deepEqual(mutations, []);
      }
      const cancel = [
        ...container.querySelectorAll<HTMLButtonElement>("button"),
      ].find((item) => item.textContent?.trim() === "Cancel fixture decision")!;
      assert.ok(cancel && !cancel.disabled);
      await act(async () => {
        cancel.click();
      });
      assert.ok(mutations.includes("/api/owner/routing/jobs/fixture/cancel"));
      if (ingress === "pending") {
        await act(async () => {
          resolveRuntime(
            json({
              dashboard: true,
              owner_controls: true,
              intake: false,
              workspace_mode: "legacy",
              ingress: "loopback",
              workspace: null,
            }),
          );
          await runtimeReady;
        });
        assert.equal(button("Save ceiling").disabled, false);
        assert.equal(button("Check Jev protocol").disabled, false);
      }
    } finally {
      await act(async () => root.unmount());
      globalThis.fetch = original;
      dom.window.close();
    }
  });
}
