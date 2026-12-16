import "./station-dom-first.ts";
import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const dom = new JSDOM("<div id='root'></div>", {
  url: "http://localhost/now",
  pretendToBeVisual: true,
});
Object.assign(globalThis, {
  React,
  window: dom.window,
  document: dom.window.document,
  location: dom.window.location,
  localStorage: dom.window.localStorage,
  Event: dom.window.Event,
  HTMLElement: dom.window.HTMLElement,
  requestAnimationFrame: (f: () => void) => setTimeout(f, 0),
  IS_REACT_ACT_ENVIRONMENT: true,
});
const { default: NowPage, Listening } = await import("../web/src/NowPage");
const { SessionOrderForm } = await import("../web/src/SessionOrderForm");
const { RelayPanel } = await import("../web/src/RelayPanel");
const { SessionDecisions } = await import("../web/src/SessionDecisions");

type Sent = { method: string; path: string; body: any };

function owner(answer: (method: string, path: string, body: any) => unknown) {
  const sent: Sent[] = [];
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    sent.push({ method, path, body });
    const value = answer(method, path, body);
    const status = value instanceof Response ? 0 : 200;
    if (value instanceof Response) return value;
    return new Response(JSON.stringify(value ?? {}), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return sent;
}

const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });

async function mount(element: React.ReactElement) {
  document.body.innerHTML = "<div id='root'></div>";
  const root = createRoot(document.getElementById("root")!);
  await act(async () => root.render(element));
  await settle();
  return root;
}

const button = (text: string) => {
  const found = [...document.querySelectorAll("button")].find(
    (b) => b.textContent?.trim() === text,
  );
  assert.ok(found, `a button "${text}"`);
  return found as HTMLButtonElement;
};

const SESSION = {
  id: "ses_" + "a".repeat(24),
  title: "Field, at night",
  state: "listening",
  windows: 4,
  sounds: 2,
  failed: 0,
  order: {
    title: "Field, at night",
    sources: { pools: [{ pool: "field" }] },
    timing: { form: "open" },
    listening: { preset: "whole" },
  },
};
const LINE = {
  contract: "khipu/listening-line/v1",
  transport: "running",
  current: {
    kind: "session",
    id: SESSION.id,
    run: "window-four",
    title: SESSION.title,
    background: false,
    yielding: false,
    state: "listening",
    current: {
      label: "rain-roof.wav",
      source: "folder:" + "f".repeat(64),
      window: 4,
      of: 11,
    },
  },
  waiting: [
    {
      id: "lq_one",
      kind: "listening",
      state: "waiting",
      next: false,
      summary: { label: "Take 12.m4a" },
      origin: { ingress: "tailnet", device_label: "pocket" },
    },
    {
      id: "lq_two",
      kind: "session",
      state: "waiting",
      next: false,
      summary: { label: "Three hours of the field", timing: "bounded" },
      origin: { agent: "agent:arpa" },
    },
  ],
  yielded: [],
  background: null,
  agenda: [],
  settled: [],
  elsewhere: [],
};
const BRIEF = {
  session: SESSION.id,
  state: "listening",
  heard: { sounds: 2, windows: 4, by_source: [] },
  moves: [{ move: 4, source: "folder:" + "f".repeat(64), status: "complete" }],
  remaining: { seconds: null, sounds: null },
  elapsed_seconds: 600,
};

test("An open skip confirmation never transfers to the next audio window", async () => {
  const original = globalThis.fetch;
  const sent = owner(() => ({}));
  const render = (run: string) => (
    <Listening
      line={{ ...LINE, current: { ...LINE.current, run } } as any}
      session={SESSION as any}
      onChanged={() => {}}
    />
  );
  const root = await mount(render("window-four"));
  try {
    await act(async () => button("Skip this audio").click());
    assert.ok(document.querySelector("dialog"));
    await act(async () => root.render(render("window-five")));
    assert.equal(document.querySelector("dialog"), null);
    assert.equal(sent.length, 0);
    await act(async () => button("Skip this audio").click());
    await act(async () => button("Skip").click());
    await settle();
    assert.deepEqual(
      sent.map((s) => s.body),
      [{ session: SESSION.id, run: "window-five" }],
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("Now says what is heard, what waits, and skips only after asking", async () => {
  const original = globalThis.fetch;
  const sent = owner((method, path) =>
    path === "/api/owner/line"
      ? LINE
      : path.endsWith("/brief")
        ? BRIEF
        : path.startsWith("/api/owner/sessions/")
          ? SESSION
          : {},
  );
  const root = await mount(<NowPage />);
  try {
    const text = document.body.textContent ?? "";
    assert.ok(text.includes("rain-roof.wav"));
    assert.ok(text.includes("window 4 of 11"));
    assert.ok(text.includes("Take 12.m4a") && text.includes("from pocket"));
    assert.ok(text.includes("ordered by arpa"));
    assert.ok(text.includes("2 sounds · 4 windows"));
    // A file's path never shows: a move names its kind.
    assert.ok(!text.includes("f".repeat(64)) && text.includes("a pool's file"));
    await act(async () => button("Skip this audio").click());
    assert.equal(
      sent.filter((s) => s.path === "/api/owner/line/skip").length,
      0,
    );
    assert.ok(
      document
        .querySelector("dialog")
        ?.textContent?.includes("Skip this audio?"),
    );
    await act(async () => button("Skip").click());
    await settle();
    assert.equal(
      sent.filter(
        (s) => s.method === "POST" && s.path === "/api/owner/line/skip",
      ).length,
      1,
    );
    assert.deepEqual(sent.find((s) => s.path.endsWith("/line/skip"))?.body, {
      session: SESSION.id,
      run: "window-four",
    });
    // Removing an item asks too, then cancels that item.
    await act(async () => button("Remove").click());
    await act(async () =>
      [...document.querySelectorAll("dialog button.danger")]
        .at(-1)!
        .dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true })),
    );
    await settle();
    assert.ok(
      sent.some(
        (s) =>
          s.method === "POST" && s.path === "/api/owner/line/lq_one/cancel",
      ),
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

const PREVIEW = {
  digest: "sha256:" + "1".repeat(64),
  workspace: { id: "ws", slug: "testing" },
  preset: { id: "whole", name: "Whole" },
  sources: { stations: [], files: 2, file_seconds: 40, inputs: [], cannot: [] },
  window_seconds: 60,
  expect: {
    listenings_per_hour: 41,
    listenings: 2,
    disk_bytes: 1_900_000_000,
    free_bytes: 1e12,
  },
  ceiling: { hours: 24, applies: "session" },
  will_not: [],
};

function formOwner(direction: unknown = null) {
  return owner((method, path, body) => {
    if (path === "/api/owner/control/state")
      return { presets: [{ id: "whole", name: "Whole" }] };
    if (path === "/api/owner/pools")
      return { pools: [{ id: "field", name: "Field", files: 2 }] };
    if (path === "/api/owner/control/circuit/stations") return { stations: [] };
    if (path === "/api/owner/sessions/presets") return { presets: [] };
    if (path === "/api/owner/sessions/preview")
      return { ...PREVIEW, order: body.order };
    if (path === "/api/owner/direction") return direction;
    if (path === "/api/owner/line" && method === "POST")
      return { id: "lq_new", kind: "session", state: "waiting", next: false };
    return {};
  });
}

test("the form reads an order, shows it, and only Put in line places it", async () => {
  const original = globalThis.fetch;
  const sent = formOwner();
  const root = await mount(<SessionOrderForm workspace="testing" />);
  try {
    const pool = [...document.querySelectorAll("label")].find((l) =>
      l.textContent?.includes("Pool Field"),
    )!;
    await act(async () =>
      (pool.querySelector("input") as HTMLInputElement).click(),
    );
    await act(async () => button("Read the order").click());
    await settle();
    const preview = sent.find((s) => s.path === "/api/owner/sessions/preview")!;
    assert.deepEqual(preview.body.order.sources.pools, [{ pool: "field" }]);
    assert.equal(preview.body.order.listening.preset, "whole");
    assert.equal(sent.filter((s) => s.path === "/api/owner/line").length, 0);
    const text = document.body.textContent ?? "";
    assert.ok(
      text.includes("~41 listenings an hour") && text.includes("1.9 GB"),
    );
    await act(async () => button("Put in line").click());
    await settle();
    const placed = sent.find(
      (s) => s.method === "POST" && s.path === "/api/owner/line",
    )!;
    assert.equal(placed.body.kind, "session");
    assert.equal(placed.body.digest, PREVIEW.digest);
    assert.equal(placed.body.proposed, undefined);
    assert.ok(document.body.textContent?.includes("It is in the line"));
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("a sentence the planner could not read shows its problems and offers no start", async () => {
  const original = globalThis.fetch;
  const sent = formOwner({
    sentence: "escucha la pool que no existe",
    order: { title: "x" },
    digest: null,
    valid: false,
    problems: ["pool nowhere is not in this workspace"],
    unplaced: ["que no existe"],
    assumed: ["the first preset"],
    proposed: { by: "local_planner", sentence_sha256: "2".repeat(64) },
  });
  const root = await mount(<SessionOrderForm />);
  try {
    await act(async () => button("In words").click());
    const area = document.querySelector("textarea")!;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        dom.window.HTMLTextAreaElement.prototype,
        "value",
      )!.set!;
      setter.call(area, "escucha la pool que no existe");
      area.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    await act(async () => button("Read it as an order").click());
    await settle();
    assert.ok(sent.some((s) => s.path === "/api/owner/direction"));
    const text = document.body.textContent ?? "";
    assert.ok(text.includes("pool nowhere is not in this workspace"));
    assert.ok(
      text.includes("que no existe") && text.includes("the first preset"),
    );
    assert.ok(
      ![...document.querySelectorAll("button")].some(
        (b) => b.textContent === "Put in line",
      ),
    );
    assert.ok(!sent.some((s) => s.path === "/api/owner/sessions/preview"));
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("the relay panel saves with the revision it read and names every hand-off's state", async () => {
  const original = globalThis.fetch;
  const state = {
    contract: "khipu/relay-state/v1",
    settings: {
      contract: "khipu/relay-settings/v1",
      revision: 4,
      enabled: false,
      enabled_at: null,
      address: "http://127.0.0.1:5320/sessions",
      credential: null,
      reviewer_group: null,
      hand: {
        chains: true,
        accounts: true,
        moves: true,
        reports: true,
        persons_notes: true,
        audio: {
          radio: "never",
          pools: "as_folder",
          remote: "as_released",
          inputs: "as_session",
        },
      },
    },
    receiver: { at: "2026-11-30T22:00:00Z", answered: true, reason: null },
    handoffs: [
      {
        session: "ses_" + "b".repeat(24),
        state: "handed",
        reason: null,
        closed_at: null,
        attempts: 1,
        receipt: "rcpt_x",
        settings_revision: 3,
      },
      {
        session: "ses_" + "c".repeat(24),
        state: "failed",
        reason: "The receiver is not there",
        closed_at: null,
        attempts: 9,
        receipt: null,
        settings_revision: 3,
      },
      {
        session: "ses_" + "e".repeat(24),
        state: "handed",
        reason: null,
        closed_at: null,
        attempts: 1,
        receipt: "rcpt_y",
        settings_revision: 3,
        woven: false,
        weave_reason: "AdapterError: not a verified editorial publication",
      },
      {
        session: "ses_" + "d".repeat(24),
        state: "private",
        reason: "Marked private",
        closed_at: null,
        attempts: 0,
        receipt: null,
        settings_revision: 3,
      },
    ],
    not_built: ["Parts of a long session and live hand-offs are not built."],
  };
  const sent = owner(() => state);
  const root = await mount(<RelayPanel />);
  try {
    const text = document.body.textContent ?? "";
    assert.ok(text.includes("Handed") && text.includes("receipt rcpt_x"));
    assert.ok(
      text.includes("Failed") && text.includes("The receiver is not there"),
    );
    assert.ok(text.includes("Private: not handed"));
    assert.ok(
      text.includes("Handed, not woven") &&
        text.includes(
          "receipt rcpt_y · AdapterError: not a verified editorial publication",
        ),
    );
    assert.ok(text.includes("never leaves this computer"));
    const on = [...document.querySelectorAll("label")].find((l) =>
      l.textContent?.includes("Hand every session"),
    )!;
    await act(async () =>
      (on.querySelector("input") as HTMLInputElement).click(),
    );
    await settle();
    const put = sent.find((s) => s.method === "PUT")!;
    assert.equal(put.path, "/api/owner/relay/settings");
    assert.deepEqual(put.body, {
      changes: { enabled: true },
      expected_revision: 4,
    });
    await act(async () => button("Hand it again").click());
    await settle();
    assert.ok(
      sent.some(
        (s) =>
          s.method === "POST" &&
          s.path === `/api/owner/relay/sessions/ses_${"c".repeat(24)}/hand`,
      ),
    );
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("a person marks a decision kept or names the move they would choose, and exports them", async () => {
  const original = globalThis.fetch;
  const decisions = [
    {
      id: "dec_1",
      step: 1,
      offered: [
        { id: "c1", action: "switch_source", label: "station b" },
        { id: "c2", action: "new_fragment", label: "a new window here" },
      ],
      chosen: "c1",
      decider: { kind: "decider", provider: "akouo" },
      mark: null,
    },
  ];
  const sent = owner((method, path) =>
    path.endsWith("/decisions")
      ? { decisions }
      : path === "/api/owner/decisions/export"
        ? { name: "decisions.jsonl", lines: 1 }
        : {},
  );
  const root = await mount(
    <SessionDecisions session={"ses_" + "e".repeat(24)} />,
  );
  try {
    assert.ok(document.body.textContent?.includes("station b"));
    const select = document.querySelector("select")!;
    await act(async () => {
      select.value = "c2";
      select.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
    });
    await settle();
    const mark = sent.find((s) => s.method === "PUT")!;
    assert.equal(mark.path, "/api/owner/decisions/dec_1/mark");
    assert.deepEqual(mark.body, { mark: "would_choose", candidate: "c2" });
    await act(async () => button("Export these decisions").click());
    await settle();
    const exported = sent.find(
      (s) => s.path === "/api/owner/decisions/export",
    )!;
    assert.deepEqual(exported.body, { session: "ses_" + "e".repeat(24) });
    assert.ok(document.body.textContent?.includes("Exported 1 decision"));
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
  }
});

test("a hidden tab stops reading the line and reads it again when shown", async () => {
  const { useNow } = await import("../web/src/NowPage");
  const sent = owner((_m, path) =>
    path === "/api/owner/line"
      ? {
          contract: "khipu/listening-line/v1",
          current: null,
          waiting: [],
          yielded: [],
          agenda: [],
          settled: [],
          elsewhere: [],
        }
      : {},
  );
  let state: "visible" | "hidden" = "visible";
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  function Probe() {
    useNow(20);
    return null;
  }
  const root = await mount(<Probe />);
  try {
    const reads = () => sent.filter((s) => s.path === "/api/owner/line").length;
    assert.ok(reads() >= 1, "it reads while shown");
    state = "hidden";
    await settle();
    const hiddenAt = reads();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 120));
    });
    assert.equal(reads(), hiddenAt, "nothing is read while hidden");
    state = "visible";
    await act(async () => {
      document.dispatchEvent(new dom.window.Event("visibilitychange"));
    });
    await settle();
    assert.ok(reads() > hiddenAt, "it reads again as soon as it is shown");
  } finally {
    await act(async () => root.unmount());
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
  }
});
