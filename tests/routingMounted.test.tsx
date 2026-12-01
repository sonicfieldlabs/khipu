import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { KhipuProvider, useKhipu } from "../web/src/KhipuContext";
import { RoutingPanel, LastAdmittedDecision } from "../web/src/RoutingPanel";
import { ModelsPanel } from "../web/src/ModelsPanel";
import { initialDecision } from "../web/src/khipuSettings";
import type { SituatedSettings } from "../web/src/ReasoningPanel";
import {
  defaultAttention,
  defaultBoundaries,
} from "../web/src/AttentionControls";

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

test("mounted Models and Routing share hydrated limits, explicit model defaults and production telemetry", async () => {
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
  let state: ReturnType<typeof useKhipu>;
  let saved = {
    ...initialDecision,
    provider_id: "typesafe",
    model_id: "jev-1.13.0",
    limits: {
      ...initialDecision.limits,
      deadline_seconds: 30,
      max_cost_usd: 0.01,
    },
    _revision: "one",
  };
  let rejectSave = false;
  const posted: Record<string, unknown>[] = [];
  const counts = new Map<string, number>();
  const providers = [
    { id: "rules", name: "Rules", available: true },
    { id: "typesafe", name: "Jev", available: true },
    { id: "local", name: "Local", available: true },
  ];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    const path = String(input);
    counts.set(path, (counts.get(path) ?? 0) + 1);
    let value: unknown = {};
    let status = 200;
    if (path.endsWith("/routing/config")) {
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        posted.push(body);
        if (rejectSave) {
          status = 409;
          value = { detail: "Settings changed elsewhere" };
        } else {
          saved = { ...body, _revision: "two" };
          value = saved;
        }
      } else value = saved;
    } else if (path === "/api/owner/capabilities")
      value = { owners: ["oida", "germ"] };
    else if (path === "/api/owner/models")
      value = {
        observed_at: "2026-09-23T00:00:00Z",
        rows: [
          {
            owner: "oida",
            roles: ["decision"],
            id: "routing:local",
            provider_id: "local",
            label: "Local",
            kind: "provider",
            available: true,
            catalog_status: "ok",
          },
        ],
        sources: {},
        catalogs: {
          routing: { providers },
          listening: {},
          reasoning: { providers: [] },
          generation: {},
          research: {},
        },
      };
    else if (path === "/api/owner/monitoring/state")
      value = {
        paths: [{ id: "older" }],
        latest_admitted_decision: {
          chain_id: "newest",
          action: "relisten",
          summary: "Newest admitted receipt",
          timestamp: "2026-09-23",
        },
        model_activity: [
          {
            provider: "local",
            model: "new-model",
            status: "complete",
            role: "decision",
            timestamp: "2026-09-23",
            admission: "admitted",
          },
          {
            provider: "local",
            model: "old-model",
            status: "complete",
            timestamp: "2026-09-20",
          },
        ],
      };
    else if (path.endsWith("/qualify/typesafe"))
      value = { status: "not_checked" };
    else if (path.endsWith("/sources/devices")) value = { devices: [] };
    else if (path.endsWith("/reasoning/config")) value = config;
    else if (path.endsWith("/routing/costs"))
      value = {
        config: { workspace_ceiling_usd: null, prices: [] },
        committed_usd: 0,
        unpriced_attempts: 0,
      };
    return new Response(JSON.stringify(value), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  };
  function Probe() {
    state = useKhipu();
    useEffect(() => {
      state.hydrateReasoning(config);
    }, []);
    return (
      <output data-testid="snapshot">{JSON.stringify(state.options)}</output>
    );
  }
  const container = document.getElementById("root")!;
  let root = createRoot(container);
  const settle = async () => {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
  };
  const mount = async () => {
    await act(async () => {
      root.render(
        <KhipuProvider>
          <Probe />
          <ModelsPanel agents={[]} running={false} />
          <RoutingPanel connected />
          <LastAdmittedDecision />
        </KhipuProvider>,
      );
    });
    await settle();
  };
  const button = (text: string) =>
    [...container.querySelectorAll<HTMLButtonElement>("button")].find(
      (item) => item.textContent?.trim() === text,
    )!;
  const select = (label: string) =>
    [...container.querySelectorAll("label")]
      .find((item) => item.textContent?.includes(label))
      ?.querySelector("select") as HTMLSelectElement;
  const change = async (element: HTMLSelectElement, value: string) => {
    await act(async () => {
      element.value = value;
      element.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
    });
  };
  try {
    await mount();
    assert.equal(state!.options.decision.limits.max_cost_usd, 0.01);
    assert.equal(state!.options.decision.enabled, false);
    await act(async () => {
      container
        .querySelector<HTMLButtonElement>(
          '[aria-label="Use decision routing in new runs"]',
        )!
        .click();
    });
    const snapshot = JSON.parse(
      container.querySelector('[data-testid="snapshot"]')!.textContent!,
    );
    assert.equal(snapshot.decision.enabled, true);
    assert.equal(snapshot.decision.limits.deadline_seconds, 30);
    assert.equal(snapshot.decision.limits.max_cost_usd, 0.01);
    await change(select("Router · decision core"), "local");
    assert.equal(state!.options.decision.model_id, null);
    assert.equal(
      container.querySelector<HTMLSelectElement>(
        'select[aria-describedby="routing-core-detail"]',
      )!.value,
      "local",
    );
    await act(async () => {
      button("Save routing settings").click();
    });
    await settle();
    assert.equal(posted[0].model_id, null);
    assert.equal(posted[0].provider_id, "local");
    assert.deepEqual(posted[0].limits, snapshot.decision.limits);
    assert.match(container.textContent!, /Newest admitted receipt/);
    assert.ok(
      container.querySelector('a[href="/history?execution=attention:newest"]'),
    );
    assert.match(container.textContent!, /new-model/);
    assert.doesNotMatch(container.textContent!, /old-model/);
    assert.equal(counts.get("/api/owner/routing/options"), undefined);
    assert.equal(counts.get("/api/owner/generation/options"), undefined);
    rejectSave = true;
    await change(select("Router · decision core"), "typesafe");
    await act(async () => {
      button("Save routing settings").click();
    });
    await settle();
    assert.match(container.textContent!, /Settings changed elsewhere/);
    assert.equal(state!.options.decision.provider_id, "typesafe");
    await act(async () => {
      button("Reload saved routing settings").click();
    });
    await settle();
    assert.equal(state!.options.decision.provider_id, "local");
    await act(async () => root.unmount());
    root = createRoot(container);
    await mount();
    assert.equal(state!.options.decision.enabled, false);
    assert.equal(state!.options.decision.limits.max_cost_usd, 0.01);
    assert.equal(state!.options.decision.model_id, null);
    // Late hydration cannot undo an intentional provider default or limits.
    await act(async () => {
      state!.setOptions((current) => ({
        ...current,
        decision: {
          ...current.decision,
          provider_id: "rules",
          model_id: null,
          limits: { ...current.decision.limits, max_cost_usd: 0.005 },
        },
      }));
    });
    await act(async () => {
      state!.hydrateDecision({
        ...initialDecision,
        provider_id: "typesafe",
        model_id: "jev-1.13.0",
        limits: saved.limits,
      });
    });
    assert.equal(state!.options.decision.provider_id, "rules");
    assert.equal(state!.options.decision.model_id, null);
    assert.equal(state!.options.decision.limits.max_cost_usd, 0.005);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = originalFetch;
    dom.window.close();
  }
});
