import "./station-dom-first.ts";
import React, { act, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import { test } from "node:test";
import { PrivateRead, PRIVATE_LEASE_MS } from "../web/src/privateRead.ts";
import { requestBytes, captureKeepaliveCleanup } from "../web/src/api.ts";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";
import { useKhipuFeed } from "../web/src/useKhipuFeed.ts";
import { refreshRuntime } from "../web/src/runtime.ts";
import { CHANGE_CONTRACT } from "../web/src/monitoringEvents.ts";

import { registerHooks } from "node:module";
// CSS belongs to Vite/browser rendering; Node's mounted DOM checks inspect behavior only.
registerHooks({
  load(url, context, next) {
    return url.endsWith(".css")
      ? { format: "module", source: "", shortCircuit: true }
      : next(url, context);
  },
});
const { EvidenceInspector } = await import("../web/src/EvidenceInspector.tsx");
const { HistoryRecords } = await import("../web/src/HistoryRecords.tsx");
const { HistoryPage } = await import("../web/src/HistoryPage.tsx");
const { SessionHistory } = await import("../web/src/SessionHistory.tsx");
const { AudioJukebox, useAudioLibrary } =
  await import("../web/src/AudioLibrary.tsx");
const { ExportAuditum } = await import("../web/src/ExportAuditum.tsx");
const { SpectralGeneration } =
  await import("../web/src/SpectralGeneration.tsx");
const { MemoryPanel } = await import("../web/src/MemoryPanel.tsx");
const { default: ObservatoryPage } =
  await import("../web/src/ObservatoryPage.tsx");
const { MonitoringPanel } = await import("../web/src/MonitoringPanel.tsx");
const { AcousticSearch } = await import("../web/src/AcousticSearch.tsx");
const { ResearchArtifacts, ResearchPanel } =
  await import("../web/src/ResearchPanel.tsx");
const { Microphone } = await import("../web/src/SourcesPanel.tsx");
const { KhipuProvider, useKhipu } = await import("../web/src/KhipuContext.tsx");

Object.assign(globalThis, { React });
const settle = async () => {
  for (let i = 0; i < 40; i++) await Promise.resolve();
};
const answer = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
const workspace = {
  id: "ws_testing",
  slug: "testing",
  name: "Testing",
  kind: "testing" as const,
  generation: "g1",
};
const card = {
  akousma_id: "record",
  summary: "PRIVATE_CANARY",
  created_at: "2026-09-30T12:00:00Z",
  source_type: "fixture",
  listener_types: [],
  duration_seconds: null,
  auditum_contract: "fixture",
  origin: "fixture",
  listening_count: 1,
  distinct_listener_count: 1,
};
const record = {
  card,
  record: {
    summary: card.summary,
    created_at: card.created_at,
    auditum: { contract: "fixture", listenings: [] },
  },
  replay: { state: "unavailable" },
};
const sound = {
  key: "a".repeat(64),
  sound_id: "sound",
  title: "PRIVATE_CANARY",
  created_at: card.created_at,
  duration: null,
  kind: "generated",
  provider: "fixture",
  model: null,
  parents: [],
  children: [],
  memory_ids: [],
  memory_influences: [
    { record_id: "record", sha256: "b".repeat(64), excerpt: "LINEAGE_CANARY" },
  ],
  seed: null,
  steps: null,
  cfg_scale: null,
  mutation: null,
};

function clock() {
  let now = 0,
    next = 0;
  const timers = new Map<number, { at: number; run: () => void }>();
  const schedule = (run: () => void, ms = 0) => {
    const id = ++next;
    timers.set(id, { at: now + ms, run });
    return id as unknown as ReturnType<typeof setTimeout>;
  };
  const cancel = (id: ReturnType<typeof setTimeout> | undefined) => {
    timers.delete(id as unknown as number);
  };
  const advance = async (ms: number) => {
    const until = now + ms;
    for (;;) {
      const due = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (!due || due[1].at > until) break;
      timers.delete(due[0]);
      now = due[1].at;
      due[1].run();
      await settle();
    }
    now = until;
    await settle();
  };
  return { now: () => now, schedule, cancel, advance, timers };
}

test("a stalled access check expires the retained copy independently of its fresh response", async () => {
  const time = clock();
  const pending: { signal: AbortSignal; resolve: (value: string) => void }[] =
    [];
  const reader = new PrivateRead<string>({
    ...time,
    load: (signal) =>
      new Promise((resolve) => pending.push({ signal, resolve })),
    change: () => {},
  });
  const first = reader.refresh();
  await settle();
  pending[0].resolve("PRIVATE_CANARY");
  await first;
  await time.advance(10000);
  assert.equal(reader.state.value, "PRIVATE_CANARY");
  await time.advance(PRIVATE_LEASE_MS - 10000);
  assert.equal(reader.state.value, null);
  assert.equal(pending[1].signal.aborted, false);
  pending[1].resolve("FRESH_CANARY");
  await settle();
  assert.equal(reader.state.value, "FRESH_CANARY");
  reader.stop();
  assert.equal(time.timers.size, 0);
});

test("failed revalidation clears immediately; a paused snapshot also expires", async () => {
  const time = clock();
  let allowed = true;
  const reader = new PrivateRead<string>({
    ...time,
    load: async () => {
      if (!allowed) throw new Error("Permission withheld");
      return "PRIVATE_CANARY";
    },
    change: () => {},
  });
  await reader.refresh();
  allowed = false;
  await assert.rejects(reader.refresh(), /withheld/);
  assert.equal(reader.state.value, null);
  allowed = true;
  await reader.refresh();
  reader.setPolling(false);
  await time.advance(PRIVATE_LEASE_MS);
  assert.equal(reader.state.value, null);
  reader.stop();
});

async function mount(
  component: React.ReactNode,
  respond: (url: string, options: RequestInit) => Response | Promise<Response>,
  path = "/history",
) {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://khipu.test" + path,
    pretendToBeVisual: true,
  });
  const time = clock();
  const previous = {
    fetch: globalThis.fetch,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    now: Date.now,
    create: URL.createObjectURL,
    revoke: URL.revokeObjectURL,
  };
  Object.assign(globalThis, {
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    history: dom.window.history,
    PopStateEvent: dom.window.PopStateEvent,
    CustomEvent: dom.window.CustomEvent,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  globalThis.setTimeout = time.schedule as typeof setTimeout;
  globalThis.clearTimeout = time.cancel as typeof clearTimeout;
  Date.now = time.now;
  const blobs: Blob[] = [];
  URL.createObjectURL = (blob) => {
    blobs.push(blob as Blob);
    return "blob:fixture";
  };
  URL.revokeObjectURL = () => {};
  dom.window.matchMedia = (query) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {
      return true;
    },
  });
  Object.assign(globalThis, {
    localStorage: dom.window.localStorage,
    matchMedia: dom.window.matchMedia,
  });
  dom.window.HTMLCanvasElement.prototype.getContext = () => null;
  dom.window.HTMLAnchorElement.prototype.click = () => {};
  dom.window.HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  dom.window.HTMLDialogElement.prototype.close = function () {
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent(new dom.window.Event("close"));
  };
  const calls: { url: string; options: RequestInit }[] = [];
  globalThis.fetch = (async (url, options = {}) => {
    calls.push({ url: String(url), options });
    return respond(String(url), options);
  }) as typeof fetch;
  setWorkspaceContext(workspace);
  const root = createRoot(document.getElementById("root")!);
  await act(async () => {
    root.render(component);
    await settle();
  });
  return {
    dom,
    calls,
    blobs,
    async rerender(component: React.ReactNode) {
      await act(async () => {
        root.render(component);
        await settle();
      });
    },
    async advance(ms: number) {
      await act(async () => time.advance(ms));
    },
    async hidden(hidden = true) {
      await act(async () => {
        Object.defineProperty(document, "visibilityState", {
          value: hidden ? "hidden" : "visible",
          configurable: true,
        });
        document.dispatchEvent(new dom.window.Event("visibilitychange"));
        await settle();
      });
    },
    async close() {
      await act(async () => root.unmount());
      setWorkspaceContext(null);
      globalThis.fetch = previous.fetch;
      globalThis.setTimeout = previous.setTimeout;
      globalThis.clearTimeout = previous.clearTimeout;
      Date.now = previous.now;
      URL.createObjectURL = previous.create;
      URL.revokeObjectURL = previous.revoke;
      dom.window.close();
    },
  };
}
const text = () => document.body.textContent ?? "";
async function click(label: string) {
  const button = [...document.querySelectorAll("button")].find(
    (button) => button.textContent?.trim() === label,
  );
  assert.ok(button, `missing button: ${label}`);
  assert.equal(button.disabled, false);
  await act(async () => {
    button.click();
    await settle();
  });
}
async function select(selector: string, value: string) {
  const control = document.querySelector<HTMLSelectElement>(selector)!;
  assert.ok(control);
  await act(async () => {
    control.value = value;
    control.dispatchEvent(new window.Event("change", { bubbles: true }));
    await settle();
  });
}

test("binary exports carry workspace identity, bound bytes, and discard responses after a generation change", async () => {
  let resolve!: (value: Response) => void;
  const h = await mount(<div />, async (url) =>
    url === "/late"
      ? new Promise<Response>((done) => {
          resolve = done;
        })
      : new Response("archive"),
  );
  try {
    assert.equal(
      new TextDecoder().decode(
        await requestBytes("/export", { body: {}, limit: 100 }),
      ),
      "archive",
    );
    assert.deepEqual(
      new Headers(h.calls[0].options.headers).get("X-Khipu-Workspace"),
      workspace.id,
    );
    assert.equal(
      new Headers(h.calls[0].options.headers).get("X-Khipu-Generation"),
      "g1",
    );
    await assert.rejects(
      requestBytes("/export", { body: {}, limit: 2 }),
      /large|exceed|limit/i,
    );
    const late = requestBytes("/late", { body: {} });
    await settle();
    setWorkspaceContext({ ...workspace, generation: "g2" });
    resolve(new Response("LATE"));
    await assert.rejects(late, { name: "AbortError" });
  } finally {
    await h.close();
  }
});

test("microphone keepalive cleanup is sent once with the captured generation", async () => {
  const h = await mount(<div />, () => answer({}));
  try {
    const release = captureKeepaliveCleanup(
      "/api/owner/sources/mic/session/stop",
    );
    setWorkspaceContext({ ...workspace, generation: "g2" });
    release();
    release();
    await settle();
    assert.equal(h.calls.length, 1);
    assert.equal(h.calls[0].options.keepalive, true);
    assert.equal(
      new Headers(h.calls[0].options.headers).get("X-Khipu-Generation"),
      "g1",
    );
    assert.equal(h.calls[0].options.body, "{}");
  } finally {
    await h.close();
  }
});

test("record rows and a mounted inspector clear on withdrawal and hidden pages while filters survive", async () => {
  let allowed = true;
  const h = await mount(
    <>
      <HistoryRecords selected="record" onSelect={() => {}} />
    </>,
    (url) => {
      if (!allowed) return answer({ detail: "Permission withheld" }, 403);
      if (url.includes("/reasoning/"))
        return answer({ chains: [{ id: "attention", origin: "PATH_CANARY" }] });
      if (url.includes("/evidence/"))
        return answer({ detail: "No acoustic fixture" }, 404);
      return url.includes("?")
        ? answer({ records: [card], has_more: false })
        : answer(record);
    },
  );
  try {
    await h.advance(250);
    assert.match(text(), /PRIVATE_CANARY/);
    assert.match(text(), /PATH_CANARY/);
    await input('input[type="search"]', "authored filter");
    await h.advance(250);
    allowed = false;
    await h.advance(10000);
    assert.doesNotMatch(text(), /PRIVATE_CANARY|PATH_CANARY/);
    assert.match(text(), /withheld/);
    assert.equal(
      document.querySelector<HTMLInputElement>('input[type="search"]')!.value,
      "authored filter",
    );
    allowed = true;
    await h.hidden();
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    await h.hidden(false);
    assert.match(text(), /PRIVATE_CANARY/);
    await act(async () => {
      history.pushState(null, "", "/eval");
      window.dispatchEvent(new PopStateEvent("popstate"));
      await settle();
    });
    assert.doesNotMatch(text(), /PRIVATE_CANARY|PATH_CANARY/);
  } finally {
    await h.close();
  }
});

test("completed execution detail keeps checking permissions and its open dialog clears", async () => {
  let allowed = true;
  const h = await mount(
    <SessionHistory
      chosen="run:run"
      onChoose={() => {}}
      onOpenRecord={() => {}}
    />,
    (url) => {
      if (!allowed) return answer({ detail: "Execution withheld" }, 403);
      return url.includes("executions/run/")
        ? answer({
            runs: [
              {
                id: "run",
                status: "complete",
                options: { source: { label: "PRIVATE_CANARY" } },
                results: {},
              },
            ],
          })
        : answer({
            executions: [
              {
                id: "run",
                kind: "run",
                status: "complete",
                title: "PRIVATE_CANARY",
              },
            ],
            has_more: false,
          });
    },
  );
  try {
    assert.match(text(), /PRIVATE_CANARY/);
    await click("Read the whole execution");
    allowed = false;
    await h.advance(10000);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    assert.equal(document.querySelector("dialog"), null);
    assert.ok(
      h.calls.filter((call) => call.url.includes("executions/run/")).length >=
        2,
    );
  } finally {
    await h.close();
  }
});

function Library() {
  const library = useAudioLibrary(0);
  return <AudioJukebox library={library} selected={[]} onSelect={() => {}} />;
}
test("sound lineage uses the current library and disappears with its audio on access failure", async () => {
  let allowed = true;
  const h = await mount(
    <Library />,
    (url) =>
      url.includes("/library")
        ? allowed
          ? answer({ items: [sound] })
          : answer({ detail: "Library withheld" }, 403)
        : answer({}),
    "/stack",
  );
  try {
    await click("0 parents · 1 memories");
    assert.match(text(), /LINEAGE_CANARY/);
    assert.ok(document.querySelector("dialog audio"));
    allowed = false;
    await h.advance(15000);
    assert.doesNotMatch(text(), /PRIVATE_CANARY|LINEAGE_CANARY/);
    assert.equal(document.querySelector("dialog")?.open, false);
    assert.equal(document.querySelector("audio"), null);
  } finally {
    await h.close();
  }
});

test("memory cards and copied modal content clear while authored search survives", async () => {
  let allowed = true;
  const h = await mount(
    <MemoryPanel connected version={0} latestRecord={null} />,
    (url) => {
      if (!allowed) return answer({ detail: "Memory withheld" }, 403);
      if (url.endsWith("/stack"))
        return answer({
          layers: [{ layer: "fixture", text: "STACK_CANARY" }],
          quantitative: [],
          lineage: {},
        });
      if (url.includes("/reasoning/")) return answer({ chains: [] });
      if (url.includes("/evidence/"))
        return answer({ detail: "No acoustic fixture" }, 404);
      return url.includes("?")
        ? answer({ records: [card], has_more: false })
        : answer(record);
    },
    "/stack",
  );
  try {
    assert.match(text(), /PRIVATE_CANARY/);
    await click("PRIVATE_CANARY");
    assert.ok(document.querySelector("dialog"));
    await h.hidden();
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    assert.equal(document.querySelector("dialog"), null);
    allowed = false;
    await h.hidden(false);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    assert.match(text(), /withheld/);
  } finally {
    await h.close();
  }
});

test("a snapshot download performs a new access check and never exports its previous copy", async () => {
  let detailReads = 0;
  const snapshot = {
    id: "snapshot",
    captured_at: card.created_at,
    chains: [
      {
        card,
        record: { capture: {}, provenance: {}, listening: {} },
        sha256: "a".repeat(64),
        sounds: [],
      },
    ],
    has_more_records: false,
    audio_policy: "fixture",
  };
  const h = await mount(
    <HistoryPage route="/history?view=snapshots" />,
    (url) => {
      if (url === "/runtime.json")
        return answer({
          dashboard: true,
          owner_controls: true,
          intake: false,
          ingress: "loopback",
          workspace_mode: "workspace",
          workspace,
        });
      if (url === "/api/owner/history")
        return answer({
          snapshots: [
            { id: "snapshot", captured_at: card.created_at, count: 1 },
          ],
        });
      if (url === "/api/owner/history/snapshot")
        return ++detailReads === 1
          ? answer(snapshot)
          : answer({ detail: "Snapshot withheld" }, 403);
      return answer({
        snapshots: [],
        versions: [],
        programs: [],
        jobs: [],
        entries: [],
      });
    },
  );
  try {
    await act(async () => {
      await refreshRuntime();
      await settle();
    });
    assert.match(text(), /PRIVATE_CANARY/);
    await click("Download cached snapshot");
    assert.equal(detailReads, 2);
    assert.equal(h.blobs.length, 0);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    assert.match(text(), /withheld/);
  } finally {
    await h.close();
  }
});

test("mounted export downloads bounded ZIP bytes with workspace headers and aborts when hidden", async () => {
  let pending!: (response: Response) => void;
  let stall = false;
  const h = await mount(
    <ExportAuditum connected />,
    (url) =>
      url.endsWith("/export")
        ? stall
          ? new Promise<Response>((resolve) => {
              pending = resolve;
            })
          : new Response("fixture zip")
        : answer({ records: [card], has_more: false }),
    "/stack",
  );
  try {
    await click("Export Auditum records");
    await click("Download selected records");
    assert.equal(await h.blobs[0].text(), "fixture zip");
    const call = h.calls.find((call) => call.url.endsWith("/export"))!;
    assert.equal(
      new Headers(call.options.headers).get("X-Khipu-Workspace"),
      workspace.id,
    );
    stall = true;
    await click("Download selected records");
    await h.hidden();
    pending(new Response("LATE_ARCHIVE"));
    await act(settle);
    assert.equal(h.blobs.length, 1);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
  } finally {
    await h.close();
  }
});

test("spectral frame and audification use workspace requests and keep mapping edits across revalidation", async () => {
  const sources = [
    {
      kind: "frame",
      label: "Frame",
      selection: {
        record_ref: "record",
        view_id: "view",
        frame: 0,
        channel: 0,
        partials: 4,
      },
      shape: [1, 4, 3],
    },
    {
      kind: "observation",
      label: "Series",
      selection: {
        record_ref: "record",
        series_id: "series",
        mode: "parameter_mapping",
        resampling: "none",
        input_range: [0, 1],
        frequency_range: [100, 1000],
      },
      points: 3,
    },
  ];
  const h = await mount(
    <SpectralGeneration />,
    (url) =>
      url.endsWith("/sources")
        ? answer({ sources })
        : answer({ job_id: "fixture-job" }),
    "/stack",
  );
  try {
    await click("Load retained numeric sources");
    let options = [
      ...document.querySelectorAll<HTMLOptionElement>("select option"),
    ];
    await select(
      "select",
      options.find((option) => option.text === "Frame ")?.value ??
        options.find((option) => option.text.startsWith("Frame"))!.value,
    );
    await click("Render new sound");
    await h.advance(10000);
    assert.equal(
      document.querySelector<HTMLSelectElement>("select")!.value,
      options.find((option) => option.text.startsWith("Frame"))!.value,
    );
    await select(
      "select",
      options.find((option) => option.text.startsWith("Series"))!.value,
    );
    await click("Render new sound");
    const renders = h.calls.filter((call) =>
      /spectral\/(frame|audify)$/.test(call.url),
    );
    assert.equal(renders.length, 2);
    for (const call of renders) {
      assert.equal(
        new Headers(call.options.headers).get("X-Khipu-Generation"),
        "g1",
      );
      assert.equal(call.options.cache, "no-store");
      assert.ok(call.options.signal);
    }
  } finally {
    await h.close();
  }
});

function Feed() {
  const { data, error } = useKhipuFeed();
  return (
    <div>
      {data?.canary}
      {error}
    </div>
  );
}
function changeFrame(kind: string, cursor = "opaque_cursor") {
  return new TextEncoder().encode(
    "data: " +
      JSON.stringify({
        contract: CHANGE_CONTRACT,
        kind,
        cursor,
        replay: false,
      }) +
      "\n\n",
  );
}

test("shared event feed coalesces hints, keeps one connection and freshly checks disclosure on replay", async () => {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let allowed = true;
  let cancelled = 0;
  const h = await mount(
    <>
      <Feed />
      <Feed />
    </>,
    (url) =>
      url.includes("/monitoring/events")
        ? new Response(
            new ReadableStream({
              start(value) {
                controller = value;
              },
              cancel() {
                cancelled++;
              },
            }),
            { headers: { "Content-Type": "text/event-stream" } },
          )
        : answer({
            canary: allowed ? "PRIVATE_CANARY" : "",
            change_stream: { contract: CHANGE_CONTRACT },
          }),
    "/monitor",
  );
  try {
    assert.match(text(), /PRIVATE_CANARY/);
    assert.equal(
      h.calls.filter((value) => value.url.includes("/monitoring/events"))
        .length,
      1,
    );
    await act(async () => {
      controller.enqueue(changeFrame("snapshot"));
      for (let i = 0; i < 30; i++)
        controller.enqueue(changeFrame("change", "next_cursor"));
      await settle();
    });
    await h.advance(0);
    assert.equal(
      h.calls.filter((value) => value.url.endsWith("/monitoring/state")).length,
      2,
    );
    allowed = false;
    await act(async () => {
      controller.enqueue(changeFrame("gap", "gap_cursor"));
      await settle();
    });
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    await h.advance(1000);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    const eventCall = h.calls.find((value) =>
      value.url.includes("/monitoring/events"),
    )!;
    assert.equal(
      (eventCall.options.headers as Record<string, string>)[
        "X-Khipu-Generation"
      ],
      "g1",
    );
    await h.hidden();
    await act(settle);
    assert.equal(eventCall.options.signal?.aborted, true);
    assert.equal(cancelled, 1);
  } finally {
    await h.close();
  }
});

test("heartbeats cannot renew a private telemetry lease while polling stalls", async () => {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let stateReads = 0;
  const h = await mount(
    <Feed />,
    (url) =>
      url.includes("/monitoring/events")
        ? new Response(
            new ReadableStream({
              start(value) {
                controller = value;
              },
            }),
            { headers: { "Content-Type": "text/event-stream" } },
          )
        : ++stateReads === 1
          ? answer({
              canary: "PRIVATE_CANARY",
              change_stream: { contract: CHANGE_CONTRACT },
            })
          : new Promise(() => {}),
    "/monitor",
  );
  try {
    await act(async () => {
      controller.enqueue(changeFrame("snapshot"));
      await settle();
    });
    await h.advance(0);
    for (let i = 0; i < 6; i++) {
      await act(async () => {
        controller.enqueue(changeFrame("heartbeat"));
        await settle();
      });
      await h.advance(5000);
    }
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    await act(async () => {
      setWorkspaceContext({ ...workspace, generation: "g2" });
      await settle();
    });
    assert.equal(
      h.calls.find((value) => value.url.includes("/monitoring/events"))?.options
        .signal?.aborted,
      true,
    );
  } finally {
    await h.close();
  }
});

test("unsupported events have three bounded attempts and continue repaired polling", async () => {
  const h = await mount(
    <Feed />,
    (url) =>
      url.includes("/monitoring/events")
        ? answer({}, 404)
        : answer({
            canary: "PRIVATE_CANARY",
            change_stream: { contract: CHANGE_CONTRACT },
          }),
    "/monitor",
  );
  try {
    await h.advance(7000);
    assert.equal(
      h.calls.filter((value) => value.url.includes("/monitoring/events"))
        .length,
      3,
    );
    const reads = h.calls.filter((value) =>
      value.url.endsWith("/monitoring/state"),
    ).length;
    await h.advance(10000);
    assert.equal(
      h.calls.filter((value) => value.url.includes("/monitoring/events"))
        .length,
      3,
    );
    assert.ok(
      h.calls.filter((value) => value.url.endsWith("/monitoring/state"))
        .length > reads,
    );
  } finally {
    await h.close();
  }
});
test("shared telemetry expires during a stalled read and clears on hiding and generation change", async () => {
  let count = 0;
  const late: ((response: Response) => void)[] = [];
  const h = await mount(
    <Feed />,
    () =>
      ++count === 1
        ? answer({ canary: "PRIVATE_CANARY" })
        : new Promise((resolve) => late.push(resolve)),
    "/monitor",
  );
  try {
    assert.match(text(), /PRIVATE_CANARY/);
    await h.advance(PRIVATE_LEASE_MS);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    late[0](answer({ canary: "LATE_CANARY" }));
    await act(settle);
    assert.doesNotMatch(text(), /LATE_CANARY/);
    await h.hidden();
    await h.hidden(false);
    await act(async () => {
      setWorkspaceContext({ ...workspace, generation: "g2" });
      await settle();
    });
    assert.doesNotMatch(text(), /PRIVATE_CANARY|LATE_CANARY/);
  } finally {
    await h.close();
  }
});

async function input(selector: string, value: string) {
  const control = document.querySelector<HTMLInputElement>(selector)!;
  assert.ok(control);
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )!.set!.call(control, value);
    control.dispatchEvent(new window.Event("input", { bubbles: true }));
    await settle();
  });
}

test("paused Observatory evidence expires and leaves its lens choice intact", async () => {
  const world = {
    observed_at: card.created_at,
    nodes: [{ id: "fixture", kind: "memory", label: "PRIVATE_CANARY" }],
    edges: [],
    trajectories: [],
    parts: {},
    counts: {
      memories: 1,
      sounds: 0,
      listening_accounts: 0,
      listeners: 0,
      attention_paths: 0,
      spectra: 0,
      actions: 0,
      reviews: 0,
    },
  };
  const h = await mount(
    <ObservatoryPage />,
    () => answer(world),
    "/observatory",
  );
  try {
    assert.match(text(), /PRIVATE_CANARY/);
    await click("Tabular view");
    await click("Pause view");
    await h.advance(PRIVATE_LEASE_MS);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    assert.match(text(), /expired/);
    assert.ok(
      [...document.querySelectorAll("button")].some(
        (button) => button.textContent === "Graph view",
      ),
    );
    assert.equal(
      h.calls.length,
      1,
      "pausing must not re-read private field content",
    );
    await click("Resume view");
    assert.match(text(), /PRIVATE_CANARY/);
  } finally {
    await h.close();
  }
});

test("a frozen Monitor cannot hold a detached run beyond its original access lease", async () => {
  const value = {
    usage: {
      cost_status: "unreported",
      tokens_status: "unreported",
      by_owner: [],
    },
    operations: [
      {
        id: "fixture",
        kind: "fixture",
        owner: "fixture",
        status: "complete",
        reference: "PRIVATE_CANARY",
      },
    ],
    runs: [],
    programs: [],
    paths: [],
    swarms: [],
    disclosure: { state: "complete", unavailable_sections: [], reason: null },
  };
  const h = await mount(<MonitoringPanel />, () => answer(value), "/monitor");
  try {
    assert.match(text(), /PRIVATE_CANARY/);
    await click("Freeze live view");
    await h.advance(PRIVATE_LEASE_MS);
    assert.doesNotMatch(text(), /PRIVATE_CANARY/);
    await h.advance(10000);
    assert.doesNotMatch(
      text(),
      /PRIVATE_CANARY/,
      "new feed samples cannot revive the expired held copy",
    );
    await click("Resume live view");
    assert.match(text(), /PRIVATE_CANARY/);
  } finally {
    await h.close();
  }
});

function MicHost() {
  const { setSourceMode } = useKhipu();
  useEffect(() => setSourceMode(3), [setSourceMode]);
  return <Microphone reset={0} onSourceChange={() => {}} />;
}
test("pagehide and unmount send one workspace-scoped stop for a simulated active microphone", async () => {
  const session = {
    id: "a".repeat(32),
    device: { id: "fixture", label: "Fixture input" },
    session_id: "fixture",
    active: true,
    state: "receiving",
    chunks: [],
    error: null,
  };
  const h = await mount(
    <KhipuProvider>
      <MicHost />
    </KhipuProvider>,
    (url) => {
      if (url === "/api/owner/capabilities")
        return answer({ owners: ["oida"] });
      if (url.endsWith("/devices"))
        return answer({ devices: [session.device] });
      if (url.endsWith("/mic/start") || url.endsWith("/status"))
        return answer(session);
      if (url.endsWith("/stop")) return answer({ ...session, active: false });
      return answer({});
    },
    "/stack",
  );
  try {
    await click("Open input");
    await act(async () => {
      window.dispatchEvent(new window.Event("pagehide"));
      await settle();
    });
    const stops = h.calls.filter((call) => call.url.endsWith("/stop"));
    assert.equal(stops.length, 1);
    assert.equal(stops[0].options.keepalive, true);
    assert.equal(
      new Headers(stops[0].options.headers).get("X-Khipu-Workspace"),
      workspace.id,
    );
    await h.close();
    assert.equal(
      h.calls.filter((call) => call.url.endsWith("/stop")).length,
      1,
    );
  } catch (error) {
    await h.close();
    throw error;
  }
});

test("explicit acoustic results expire without repeating encoder work or clearing the authored query", async () => {
  let queries = 0;
  const result = {
    id: "fixture",
    title: "SEARCH_CANARY",
    record_id: "record",
    library_key: null,
    generated: false,
    score: 0.5,
    basis: "fixture",
    segment: { start_seconds: 0, end_seconds: 1 },
    parents: [],
    space: {},
    deployment_id: "fixture",
  };
  const h = await mount(
    <AcousticSearch />,
    (url) =>
      url.endsWith("/query")
        ? (++queries, answer({ results: [result] }))
        : answer({ available: true, jobs: [] }),
    "/stack",
  );
  try {
    await act(async () => {
      const details = document.querySelector("details")!;
      details.open = true;
      details.dispatchEvent(new window.Event("toggle"));
      await settle();
    });
    await input('input[maxlength="500"]', "my authored sound description");
    await click("Find related sounds");
    assert.match(text(), /SEARCH_CANARY/);
    await h.advance(PRIVATE_LEASE_MS);
    assert.doesNotMatch(text(), /SEARCH_CANARY/);
    assert.equal(queries, 1);
    assert.equal(
      document.querySelector<HTMLInputElement>('input[maxlength="500"]')!.value,
      "my authored sound description",
    );
    await click("Find related sounds");
    await h.hidden();
    assert.doesNotMatch(text(), /SEARCH_CANARY/);
  } finally {
    await h.close();
  }
});

test("default timer functions are invoked without a PrivateRead receiver", async () => {
  const previous = {
    schedule: globalThis.setTimeout,
    cancel: globalThis.clearTimeout,
  };
  const time = clock();
  globalThis.setTimeout = function (
    this: unknown,
    run: () => void,
    ms: number,
  ) {
    assert.ok(
      this === undefined || this === globalThis,
      "a browser timer cannot receive a PrivateRead instance",
    );
    return time.schedule(run, ms);
  } as typeof setTimeout;
  globalThis.clearTimeout = function (
    this: unknown,
    id: ReturnType<typeof setTimeout> | undefined,
  ) {
    assert.ok(
      this === undefined || this === globalThis,
      "a browser timer cannot receive a PrivateRead instance",
    );
    time.cancel(id);
  } as typeof clearTimeout;
  try {
    const reader = new PrivateRead({
      now: time.now,
      load: async () => "fixture",
      change: () => {},
    });
    await reader.refresh();
    reader.suspend();
    reader.stop();
    assert.equal(time.timers.size, 0);
  } finally {
    globalThis.setTimeout = previous.schedule;
    globalThis.clearTimeout = previous.cancel;
  }
});

test("loaded spectral arrays clear on withdrawal and metadata export rechecks the owner", async () => {
  let numericAllowed = true,
    metadataAllowed = true;
  const acoustic = {
    record_id: "record",
    spectral: {
      views: [
        {
          view_id: "view",
          state: "retained",
          kind: "stft",
          for: "fixture",
          sha256: "fixture",
        },
      ],
    },
  };
  const projection = {
    values: [[1]],
    frequencies_hz: [10],
    times_s: [0],
    sha256: "NUMERIC_CANARY",
    units: "fixture",
  };
  const h = await mount(<EvidenceInspector recordId="record" />, (url) => {
    if (url.includes("/views/"))
      return numericAllowed
        ? answer(projection)
        : answer({ detail: "Numeric view withheld" }, 403);
    if (url.includes("/evidence/"))
      return metadataAllowed
        ? answer(acoustic)
        : answer({ detail: "Acoustic metadata withheld" }, 403);
    if (url.includes("/reasoning/")) return answer({ chains: [] });
    return answer(record);
  });
  try {
    await click("Load numeric projection");
    assert.match(text(), /NUMERIC_CANARY/);
    numericAllowed = false;
    await click("Download plotted values and coordinates");
    assert.doesNotMatch(text(), /NUMERIC_CANARY/);
    assert.equal(h.blobs.length, 0);
    metadataAllowed = false;
    await click("Download evidence metadata");
    assert.doesNotMatch(text(), /Retained acoustic evidence/);
    assert.equal(h.blobs.length, 0);
  } finally {
    await h.close();
  }
});

test("research note hypotheses revalidate even while their parent job metadata remains readable", async () => {
  let allowed = true;
  const receipt = {
    job_id: "fixture",
    tool: "basic-pitch",
    source_sound_id: "fixture",
    source_key: "a".repeat(64),
    profile: "general",
    license: "fixture",
    model_revision: "fixture",
    seconds: 1,
    analysis_view: {},
    details: { limitation: "fixture" },
    artifacts: [],
  };
  const h = await mount(
    <ResearchArtifacts receipts={[receipt]} />,
    () =>
      allowed
        ? answer({
            notes: [
              {
                start_seconds: 0,
                end_seconds: 1,
                midi_pitch: 777777,
                amplitude: 0.5,
              },
            ],
          })
        : answer({ detail: "Note hypotheses withheld" }, 403),
    "/history",
  );
  try {
    await act(async () => {
      const detail = [...document.querySelectorAll("details")].find(
        (node) =>
          node.querySelector(":scope > summary")?.textContent ===
          "Inspect note hypotheses",
      )!;
      detail.open = true;
      detail.dispatchEvent(new window.Event("toggle"));
      await settle();
    });
    assert.match(text(), /777777/);
    allowed = false;
    await h.advance(10000);
    assert.doesNotMatch(text(), /777777/);
    assert.match(text(), /withheld/);
  } finally {
    await h.close();
  }
});

const researchId = "a".repeat(32);
const researchReceipt = {
  job_id: researchId,
  tool: "basic-pitch",
  source_sound_id: "RESEARCH_PRIVATE",
  source_key: "b".repeat(64),
  profile: "general",
  license: "fixture",
  model_revision: "fixture",
  seconds: 1,
  analysis_view: { provenance: "PROVENANCE_PRIVATE" },
  details: { limitation: "fixture" },
  artifacts: [],
};
const researchOptions = {
  tools: [
    {
      id: "basic-pitch",
      name: "Basic Pitch",
      profile: "general",
      available: true,
    },
  ],
  jobs: [researchReceipt],
};
const researchLibrary = {
  items: [sound],
  loading: false,
  error: "",
  refresh() {},
};
async function navigateResearch(path: string) {
  await act(async () => {
    history.pushState(null, "", path);
    window.dispatchEvent(new window.PopStateEvent("popstate"));
    await settle();
  });
}

for (const hide of ["tab", "section", "page"] as const) {
  test(`Research clears on ${hide} closure, suspends polls and freshly reads on return`, async () => {
    let version = "RESEARCH_PRIVATE";
    const h = await mount(
      <ResearchPanel library={researchLibrary} connected />,
      () =>
        answer({
          ...researchOptions,
          jobs: [{ ...researchReceipt, source_sound_id: version }],
        }),
      "/stack/generation",
    );
    try {
      assert.match(text(), /RESEARCH_PRIVATE/);
      await select(".research-form select", "basic-pitch");
      const duration = document.querySelectorAll<HTMLInputElement>(
        'input[type="number"]',
      )[1];
      await act(async () => {
        Object.getOwnPropertyDescriptor(
          window.HTMLInputElement.prototype,
          "value",
        )!.set!.call(duration, "7");
        duration.dispatchEvent(new window.Event("input", { bubbles: true }));
      });
      if (hide === "tab") await h.hidden();
      else
        await navigateResearch(
          hide === "section" ? "/stack/memory" : "/history",
        );
      assert.doesNotMatch(text(), /RESEARCH_PRIVATE|PROVENANCE_PRIVATE/);
      const reads = h.calls.length;
      await h.advance(60000);
      assert.equal(h.calls.length, reads);
      version = "FRESH_RESEARCH";
      if (hide === "tab") await h.hidden(false);
      else await navigateResearch("/stack/generation");
      assert.match(text(), /FRESH_RESEARCH/);
      assert.equal(duration.value, "7");
      assert.ok(h.calls.length > reads);
      assert.ok(h.calls.every((call) => call.options.method === "GET"));
    } finally {
      await h.close();
    }
  });
}

test("Research receipts expire independently and may accept a fresh completed access check", async () => {
  let reads = 0;
  let reply!: (value: Response) => void;
  const h = await mount(
    <ResearchPanel library={researchLibrary} connected />,
    () =>
      ++reads === 1
        ? answer(researchOptions)
        : new Promise<Response>((resolve) => {
            reply = resolve;
          }),
    "/stack/generation",
  );
  try {
    assert.match(text(), /RESEARCH_PRIVATE/);
    await h.advance(10000);
    const late = reply;
    await h.advance(PRIVATE_LEASE_MS - 10000);
    assert.doesNotMatch(text(), /RESEARCH_PRIVATE|PROVENANCE_PRIVATE/);
    assert.equal(h.calls[1].options.signal?.aborted, false);
    await act(async () => {
      late(answer(researchOptions));
      await settle();
    });
    assert.match(text(), /RESEARCH_PRIVATE/);
  } finally {
    await h.close();
  }
});

test("Research receipt withdrawal clears previously disclosed data", async () => {
  let allowed = true;
  const h = await mount(
    <ResearchPanel library={researchLibrary} connected />,
    () =>
      allowed
        ? answer(researchOptions)
        : answer({ detail: "Research withheld" }, 403),
    "/stack/generation",
  );
  try {
    assert.match(text(), /RESEARCH_PRIVATE/);
    allowed = false;
    await h.advance(10000);
    assert.doesNotMatch(text(), /RESEARCH_PRIVATE|PROVENANCE_PRIVATE/);
    assert.match(text(), /Research withheld/);
  } finally {
    await h.close();
  }
});

test("Research retains only the submitted job identity across navigation and waits for actual settlement", async () => {
  let reply!: (value: Response) => void;
  let jobStatus = "running";
  const h = await mount(
    <ResearchPanel library={researchLibrary} connected />,
    (url, init) => {
      if (url.endsWith("/research/run"))
        return new Promise<Response>((resolve) => {
          reply = resolve;
        });
      if (url.endsWith("/cancel"))
        return answer({ status: "cancellation_requested" });
      if (url.includes("/jobs/"))
        return answer({
          job_id: researchId,
          status: jobStatus,
          error: "JOB_PRIVATE",
          metrics: {
            execution_state: jobStatus === "done" ? "settled" : "running",
            receipt_ready: jobStatus === "done",
          },
        });
      return answer(researchOptions);
    },
    "/stack/generation",
  );
  try {
    await select(".research-form select:nth-of-type(1)", "basic-pitch");
    const selects = document.querySelectorAll<HTMLSelectElement>(
      ".research-form select",
    );
    await act(async () => {
      selects[1].value = sound.key;
      selects[1].dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    await click("Run research instrument");
    await navigateResearch("/stack/memory");
    await act(async () => {
      reply(
        answer({ job_id: researchId, status: "queued", error: "LATE_PRIVATE" }),
      );
      await settle();
    });
    assert.doesNotMatch(text(), /LATE_PRIVATE|JOB_PRIVATE|RESEARCH_PRIVATE/);
    assert.equal(
      localStorage.getItem("telar:ws_testing:v1:research-job"),
      researchId,
    );
    assert.equal(h.calls.filter((c) => c.url.includes("/jobs/")).length, 0);
    await navigateResearch("/stack/generation");
    assert.match(text(), /JOB_PRIVATE/);
    await click("Cancel research job");
    assert.match(text(), /running/);
    assert.equal(
      localStorage.getItem("telar:ws_testing:v1:research-job"),
      researchId,
    );
    await h.hidden();
    const reads = h.calls.length;
    await h.advance(60000);
    assert.equal(h.calls.length, reads);
    assert.doesNotMatch(text(), /JOB_PRIVATE/);
    assert.equal(h.calls.filter((c) => c.url.endsWith("/cancel")).length, 1);
    jobStatus = "done";
    await h.hidden(false);
    assert.equal(
      localStorage.getItem("telar:ws_testing:v1:research-job"),
      null,
    );
    assert.match(text(), /done/);
  } finally {
    await h.close();
  }
});

test("Research workspace changes reject late private options and do not adopt former owner IDs", async () => {
  let late!: (value: Response) => void;
  let reads = 0;
  const h = await mount(
    <ResearchPanel library={researchLibrary} connected />,
    () =>
      ++reads === 1
        ? new Promise<Response>((resolve) => {
            late = resolve;
          })
        : answer({ tools: [], jobs: [] }),
    "/stack/generation",
  );
  try {
    await act(async () => {
      setWorkspaceContext({ ...workspace, id: "ws_other", generation: "g2" });
      await settle();
      late(answer(researchOptions));
      await settle();
    });
    assert.doesNotMatch(text(), /RESEARCH_PRIVATE|PROVENANCE_PRIVATE/);
    assert.equal(h.calls[0].options.signal?.aborted, true);
    assert.ok(reads >= 2);
    assert.ok(h.calls.every((c) => c.options.method === "GET"));
  } finally {
    await h.close();
  }
});

test("Research connection loss clears receipts and reconnection performs a fresh read", async () => {
  let version = "RESEARCH_PRIVATE";
  const h = await mount(
    <ResearchPanel library={researchLibrary} connected />,
    () =>
      answer({
        ...researchOptions,
        jobs: [{ ...researchReceipt, source_sound_id: version }],
      }),
    "/stack/generation",
  );
  try {
    assert.match(text(), /RESEARCH_PRIVATE/);
    await h.rerender(
      <ResearchPanel library={researchLibrary} connected={false} />,
    );
    assert.doesNotMatch(text(), /RESEARCH_PRIVATE|PROVENANCE_PRIVATE/);
    const reads = h.calls.length;
    version = "RECONNECTED_RESEARCH";
    await h.rerender(<ResearchPanel library={researchLibrary} connected />);
    assert.match(text(), /RECONNECTED_RESEARCH/);
    assert.ok(h.calls.length > reads);
  } finally {
    await h.close();
  }
});

test("a late Research submission reply cannot install an ID in a new workspace", async () => {
  let reply!: (value: Response) => void;
  const h = await mount(
    <ResearchPanel library={researchLibrary} connected />,
    (url) =>
      url.endsWith("/research/run")
        ? new Promise<Response>((resolve) => {
            reply = resolve;
          })
        : answer(researchOptions),
    "/stack/generation",
  );
  try {
    const selects = document.querySelectorAll<HTMLSelectElement>(
      ".research-form select",
    );
    await act(async () => {
      selects[1].value = sound.key;
      selects[1].dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    await click("Run research instrument");
    await act(async () => {
      setWorkspaceContext({ ...workspace, id: "ws_other", generation: "g2" });
      await settle();
      reply(
        answer({
          job_id: researchId,
          status: "queued",
          error: "FORMER_JOB_PRIVATE",
        }),
      );
      await settle();
    });
    assert.doesNotMatch(text(), /FORMER_JOB_PRIVATE|Status unavailable/);
    assert.equal(localStorage.getItem("telar:ws_other:v1:research-job"), null);
    assert.equal(
      localStorage.getItem("telar:ws_testing:v1:research-job"),
      null,
    );
    assert.ok(h.calls.every((c) => !c.url.endsWith("/cancel")));
  } finally {
    await h.close();
  }
});

test("History collection continuation keeps its revision and can recover from a changed graph", async () => {
  let changed = false;
  const revision = "a".repeat(64);
  const h = await mount(
    <SessionHistory
      chosen="discovery:d"
      onChoose={() => {}}
      onOpenRecord={() => {}}
    />,
    (url) => {
      if (!url.includes("executions/discovery/"))
        return answer({ executions: [], has_more: false });
      const query = new URL(url, "http://localhost").searchParams;
      const offset = Number(query.get("child_offset") || 0);
      if (changed && query.get("revision"))
        return answer(
          { detail: "Execution changed; return to the first page" },
          409,
        );
      const page = {
        count: 25,
        offset,
        limit: 20,
        has_more: offset === 0,
        next_offset: offset === 0 ? 20 : null,
      };
      return answer({
        contract: "khipu/history-graph-page/v2",
        revision,
        collection: "/candidates",
        collections: { "/candidates": page },
        page,
        discoveries: [
          {
            id: "d",
            status: "complete",
            options: {},
            completed: 0,
            candidates: [
              {
                id: `c${offset}`,
                title: `PAGE_CANARY_${offset}`,
                state: "retained",
              },
            ],
          },
        ],
        runs: [],
        paths: [],
      });
    },
  );
  try {
    await click("Read the whole execution");
    await click("Next collection page");
    assert.match(text(), /PAGE_CANARY_20/);
    assert.ok(document.querySelector("dialog"));
    assert.ok(
      h.calls.some(
        (call) =>
          call.url.includes(`revision=${revision}`) &&
          call.url.includes("child_offset=20"),
      ),
    );
    changed = true;
    await click("Previous collection page");
    assert.doesNotMatch(text(), /PAGE_CANARY/);
    assert.match(text(), /Execution changed/);
    await click("Return to first page");
    assert.doesNotMatch(text(), /Execution changed/);
    await click("Read the whole execution");
    assert.match(text(), /PAGE_CANARY_0/);
  } finally {
    await h.close();
  }
});

test("sound menus traverse all pages and revalidate the same revision before reuse", async () => {
  const paths: string[] = [];
  let changed = false;
  const h = await mount(
    <Library />,
    (url) => {
      if (!url.includes("/library")) return answer({});
      paths.push(url);
      if (url.includes("known_revision=rev1"))
        return changed
          ? answer({ detail: "withdrawn" }, 403)
          : answer({ unchanged: true, revision: "rev1" });
      const last = url.includes("offset=1");
      return answer({
        revision: "rev1",
        offset: last ? 1 : 0,
        total_count: 2,
        has_more: !last,
        items: [
          last
            ? {
                ...sound,
                key: "b".repeat(64),
                sound_id: "other",
                title: "PAGE_TWO_TONE",
              }
            : sound,
        ],
      });
    },
    "/stack",
  );
  try {
    assert.match(text(), /PAGE_TWO_TONE/);
    assert.equal(paths.length, 2);
    assert.match(paths[1], /revision=rev1/);
    await h.advance(15000);
    assert.match(text(), /PAGE_TWO_TONE/);
    assert.equal(paths.length, 3);
    changed = true;
    await h.advance(15000);
    assert.doesNotMatch(text(), /PAGE_TWO_TONE/);
    assert.equal(document.querySelector("audio"), null);
  } finally {
    await h.close();
  }
});

test("History reads the current listener, qualitative claim and limits, then drops them on restriction", async () => {
  let allowed = true;
  const account = {
    listening_id: "pass",
    harness_id: "antigravity",
    context_policy: "independent",
    invocations: [
      {
        actual: { provider_id: "google", model_id: "gemini-4-neon" },
        effort: "medium",
      },
    ],
    claims: [
      {
        category: "speculative",
        confidence: "low",
        statement: "Two calls may answer each other.",
      },
    ],
    limitations: ["Distance unknown."],
  };
  const h = await mount(
    <HistoryRecords selected="record" onSelect={() => {}} />,
    (url) => {
      if (!allowed) return answer({ detail: "Permission withheld" }, 423);
      if (url.includes("/reasoning/")) return answer({ chains: [] });
      if (url.includes("/evidence/")) return answer({}, 404);
      return url.includes("?")
        ? answer({
            records: [{ ...card, harness_id: "antigravity" }],
            has_more: false,
          })
        : answer({ ...record, accounts: [account] });
    },
  );
  try {
    await h.advance(250);
    assert.match(text(), /Antigravity listening/);
    assert.match(text(), /gemini-4-neon · medium effort · independent/);
    assert.match(text(), /speculative · low confidence/);
    assert.match(text(), /Two calls may answer each other/);
    assert.match(text(), /Distance unknown/);
    assert.doesNotMatch(text(), /Measured analysis/);
    allowed = false;
    await h.advance(10000);
    assert.doesNotMatch(
      text(),
      /Antigravity|gemini-4-neon|Distance unknown|Two calls/,
    );
  } finally {
    await h.close();
  }
});
