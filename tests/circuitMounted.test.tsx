import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { KhipuProvider, useKhipu } from "../web/src/KhipuContext";
import { CircuitGroup, CircuitPath } from "../web/src/CircuitPanel";
import { circuitSettings, initialCircuit } from "../web/src/circuit";
import {
  defaultAttention,
  defaultBoundaries,
} from "../web/src/AttentionControls";

test("a circuit's settings keep the run contract's bounds", () => {
  const value = circuitSettings({
    stations: ["a", "b", "a"],
    dwell_min: 5,
    dwell_max: 2,
    cooldown: 99,
    max_depth: -1,
    session_windows: 9000,
    session_hours: 80,
    score: null,
  });
  assert.deepEqual(value.stations, ["a", "b"]);
  assert.equal(value.dwell_min, 5);
  assert.equal(value.dwell_max, 5, "dwell_max is at least dwell_min");
  assert.equal(value.cooldown, 64);
  assert.equal(value.max_depth, 0);
  assert.equal(value.session_windows, 5000);
  assert.equal(value.session_hours, 72);
  assert.ok(!("score" in value), "an edited circuit carries no score");
  assert.deepEqual(circuitSettings(undefined), initialCircuit);
});

const station = (id: string, extra: object = {}) => ({
  id,
  name: id.replace("locustream_", "mic "),
  place: "Acra, USA",
  time_zone: "America/New_York",
  kind: "environmental",
  state: "admitted",
  tier: "R1",
  checked_at: "2026-11-13",
  analysis: true,
  analysis_reason: null,
  capture: true,
  capture_reason: null,
  lease: true,
  lease_reason: null,
  lease_seconds: 1800,
  publication: true,
  ...extra,
});

function setup(url: string) {
  const dom = new JSDOM("<div id='root'></div>", {
    url,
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
  return dom;
}

const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 400));
  });

test("the Circuit group lists stations, edits the run's circuit and says what it will do", async () => {
  setup("http://localhost/stack/routing");
  const previews: { circuit?: { stations?: string[] } }[] = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    const path = String(input);
    let value: unknown = {};
    if (path.endsWith("/control/circuit/stations"))
      value = {
        contract: "khipu/circuit-stations/v1",
        oida_connected: true,
        stations: [
          station("locustream_1010"),
          station("locustream_274", {
            lease: false,
            lease_reason: "no lease declared",
          }),
          station("kexp", {
            state: "candidate",
            tier: "R3",
            analysis: false,
            analysis_reason: "KEXP: the terms ask before analysis.",
            capture: false,
            lease: false,
          }),
        ],
      };
    else if (path.endsWith("/control/plan/preview")) {
      const body = JSON.parse(String(init?.body));
      previews.push(body);
      value = {
        status: "admissible",
        circuit: {
          contract: "khipu/circuit-readiness/v1",
          status: body.decision?.enabled ? "limited" : "refused",
          cannot: body.decision?.enabled
            ? []
            : [
                "Decision routing is off: a circuit runs only in a routed loop.",
              ],
          will_not: ["No window is held for mic 274."],
          stations: [],
        },
      };
    }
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
  const container = document.getElementById("root")!;
  const root = createRoot(container);
  try {
    await act(async () => {
      root.render(
        <KhipuProvider>
          <Probe />
          <CircuitGroup connected />
        </KhipuProvider>,
      );
    });
    await settle();
    const rows = [...container.querySelectorAll(".circuit-stations tbody tr")];
    assert.equal(rows.length, 3);
    assert.match(
      rows[0].textContent!,
      /R1 · admitted.*capturable.*held up to 30 min/,
    );
    assert.match(rows[1].textContent!, /not held/);
    const kexp = container.querySelector<HTMLInputElement>(
      '[aria-label="kexp in the circuit"]',
    )!;
    assert.equal(
      kexp.disabled,
      true,
      "a station whose terms refuse analysis cannot be chosen",
    );
    assert.match(
      container.querySelector(".circuit-readiness")!.textContent!,
      /No circuit/,
    );
    await act(async () => {
      container
        .querySelector<HTMLButtonElement>(
          '[aria-label="Run new loops as a circuit"]',
        )!
        .click();
    });
    await act(async () => {
      container
        .querySelector<HTMLInputElement>(
          '[aria-label="mic 1010 in the circuit"]',
        )!
        .click();
    });
    await settle();
    assert.deepEqual(state!.options.circuit?.stations, ["locustream_1010"]);
    assert.equal(state!.options.circuit?.enabled, true);
    const readiness = container.querySelector(
      ".circuit-group .circuit-readiness",
    )!;
    assert.equal(readiness.getAttribute("data-status"), "refused");
    assert.match(readiness.textContent!, /cannot run.*Decision routing is off/);
    assert.ok(
      previews.at(-1)?.circuit?.stations?.includes("locustream_1010"),
      "readiness is asked of the run as it would start",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = originalFetch;
  }
});

test("History reads a chain's circuit: moves, held windows and the run memory", async () => {
  setup("http://localhost/history");
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const path = String(input);
    let value: unknown = {};
    if (path.endsWith("/reasoning/chains/c1/circuit"))
      value = {
        contract: "khipu/circuit-chain/v1",
        chain_id: "c1",
        status: "complete",
        rules: { pattern: "daylight", dwell_min: 1, dwell_max: 3, cooldown: 3 },
        score: null,
        memory: {
          session_id: "ses",
          revision: 4,
          unsynced: false,
          listenings: 4,
          windows: 2,
          current_source: "x",
        },
        moves: [
          {
            index: 0,
            at: "t",
            action: "relisten",
            status: "complete",
            move: "relisten_same",
            layer: "focused",
            depth: 0,
            ear: "signal-inspection-listening",
            confidence: "high",
            decider: "akouo",
            reasoning: "Focus with the primary ear.",
            alternative_reading: "As music.",
            station: "locustream_1010",
            station_label: "acra",
            route: "signal",
            listening_mode: null,
            model: "instruct",
            held: true,
            released: null,
            record_id: "akm_2",
            from_record_id: "akm_1",
            sounding: null,
          },
        ],
        counts: { relisten_same: 1 },
        held_windows: [
          {
            sha256: "a",
            status: "released",
            reason: "moved",
            listenings: 2,
            audio_deleted: true,
            ended_at: "t",
          },
        ],
        station_failures: [],
        not_offered: [],
        ended: { step_bound: true, session_bound: false, reason: null },
        session: null,
      };
    else if (path.endsWith("/memory/runs/ses"))
      value = {
        contract: "khipu/run-memory-view/v1",
        session_id: "ses",
        memory: {
          revision: 4,
          totals: { windows: 4, steps: 3 },
          sources: { a: {}, b: {} },
        },
        steps: [],
        navigator: "http://127.0.0.1:8866/?tab=runs&run=ses",
      };
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  const container = document.getElementById("root")!;
  const root = createRoot(container);
  try {
    await act(async () => root.render(<CircuitPath chainId="c1" />));
    await settle();
    const row = container.querySelector(".circuit-moves tbody tr")!;
    const cells = [...row.querySelectorAll("td")].map((c) => c.textContent);
    assert.match(cells[1]!, /Heard the window again.*held window/);
    assert.deepEqual(cells.slice(2, 7), [
      "focused",
      "signal inspection",
      "high",
      "akouo",
      "acra",
    ]);
    assert.match(
      cells[7]!,
      /Focus with the primary ear.*Alternative: As music\./,
    );
    assert.match(container.textContent!, /2 new windows, 4 listenings/);
    assert.match(container.textContent!, /every one deleted at its end/);
    assert.equal(
      container.querySelector<HTMLAnchorElement>(".circuit-memory a")!.href,
      "http://127.0.0.1:8866/?tab=runs&run=ses",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = originalFetch;
  }
});

test("Routing opened first loads the situated settings itself and shows the Circuit group", async () => {
  setup("http://localhost/stack/routing");
  const { RoutingPanel } = await import("../web/src/RoutingPanel");
  const asked: string[] = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const path = String(input);
    asked.push(path);
    let value: unknown = {};
    if (path.endsWith("/api/owner/reasoning/config"))
      value = {
        enabled: false,
        provider_id: "local_structured",
        model_id: null,
        context: { sound: false, memories: false, web: false },
        attention: defaultAttention,
        boundaries: defaultBoundaries,
        relistening: { enabled: false, modalities: [] },
        rules: {
          autonomous: true,
          loop: true,
          relisten: "gaps",
          relisten_route: "basic",
          continuation: "relations",
          branch: false,
          generate: true,
          max_steps: 12,
          max_relistens: 4,
          max_branches: 1,
          max_generations: 2,
          generation_model: "sm-sfx",
          generation_seconds: 10,
        },
      };
    else if (path.endsWith("/control/circuit/stations"))
      value = {
        contract: "khipu/circuit-stations/v1",
        oida_connected: true,
        stations: [],
      };
    else if (path.endsWith("/routing/costs"))
      value = {
        config: { workspace_ceiling_usd: null, prices: [] },
        committed_usd: 0,
        unpriced_attempts: 0,
      };
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  const container = document.getElementById("root")!;
  const root = createRoot(container);
  try {
    await act(async () => {
      root.render(
        <KhipuProvider>
          <RoutingPanel connected />
        </KhipuProvider>,
      );
    });
    await settle();
    assert.ok(asked.some((p) => p.endsWith("/api/owner/reasoning/config")));
    assert.ok(!/Loading routing settings/.test(container.textContent!));
    assert.ok(
      container.querySelector(".circuit-group"),
      "the Circuit group is shown",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = originalFetch;
  }
});
