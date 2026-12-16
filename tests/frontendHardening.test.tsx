import "./station-dom-first.ts";
import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const dom = new JSDOM("<div id='root'></div>", {
  url: "http://localhost/sessions",
  pretendToBeVisual: true,
});
Object.assign(globalThis, {
  React,
  window: dom.window,
  document: dom.window.document,
  location: dom.window.location,
  localStorage: dom.window.localStorage,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  HTMLSelectElement: dom.window.HTMLSelectElement,
  requestAnimationFrame: (f: () => void) => setTimeout(f, 0),
  IS_REACT_ACT_ENVIRONMENT: true,
});

const { routeFromHash } = await import("../web/src/remote/RemotePage");
const { orderSummary } = await import("../web/src/listen");
const { Listening } = await import("../web/src/NowPage");
const { LineList } = await import("../web/src/LineList");
const { default: SessionsPage } = await import("../web/src/SessionsPage");
const { SessionOrderForm } = await import("../web/src/SessionOrderForm");
const { StreamUnavailableError } = await import("../web/src/monitoringEvents");
const { usePrivateRead } = await import("../web/src/usePrivateRead");
const { useRuntimeConnection } =
  await import("../web/src/useRuntimeConnection");
const { setWorkspaceContext } = await import("../web/src/workspaceContext");

type Sent = { method: string; path: string; body: any };

function mockOwner(
  answer: (method: string, path: string, body: any) => unknown,
) {
  const sent: Sent[] = [];
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    sent.push({ method, path, body });
    const value = answer(method, path, body);
    if (value instanceof Response) return value;
    return new Response(JSON.stringify(value ?? {}), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return sent;
}

const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 40));
  });

async function mount(element: React.ReactElement) {
  document.body.innerHTML = "<div id='root'></div>";
  const root = createRoot(document.getElementById("root")!);
  await act(async () => root.render(element));
  await settle();
  return root;
}

test("routeFromHash tolerates malformed percent-encoding without throwing", () => {
  assert.deepEqual(routeFromHash("#runs/bad%E0%A4%A"), {
    tab: "runs",
    run: "bad%E0%A4%A",
  });
  assert.deepEqual(routeFromHash("#runs/run%2F1"), {
    tab: "runs",
    run: "run/1",
  });
});

test("StreamUnavailableError distinguishes permanent 403 from transient 503", () => {
  const forbidden = new StreamUnavailableError("loopback only", true);
  const unavailable = new StreamUnavailableError("service restarting", false);
  assert.equal(forbidden.permanent, true);
  assert.equal(unavailable.permanent, false);
});

test("orderSummary reports held live-window lease_seconds when present", () => {
  const rows = orderSummary({
    title: "Evening watch",
    sources: { radio: { stations: ["nts-1"] } },
    timing: { form: "bounded", hours: 1.5 },
    listening: { preset: "general" },
    recursion: {
      enabled: true,
      decider: "akouo",
      context: "workspace",
      lease_seconds: 120,
    },
    relay: "settings",
  });
  const recRow = rows.find(([k]) => k === "Recursion");
  assert.ok(recRow, "Recursion summary row");
  assert.match(recRow[1], /120 s live lease/);
  assert.match(recRow[1], /workspace context/);
});

test("Listening hides Skip this audio for programs and respects sessionsHref", async () => {
  const root = await mount(
    <Listening
      line={{
        contract: "khipu/line/v1",
        transport: "running",
        current: {
          kind: "program",
          id: "prog-1",
          step: 1,
        },
        waiting: [],
        yielded: [],
        background: null,
        agenda: [],
        settled: [],
        elsewhere: [],
      }}
      session={null}
      onChanged={() => {}}
      sessionsHref="#session"
    />,
  );
  try {
    const buttons = [...document.querySelectorAll("button")].map((b) =>
      b.textContent?.trim(),
    );
    assert.ok(!buttons.includes("Skip this audio"));
    const monitorLink = document.querySelector('a[href="/monitor"]');
    assert.ok(monitorLink, "program links to /monitor");
  } finally {
    await act(async () => root.unmount());
  }

  const idleRoot = await mount(
    <Listening
      line={{
        contract: "khipu/line/v1",
        transport: "running",
        current: null,
        waiting: [],
        yielded: [],
        background: null,
        agenda: [],
        settled: [],
        elsewhere: [],
      }}
      session={null}
      onChanged={() => {}}
      sessionsHref="#session"
    />,
  );
  try {
    const sessionLink = document.querySelector('a[href="#session"]');
    assert.ok(sessionLink, "idle Remote links to #session");
  } finally {
    await act(async () => idleRoot.unmount());
  }
});

test("LineList enables Next on index 0 when yielded sessions exist", async () => {
  const root = await mount(
    <LineList
      line={{
        contract: "khipu/line/v1",
        transport: "running",
        current: null,
        waiting: [
          {
            id: "lq_1",
            kind: "listening",
            state: "waiting",
            next: false,
            summary: { label: "Waiting run" },
            created_at: "2026-12-01T00:00:00Z",
          },
        ],
        yielded: [{ id: "sess_1", title: "Paused session" }],
        background: null,
        agenda: [],
        settled: [],
        elsewhere: [],
      }}
      onChanged={() => {}}
    />,
  );
  try {
    const nextButton = [...document.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Next",
    );
    assert.ok(nextButton, "Next button rendered");
    assert.equal(nextButton.disabled, false);
  } finally {
    await act(async () => root.unmount());
  }
});

test("SessionsPage lazy-loads decisions and offers Continue/Close on interrupted sessions", async () => {
  const original = globalThis.fetch;
  const sent = mockOwner((method, path) => {
    if (path === "/api/owner/sessions") {
      return {
        sessions: [
          {
            id: "sess_int_1",
            title: "Cut session",
            state: "interrupted",
            windows: 2,
            sounds: 1,
            failed: 0,
            order: {
              title: "Cut session",
              sources: { radio: { stations: ["nts-1"] } },
              timing: { form: "bounded", hours: 1 },
              listening: { preset: "general" },
              recursion: { enabled: true, decider: "akouo" },
              relay: "settings",
            },
            started_at: "2026-12-01T00:00:00Z",
          },
        ],
      };
    }
    if (path === "/api/owner/sessions/ceilings") {
      return {
        revision: 0,
        session_hours: 8,
        disk_floor_gib: 5,
        memory_give_up_minutes: 15,
      };
    }
    if (
      path === "/api/owner/sessions/sess_int_1/continue" &&
      method === "POST"
    ) {
      return { id: "sess_int_1", state: "listening" };
    }
    if (path === "/api/owner/sessions/sess_int_1/decisions") {
      return { moves: [] };
    }
    return {};
  });
  const root = await mount(<SessionsPage />);
  try {
    assert.equal(
      sent.filter((s) => s.path.endsWith("/decisions")).length,
      0,
      "decisions are not fetched before expanding details",
    );
    const continueBtn = [...document.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Continue",
    );
    const closeBtn = [...document.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Close",
    );
    assert.ok(continueBtn, "Continue button present on interrupted session");
    assert.ok(closeBtn, "Close button present on interrupted session");
    await act(async () => continueBtn.click());
    await settle();
    assert.ok(
      sent.some(
        (s) =>
          s.method === "POST" &&
          s.path === "/api/owner/sessions/sess_int_1/continue",
      ),
      "Continue posts to /continue",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("SessionOrderForm parses comma decimals and submits held live-window lease_seconds", async () => {
  const original = globalThis.fetch;
  const sent = mockOwner((method, path) => {
    if (path === "/api/owner/control/state") {
      return { presets: [{ id: "general", name: "General" }] };
    }
    if (path === "/api/owner/pools") {
      return { pools: [] };
    }
    if (path === "/api/owner/control/circuit/stations") {
      return {
        stations: [
          {
            id: "nts-1",
            name: "NTS 1",
            place: "London",
            analysis: true,
          },
        ],
      };
    }
    if (path === "/api/owner/routing/options") {
      return { providers: [] };
    }
    if (path === "/api/owner/sources/devices") {
      return { devices: [] };
    }
    if (path === "/api/owner/decisions/admissions") {
      return { local_planner: null };
    }
    if (path === "/api/owner/sessions/presets") {
      return { presets: [] };
    }
    if (path === "/api/owner/sessions/preview" && method === "POST") {
      return {
        digest: "sha256:abc",
        order: {},
        workspace: { id: "ws1", slug: "studio" },
        preset: { id: "general", name: "General" },
        sources: {
          stations: ["nts-1"],
          files: 0,
          file_seconds: 0,
          inputs: [],
          cannot: [],
        },
        window_seconds: 10,
        expect: {
          listenings_per_hour: 60,
          listenings: 90,
          disk_bytes: 1024,
          free_bytes: 10_000_000_000,
        },
        ceiling: { hours: 8, applies: "owner" },
        will_not: [],
      };
    }
    return {};
  });
  const root = await mount(<SessionOrderForm />);
  try {
    const stationsSelect = [...document.querySelectorAll("select")].find(
      (s) => s.multiple,
    ) as HTMLSelectElement | undefined;
    assert.ok(sent.some((s) => s.path === "/api/owner/sources/devices"));
    assert.ok(stationsSelect, "stations multi-select rendered");
    await act(async () => {
      stationsSelect.options[0].selected = true;
      stationsSelect.dispatchEvent(
        new dom.window.Event("change", { bubbles: true }),
      );
    });

    const recBox = [
      ...document.querySelectorAll<HTMLInputElement>("input[type='checkbox']"),
    ].find((i) => i.closest("label")?.textContent?.includes("Recursion:"));
    assert.ok(recBox, "recursion toggle rendered");
    await act(async () => recBox.click());
    await settle();

    const leaseSelect = [...document.querySelectorAll("select")].find((s) =>
      [...s.options].some((o) => o.value === "120"),
    ) as HTMLSelectElement | undefined;
    assert.ok(leaseSelect, "held live-window lease select rendered");
    const selectSetter = Object.getOwnPropertyDescriptor(
      dom.window.HTMLSelectElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      selectSetter.call(leaseSelect, "120");
      leaseSelect.dispatchEvent(
        new dom.window.Event("change", { bubbles: true }),
      );
    });

    const hoursInput = [
      ...document.querySelectorAll<HTMLInputElement>("input"),
    ].find((i) => {
      const id = i.getAttribute("id");
      const label = id
        ? document.querySelector(`label[for="${id}"]`)?.textContent
        : i.closest("label")?.textContent;
      return label?.includes("Hours");
    });
    if (hoursInput) {
      const inputSetter = Object.getOwnPropertyDescriptor(
        dom.window.HTMLInputElement.prototype,
        "value",
      )!.set!;
      await act(async () => {
        inputSetter.call(hoursInput, "1,5");
        hoursInput.dispatchEvent(
          new dom.window.Event("input", { bubbles: true }),
        );
        hoursInput.dispatchEvent(
          new dom.window.Event("change", { bubbles: true }),
        );
      });
    }

    const previewBtn = [...document.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "Read the order",
    );
    assert.ok(previewBtn, "preview button present");
    await act(async () => previewBtn.click());
    await settle();

    const previewCall = sent.find(
      (s) => s.method === "POST" && s.path === "/api/owner/sessions/preview",
    );
    assert.ok(previewCall, "preview request sent");
    assert.equal(previewCall.body.order.recursion.lease_seconds, 120);
    if (hoursInput) assert.equal(previewCall.body.order.timing.hours, 1.5);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("usePrivateRead shared read hands off options after first subscriber unmounts", async () => {
  let calls = 0;
  let secondRefresh: (() => void) | null = null;
  function Reader({
    tag,
    onRefresh,
  }: {
    tag: string;
    onRefresh?: (fn: () => void) => void;
  }) {
    const state = usePrivateRead({
      key: "shared-handoff-key",
      poll: false,
      load: async () => {
        calls += 1;
        return { tag, calls };
      },
    });
    if (onRefresh) onRefresh(state.refresh);
    return (
      <span>
        {state.value ? `${state.value.tag}:${state.value.calls}` : "..."}
      </span>
    );
  }
  function Harness({ showFirst }: { showFirst: boolean }) {
    return (
      <div>
        {showFirst && <Reader tag="first" />}
        <Reader tag="second" onRefresh={(fn) => (secondRefresh = fn)} />
      </div>
    );
  }
  const root = await mount(<Harness showFirst={true} />);
  try {
    assert.equal(calls, 1);
    await act(async () => root.render(<Harness showFirst={false} />));
    await settle();
    assert.ok(secondRefresh);
    await act(async () => secondRefresh!());
    await settle();
    assert.equal(calls, 2);
    assert.match(document.body.textContent ?? "", /second:2/);
  } finally {
    await act(async () => root.unmount());
  }
});

test("useRuntimeConnection retains lastValue on transient connection error while clearing value", async () => {
  const original = globalThis.fetch;
  setWorkspaceContext(null);
  let fail = false;
  let retryFn: (() => void) | null = null;
  globalThis.fetch = (async () => {
    if (fail) throw new TypeError("network down");
    return new Response(
      JSON.stringify({
        dashboard: true,
        owner_controls: true,
        intake: true,
        ingress: "loopback",
        workspace_mode: "workspace",
        workspace: {
          id: "ws1",
          slug: "studio",
          name: "Studio",
          kind: "project",
          generation: "gen-1",
        },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  }) as typeof fetch;

  const stateRef: {
    current: ReturnType<typeof useRuntimeConnection> | null;
  } = { current: null };
  function Probe() {
    stateRef.current = useRuntimeConnection();
    retryFn = stateRef.current.retry;
    return <span>{stateRef.current.value?.workspace?.name ?? "none"}</span>;
  }
  const root = await mount(<Probe />);
  try {
    assert.equal(stateRef.current?.value?.workspace?.name, "Studio");
    assert.equal(stateRef.current?.lastValue?.workspace?.name, "Studio");
    fail = true;
    await act(async () => retryFn!());
    await settle();
    assert.equal(stateRef.current?.value, null, "desktop value fails closed");
    assert.equal(stateRef.current?.error?.kind, "connection");
    assert.equal(
      stateRef.current?.lastValue?.workspace?.name,
      "Studio",
      "lastValue preserved for Remote reconnect banner",
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});
