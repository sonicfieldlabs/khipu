import "./station-dom-first.ts";
import React, { act, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import { test } from "node:test";
import EvalPage from "../web/src/EvalPage.tsx";
import Presets from "../web/src/benchmark/Presets.tsx";
import Judge from "../web/src/benchmark/Judge.tsx";
import Audition from "../web/src/benchmark/Audition.tsx";
import type { Task } from "../web/src/benchmark/reviewTypes.ts";
import {
  clearReviewDrafts,
  reviewDrafts,
  saveReviewDraft,
  draftScope,
} from "../web/src/benchmark/reviewDrafts.ts";
import { notePlayback } from "../web/src/playbackState.ts";
import Preparation from "../web/src/benchmark/Preparation.tsx";
import { PrivateEvidence } from "../web/src/benchmark/PrivateEvidence.tsx";
import ReferenceAdjudication from "../web/src/benchmark/ReferenceAdjudication.tsx";
import Packages from "../web/src/benchmark/Packages.tsx";
import {
  readBenchmarkRoute,
  benchmarkUrl,
} from "../web/src/benchmark/state.ts";
import type { BenchmarkData } from "../web/src/benchmark/types.ts";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";
import { readFileSync } from "node:fs";

const recipes = JSON.parse(
  readFileSync(
    new URL("../src/khipu/benchmark/resources/recipes.json", import.meta.url),
    "utf8",
  ),
);
const builtin = {
  key: "builtin",
  suite_id: "khipu-conformance",
  suite_version: "1.0.0",
  evidence_class: "fixture",
  item_count: 4,
  asset_count: 6,
  items: [],
};

Object.assign(globalThis, { React });
const metric = {
  value: null,
  reported: 0,
  missing: 1,
  aggregation: "reported_sum",
};
function fixture(): BenchmarkData {
  const row = {
    key: "a".repeat(64),
    source: "runs",
    id: "retained-run",
    kind: "run",
    status: "complete",
    created_at: "2026-09-27T12:00:00Z",
    updated_at: null,
    completed_at: null,
    duration_ms: null,
    sha256: "b".repeat(64),
    source_contract: null,
    record_ids: [],
    activities: [],
    history_url: "/history?execution=run%3Aretained-run",
    station_url: "/station?mode=replay&session=run%3Aretained-run",
    origin: "retained_khipu_activity",
    evidence_class: "observational",
    evaluation_level: "unscored",
    input_availability: "not_checked",
  };
  const group = {
    evidence_class: "fixture",
    key: "c".repeat(64),
    unit: "listening_pass",
    provider: "fixture",
    model: "model-one",
    deployment: null,
    count: 1,
    statuses: { complete: 1 },
    model_latency_ms: metric,
    owner_wall_ms: metric,
    input_tokens: metric,
    output_tokens: metric,
    cost_usd: metric,
  };
  return {
    contract: "khipu/benchmark-activity/v1",
    workspace: null,
    checked_at: "2026-09-27T12:01:00Z",
    storage: "configured",
    source_mode: "live_read_only",
    cohort: "d".repeat(64),
    total: 1,
    offset: 0,
    limit: 50,
    has_more: false,
    rows: [row],
    index: { state: "missing", entries: 0, job: null },
    coverage: {
      state: "partial",
      visible: 1,
      withheld: 0,
      sources: [
        {
          source: "runs",
          locator: "control/control.sqlite3#runs",
          state: "complete",
          total: 1,
          scanned: 1,
          retained: 1,
          visible: 1,
          withheld: 0,
          invalid: 0,
          oversized: 0,
          pages: 1,
          cursor: 1,
          high_water: 1,
          has_more: false,
        },
      ],
      limitations: ["Internal calls are not reported."],
      finished_at: "2026-09-27T12:01:00Z",
    },
    summary: { receipts: 1, statuses: { complete: 1 }, models: [group] },
    choices: {
      sources: ["runs"],
      kinds: ["run"],
      statuses: ["complete"],
      models: [group],
    },
  };
}
const answer = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });
const settle = () => new Promise((resolve) => setTimeout(resolve, 10));
function Host() {
  const [route, setRoute] = useState(location.pathname + location.search);
  useEffect(() => {
    const change = () => setRoute(location.pathname + location.search);
    window.addEventListener("popstate", change);
    return () => window.removeEventListener("popstate", change);
  }, []);
  return <EvalPage route={route} />;
}
async function mount(
  url: string,
  respond: (url: string, options: RequestInit) => Response | Promise<Response>,
  component?: React.ReactNode,
) {
  const dom = new JSDOM('<div id="root"></div>', {
    url,
    pretendToBeVisual: true,
  });
  Object.assign(globalThis, {
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    history: dom.window.history,
    PopStateEvent: dom.window.PopStateEvent,
    CustomEvent: dom.window.CustomEvent,
    FormData: dom.window.FormData,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  setWorkspaceContext(null);
  const previous = globalThis.fetch;
  const calls: { url: string; options: RequestInit }[] = [];
  globalThis.fetch = (async (input, options = {}) => {
    calls.push({ url: String(input), options });
    return respond(String(input), options);
  }) as typeof fetch;
  const root = createRoot(document.getElementById("root")!);
  await act(async () => {
    root.render(component ?? <Host />);
    await settle();
  });
  return {
    dom,
    calls,
    async close() {
      await act(async () => root.unmount());
      globalThis.fetch = previous;
      dom.window.close();
    },
  };
}
async function click(text: string) {
  const button = [...document.querySelectorAll("button")].find(
    (b) => b.textContent === text,
  );
  assert.ok(button, `Missing button: ${text}`);
  await act(async () => {
    button.click();
    await settle();
  });
}

test("route filters are bounded and preserve view during pagination", () => {
  const parsed = readBenchmarkRoute(
    "/eval?view=bad&offset=-9&cohort=no&text=" + "x".repeat(300),
  );
  assert.equal(parsed.view, "overview");
  assert.equal(parsed.offset, 0);
  assert.equal(parsed.filters.text.length, 200);
  const url = benchmarkUrl("/eval?view=activity&source=runs", {
    offset: "50",
    cohort: "a".repeat(64),
  });
  assert.match(url, /view=activity/);
  assert.match(url, /source=runs/);
  assert.match(readBenchmarkRoute(url).query, /cohort=/);
});

test("initial page only reads receipts and reports missing metrics without fabricated scores", async () => {
  const page = await mount("http://khipu/eval", () => answer(fixture()));
  try {
    assert.ok(
      page.calls.length > 0 &&
        page.calls.every((c) => c.options.method === "GET"),
    );
    assert.match(document.body.textContent!, /Recorded model activity/);
    assert.match(document.body.textContent!, /Not reported/);
    assert.match(document.body.textContent!, /Unscored/);
    assert.equal(document.querySelectorAll("audio").length, 0);
  } finally {
    await page.close();
  }
});

test("filters change the URL and request; clearing filters restores the cohort", async () => {
  const page = await mount("http://khipu/eval?view=activity", () =>
    answer(fixture()),
  );
  try {
    const select = [...document.querySelectorAll("label")]
      .find((l) => l.textContent?.startsWith("Status"))!
      .querySelector("select")!;
    await act(async () => {
      select.value = "complete";
      select.dispatchEvent(
        new page.dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    assert.match(location.search, /status=complete/);
    assert.ok(page.calls.some((c) => c.url.includes("status=complete")));
    await click("Clear filters");
    assert.doesNotMatch(location.search, /status=/);
  } finally {
    await page.close();
  }
});

test("detail rechecks the source hash and offers the existing History and Station routes", async () => {
  const data = fixture();
  const page = await mount("http://khipu/eval?view=activity", (url) =>
    answer(
      url.includes("/activity/")
        ? {
            receipt: data.rows[0],
            checked_at: data.checked_at,
            content_policy: "Metadata only",
          }
        : data,
    ),
  );
  try {
    await click("retained-run");
    assert.ok(
      page.calls.some((c) => c.url.includes("?sha256=" + "b".repeat(64))),
    );
    assert.ok(
      document.querySelector('a[href="/history?execution=run%3Aretained-run"]'),
    );
    assert.match(document.body.textContent!, /Inspect receipt metadata/);
  } finally {
    await page.close();
  }
});

test("revocation or a failed refresh removes prior rows and charts", async () => {
  let failed = false;
  const page = await mount("http://khipu/eval", () =>
    failed
      ? answer({ detail: "Owner visibility cannot be verified" }, 423)
      : answer(fixture()),
  );
  try {
    assert.match(document.body.textContent!, /model-one/);
    failed = true;
    await click("Refresh receipts");
    assert.doesNotMatch(document.body.textContent!, /model-one/);
    assert.match(
      document.querySelector('[role="alert"]')!.textContent!,
      /visibility/,
    );
  } finally {
    await page.close();
  }
});

test("hidden pages abort pending reads, clear retained evidence and reread on return", async () => {
  let resolve!: (value: Response) => void;
  const page = await mount(
    "http://khipu/eval",
    () =>
      new Promise<Response>((r) => {
        resolve = r;
      }),
  );
  try {
    const first = page.calls[0];
    await act(async () => {
      Object.defineProperty(document, "visibilityState", {
        value: "hidden",
        configurable: true,
      });
      document.dispatchEvent(new page.dom.window.Event("visibilitychange"));
      await settle();
    });
    assert.equal(first.options.signal?.aborted, true);
    await act(async () => {
      resolve(answer(fixture()));
      await settle();
    });
    assert.doesNotMatch(document.body.textContent!, /model-one/);
    await act(async () => {
      Object.defineProperty(document, "visibilityState", {
        value: "visible",
        configurable: true,
      });
      document.dispatchEvent(new page.dom.window.Event("visibilitychange"));
      await settle();
    });
    assert.equal(page.calls.length, 2);
    await act(async () => {
      resolve(answer(fixture()));
      await settle();
    });
    assert.match(document.body.textContent!, /model-one/);
  } finally {
    await page.close();
  }
});

test("workspace identity changes clear displayed evidence immediately", async () => {
  const page = await mount("http://khipu/eval", () => answer(fixture()));
  try {
    assert.match(document.body.textContent!, /model-one/);
    await act(async () => {
      window.dispatchEvent(
        new page.dom.window.CustomEvent("khipu-workspace-change"),
      );
      await settle();
    });
    assert.doesNotMatch(document.body.textContent!, /model-one/);
    assert.match(document.body.textContent!, /workspace changed/);
  } finally {
    await page.close();
  }
});

test("index rebuild is a distinct explicit action", async () => {
  const page = await mount("http://khipu/eval?view=data", (url) =>
    answer(
      url.endsWith("/exercises")
        ? recipes
        : url.endsWith("/suites")
          ? { suites: [builtin], withheld: 0 }
          : url.endsWith("/index/rebuild")
            ? { id: "job", state: "queued" }
            : fixture(),
    ),
  );
  try {
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
    await click("Rebuild locator index");
    assert.equal(
      page.calls.filter((c) => c.options.method === "POST").length,
      1,
    );
    assert.equal(
      page.calls.find((c) => c.options.method === "POST")?.url,
      "/api/owner/benchmark/index/rebuild",
    );
  } finally {
    await page.close();
  }
});

test("Eval exercises expose frozen variants without starting execution", async () => {
  const page = await mount("http://khipu/eval?view=exercises", (url) =>
    answer(
      url.endsWith("/exercises")
        ? recipes
        : url.endsWith("/suites")
          ? { suites: [builtin], withheld: 0 }
          : fixture(),
    ),
  );
  try {
    assert.equal(document.querySelector("h1")?.textContent, "Eval");
    assert.match(document.body.textContent!, /What do you hear\?/);
    assert.match(document.body.textContent!, /Acousmatic Contract · 3 clips/);
    assert.match(
      document.body.textContent!,
      /Live model and scientific qualification remain gated/,
    );
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
    assert.equal(document.querySelector('input[type="file"]'), null);
  } finally {
    await page.close();
  }
});

test("historical import requires preview then hash-bound explicit save", async () => {
  const old = {
    ...builtin,
    key: "e".repeat(64),
    suite_id: "auditumswe-pilot-fixtures",
    artifact_count: 10,
  };
  const bundle = { contract: "khipu/auditumswe-import/v1", artifacts: [] };
  let imported = false;
  const page = await mount("http://khipu/eval?view=data", (url, options) => {
    if (url.endsWith("/exercises")) return answer(recipes);
    if (url.endsWith("/suites"))
      return answer({
        suites: imported ? [builtin, old] : [builtin],
        withheld: 0,
      });
    if (url.endsWith("/import/example")) return answer(bundle);
    if (url.endsWith("/import/preview")) {
      assert.deepEqual(JSON.parse(String(options.body)), bundle);
      return answer(old);
    }
    if (url.includes("/import?expected=")) {
      assert.ok(url.endsWith(old.key));
      imported = true;
      return answer({ state: "imported" });
    }
    return answer(fixture());
  });
  try {
    assert.equal(document.querySelector('[aria-label="Import preview"]'), null);
    await click("Preview historical fixture");
    assert.equal(imported, false);
    assert.match(
      document.querySelector('[aria-label="Import preview"]')!.textContent!,
      /auditumswe-pilot-fixtures/,
    );
    await click("Import reviewed package");
    assert.equal(imported, true);
    assert.equal(document.querySelector('[aria-label="Import preview"]'), null);
    assert.match(document.body.textContent!, /Remove imported copy/);
  } finally {
    await page.close();
  }
});

test("workspace changes abort import previews and discard pending private data", async () => {
  let resolve!: (value: Response) => void;
  const page = await mount("http://khipu/eval?view=data", (url) => {
    if (url.endsWith("/exercises")) return answer(recipes);
    if (url.endsWith("/suites"))
      return answer({ suites: [builtin], withheld: 0 });
    if (url.endsWith("/import/example"))
      return new Promise<Response>((r) => {
        resolve = r;
      });
    return answer(fixture());
  });
  try {
    await click("Preview historical fixture");
    await act(async () => {
      window.dispatchEvent(
        new page.dom.window.CustomEvent("khipu-workspace-change"),
      );
      resolve(answer({ artifacts: [] }));
      await settle();
    });
    assert.ok(
      page.calls.find((c) => c.url.endsWith("/import/example"))?.options.signal
        ?.aborted,
    );
    assert.equal(document.querySelector('[aria-label="Import preview"]'), null);
    assert.ok(!page.calls.some((c) => c.url.endsWith("/import/preview")));
  } finally {
    await page.close();
  }
});

test("Runs requires separate preview, freeze and start actions", async () => {
  const configuration = {
    deployment: "khipu-conformance-v1",
    exercises: ["fart"],
    conditions: ["native"],
    seed: 0,
    include_spontaneous: true,
    max_attempts: 1,
  };
  const campaign = {
    id: "1".repeat(32),
    status: "frozen",
    created_at: "2026-09-27",
    counts: { planned: 1 },
    plan_sha256: "a".repeat(64),
    worker_active: false,
    configuration,
    process_passes: 1,
    trials: [],
  };
  const preview = {
    sha256: "a".repeat(64),
    runnable: true,
    reasons: [],
    plan: {
      configuration,
      subject_invocations: 1,
      process_passes: 1,
      maximum_attempts: 1,
      qualification: {},
      trials: [],
    },
  };
  let frozen = false,
    started = false;
  const page = await mount("http://khipu/eval?view=runs", (url, options) => {
    if (url.endsWith("/qualification"))
      return answer({ live: { reasons: ["No qualified live adapter"] } });
    if (url.endsWith("/campaigns/preview")) return answer(preview);
    if (url.endsWith("/campaigns/freeze")) {
      const body = JSON.parse(String(options.body));
      assert.equal(body.expected, preview.sha256);
      assert.ok(body.idempotency_key);
      frozen = true;
      return answer(campaign);
    }
    if (url.endsWith("/start")) {
      started = true;
      return answer({ ...campaign, status: "running" });
    }
    if (url.endsWith("/campaigns"))
      return answer({ campaigns: frozen ? [campaign] : [], unavailable: 0 });
    if (url.includes("/campaigns/")) return answer(campaign);
    return answer(fixture());
  });
  try {
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
    assert.match(
      document.body.textContent!,
      /No model, provider or paid inference/,
    );
    await click("Preview campaign");
    assert.equal(frozen, false);
    assert.equal(started, false);
    await click("Freeze reviewed campaign");
    assert.equal(frozen, true);
    assert.equal(started, false);
    await click("Start campaign");
    assert.equal(started, true);
  } finally {
    await page.close();
  }
});

test("unqualified campaign cannot freeze and workspace switch discards preview", async () => {
  const page = await mount("http://khipu/eval?view=runs", (url) => {
    if (url.endsWith("/qualification"))
      return answer({ live: { reasons: ["Adapter unavailable"] } });
    if (url.endsWith("/campaigns"))
      return answer({ campaigns: [], unavailable: 0 });
    if (url.endsWith("/campaigns/preview"))
      return answer({
        sha256: "b".repeat(64),
        runnable: false,
        reasons: ["Sandbox unqualified"],
        plan: {
          subject_invocations: 9,
          process_passes: 9,
          maximum_attempts: 9,
          trials: [],
          qualification: {},
        },
      });
    return answer(fixture());
  });
  try {
    await click("Preview campaign");
    const freeze = [...document.querySelectorAll("button")].find(
      (b) => b.textContent === "Freeze reviewed campaign",
    )!;
    assert.equal(freeze.disabled, true);
    assert.match(document.body.textContent!, /Sandbox unqualified/);
    await act(async () => {
      window.dispatchEvent(
        new page.dom.window.CustomEvent("khipu-workspace-change"),
      );
      await settle();
    });
    assert.equal(
      document.querySelector('[aria-label="Campaign preview"]'),
      null,
    );
    assert.ok(!page.calls.some((c) => c.url.endsWith("/campaigns/freeze")));
  } finally {
    await page.close();
  }
});

test("uncertain campaign offers reconcile without a restart button", async () => {
  const row = {
    id: "2".repeat(32),
    status: "needs_review",
    counts: { unknown: 1 },
    configuration: { conditions: ["native"], exercises: ["fart"] },
    plan_sha256: "b".repeat(64),
    trials: [],
  };
  const page = await mount("http://khipu/eval?view=runs", (url) =>
    answer(
      url.endsWith("/qualification")
        ? { live: { reasons: [] } }
        : url.endsWith("/campaigns")
          ? { campaigns: [row], unavailable: 0 }
          : url.includes("/campaigns/")
            ? row
            : fixture(),
    ),
  );
  try {
    await click(row.id.slice(0, 12));
    assert.match(document.body.textContent!, /Reconcile without redispatch/);
    assert.ok(
      ![...document.querySelectorAll("button")].some(
        (b) => b.textContent === "Start campaign",
      ),
    );
    await click("Reconcile without redispatch");
    assert.ok(
      page.calls.some(
        (c) => c.url.endsWith("/reconcile") && c.options.method === "POST",
      ),
    );
  } finally {
    await page.close();
  }
});

const reviewId = "e".repeat(32);
function reviewResponse(url: string) {
  if (url.endsWith("/campaigns"))
    return {
      campaigns: [{ id: "c".repeat(32), status: "complete" }],
      unavailable: 0,
    };
  if (url.endsWith("/evaluations"))
    return { evaluations: [{ id: reviewId }], unavailable: 0 };
  if (url.endsWith("/reference-annotations"))
    return { references: [], unavailable: 0 };
  if (url.endsWith("/reviews")) return { reviews: [], unavailable: 0 };
  if (url.endsWith("/comparisons")) return { comparisons: [], unavailable: 0 };
  if (url.endsWith("/rubrics")) return { rubrics: [] };
  if (url.endsWith("/items")) return { items: [] };
  if (url.endsWith("/task"))
    return {
      id: reviewId,
      sha256: "a".repeat(64),
      text: "Private synthetic response",
      blinding: "Identity omitted",
      rubric: {
        exercise: "fart",
        criteria: {
          grounding: {
            weight: 100,
            anchors: ["Absent", "Vague", "Core", "Specific", "Complete"],
            reference_requirement: "Verified reference",
          },
        },
        penalty: { maximum: 0 },
      },
      reference: { description: "No semantic gold", assertions: [] },
    };
  throw new Error(`Unexpected review request ${url}`);
}

test("review browsing is read-only and blind task clears on workspace change", async () => {
  const page = await mount("http://khipu/eval?view=review", (url) =>
    answer(reviewResponse(url)),
  );
  try {
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
    assert.ok(!page.calls.some((c) => c.url.includes("/activity")));
    await click("queue");
    await click("Open task " + reviewId.slice(0, 8));
    assert.match(document.body.textContent!, /Private synthetic response/);
    assert.equal(
      document.querySelector('[aria-label="Evaluation and review"]'),
      null,
    );
    const submit = [...document.querySelectorAll("button")].find(
      (b) => b.textContent === "Submit independent review",
    )!;
    assert.equal(submit.disabled, true);
    assert.match(document.body.textContent!, /No criterion evidence/);
    await act(async () => {
      window.dispatchEvent(
        new page.dom.window.CustomEvent("khipu-workspace-change"),
      );
      await settle();
    });
    assert.ok(
      !document.body.textContent!.includes("Private synthetic response"),
    );
    assert.equal(
      document.querySelector('[aria-label="Blind review task"]'),
      null,
    );
  } finally {
    await page.close();
  }
});

test("hidden review page clears private text and does not submit a review", async () => {
  const page = await mount("http://khipu/eval?view=review", (url) =>
    answer(reviewResponse(url)),
  );
  try {
    await click("queue");
    await click("Open task " + reviewId.slice(0, 8));
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    await act(async () => {
      document.dispatchEvent(new page.dom.window.Event("visibilitychange"));
      await settle();
    });
    assert.ok(
      !document.body.textContent!.includes("Private synthetic response"),
    );
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
  } finally {
    await page.close();
  }
});

test("evaluation preview and freeze are distinct user actions", async () => {
  let frozen = false;
  const cid = "c".repeat(32),
    tid = "d".repeat(32);
  const page = await mount("http://khipu/eval?view=review", (url, options) => {
    if (url.endsWith(`/campaigns/${cid}`))
      return answer({
        id: cid,
        status: "complete",
        trials: [
          {
            id: tid,
            exercise: "fart",
            condition: "direct_raw",
            status: "completed",
            repetition: 0,
          },
        ],
      });
    if (url.endsWith("/evaluations/preview"))
      return answer({
        sha256: "a".repeat(64),
        plan: {
          diagnostics: { quality_score: null },
          eligibility_reasons: ["synthetic_fixture"],
        },
      });
    if (url.endsWith("/evaluations") && options.method === "POST") {
      frozen = true;
      const body = JSON.parse(options.body as string);
      assert.equal(body.expected, "a".repeat(64));
      assert.equal(body.trial_id, tid);
      return answer({ id: reviewId });
    }
    return answer(reviewResponse(url));
  });
  try {
    async function choose(index: number, value: string) {
      await act(async () => {
        const s = document.querySelectorAll("select")[index];
        s.value = value;
        s.dispatchEvent(new page.dom.window.Event("change", { bubbles: true }));
        await settle();
      });
    }
    await choose(0, cid);
    await choose(1, tid);
    await click("Preview evaluation");
    assert.equal(frozen, false);
    await click("Freeze evaluation");
    assert.equal(frozen, true);
    assert.ok(!page.calls.some((c) => /start|gateway|judge/.test(c.url)));
  } finally {
    await page.close();
  }
});

test("visibility refresh settles a superseded review action", async () => {
  const page = await mount("http://khipu/eval?view=review", (url, options) => {
    if (url.endsWith("/task"))
      return new Promise((_resolve, reject) => {
        options.signal?.addEventListener("abort", () =>
          reject(new DOMException("Aborted", "AbortError")),
        );
      });
    return answer(reviewResponse(url));
  });
  try {
    await click("queue");
    await click("Open task " + reviewId.slice(0, 8));
    await act(async () => {
      document.dispatchEvent(new page.dom.window.Event("visibilitychange"));
      await settle();
    });
    const button = [...document.querySelectorAll("button")].find(
      (b) => b.textContent === "Refresh review data",
    )!;
    assert.equal(button.disabled, false);
    assert.equal(
      document.querySelector('[aria-label="Blind review task"]'),
      null,
    );
  } finally {
    await page.close();
  }
});

const exercisePreset = {
  id: "sound_matter-v1",
  name: "Sound Matter",
  version: "1.0.0",
  sha256: "a".repeat(64),
  configuration: {
    deployment: "khipu-conformance-v1",
    exercises: ["sound_matter"],
    conditions: ["native", "guided", "instrumented"],
    seed: 0,
    max_attempts: 1,
    include_spontaneous: false,
  },
};

test("Quick Setup catalogue is lazy and links to the shared Eval preset without execution", async () => {
  const page = await mount(
    "http://khipu/",
    () => answer({ presets: [exercisePreset] }),
    <Presets />,
  );
  try {
    assert.equal(page.calls.length, 0);
    await act(async () => {
      document.querySelector("summary")!.click();
      await settle();
      await settle();
    });
    await act(async () => {
      const select = document.querySelector("select")!;
      select.value = exercisePreset.id;
      select.dispatchEvent(
        new page.dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    assert.equal(
      document.querySelector("a")!.getAttribute("href"),
      "/eval?view=runs&preset=sound_matter-v1",
    );
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
  } finally {
    await page.close();
  }
});

test("workspace template previews before creation and discards preview on field edits", async () => {
  let created = 0;
  const page = await mount(
    "http://khipu/workspaces",
    (url, options) => {
      if (url.endsWith("/presets"))
        return answer({ presets: [exercisePreset] });
      const body = JSON.parse(options.body as string);
      if (url.endsWith("/templates/preview"))
        return answer({
          sha256: "f".repeat(64),
          preset: exercisePreset,
          workspace: body,
        });
      assert.equal(body.expected, "f".repeat(64));
      assert.equal(body.preset_id, exercisePreset.id);
      return answer({ status: "created" });
    },
    <Presets created={() => created++} />,
  );
  try {
    await act(async () => {
      document.querySelector("summary")!.click();
      await settle();
      await settle();
    });
    await act(async () => {
      const select = document.querySelector("select")!;
      select.value = exercisePreset.id;
      select.dispatchEvent(
        new page.dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    const input = document.querySelector<HTMLInputElement>('[name="name"]')!;
    input.value = "Matter";
    document.querySelector<HTMLInputElement>('[name="slug"]')!.value =
      "matter-test";
    const submit = async () =>
      act(async () => {
        document.querySelector("form")!.dispatchEvent(
          new page.dom.window.Event("submit", {
            bubbles: true,
            cancelable: true,
          }),
        );
        await settle();
      });
    await submit();
    assert.equal(created, 0);
    assert.match(document.body.textContent!, /Create Eval workspace/);
    await act(async () => {
      Object.getOwnPropertyDescriptor(
        page.dom.window.HTMLInputElement.prototype,
        "value",
      )!.set!.call(input, "Changed");
      input.dispatchEvent(
        new page.dom.window.Event("input", { bubbles: true }),
      );
      input.dispatchEvent(
        new page.dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    assert.match(document.body.textContent!, /Preview workspace template/);
    await submit();
    await submit();
    assert.equal(created, 1);
    assert.ok(!page.calls.some((c) => /\/start|\/open|\/restart/.test(c.url)));
  } finally {
    await page.close();
  }
});

test("Runs resolves a selected or workspace preset without freezing or starting", async () => {
  for (const suffix of ["&preset=sound_matter-v1", ""]) {
    const page = await mount("http://khipu/eval?view=runs" + suffix, (url) =>
      answer(
        url.endsWith("/presets/current")
          ? { preset: exercisePreset }
          : url.includes("/presets/")
            ? exercisePreset
            : url.endsWith("/qualification")
              ? { live: { reasons: [] } }
              : { campaigns: [], unavailable: 0 },
      ),
    );
    try {
      assert.equal(
        document.querySelector<HTMLInputElement>('input[type="checkbox"]')!
          .checked,
        false,
      );
      assert.equal(
        document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')[1]
          .checked,
        true,
      );
      assert.match(document.body.textContent!, /Sound Matter · preset v1.0.0/);
      assert.ok(page.calls.every((c) => c.options.method === "GET"));
    } finally {
      await page.close();
    }
  }
});

test("Compare keeps zero distinct from missing and clears drill-down on workspace change", async () => {
  const id = "f".repeat(32);
  const estimate = {
    a: 0,
    b: null,
    difference: null,
    interval_95: null,
    paired_items: 0,
    total_items: 1,
    small_strata: [],
  };
  const comparison = {
    id,
    sha256: "a".repeat(64),
    body: {
      eligibility_reasons: ["synthetic_fixture"],
      coverage: [],
      result: {
        exercises: { sound_matter: estimate },
        composite: null,
        composite_difference_interval_95: null,
      },
    },
  };
  const page = await mount("http://khipu/eval?view=compare", (url) =>
    answer(
      url.endsWith("/comparisons")
        ? { comparisons: [{ id }], unavailable: 0 }
        : url.endsWith(`/comparisons/${id}`)
          ? comparison
          : url.endsWith("/evidence")
            ? { sha256: comparison.sha256, campaigns: [], evaluations: [] }
            : reviewResponse(url),
    ),
  );
  try {
    assert.match(document.body.textContent!, /Compare campaigns/);
    await click("Open comparison " + id.slice(0, 8));
    await act(async () => {
      await settle();
    });
    assert.match(document.body.textContent!, /No assessed score/);
    assert.equal(
      document.querySelectorAll('[aria-label="Paired score bars"] svg').length,
      1,
    );
    assert.equal(
      document
        .querySelector('[aria-label="Paired score bars"] svg rect:last-child')!
        .getAttribute("width"),
      "0",
    );
    assert.match(document.body.textContent!, /Display filters only/);
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
    await act(async () => {
      window.dispatchEvent(
        new page.dom.window.CustomEvent("khipu-workspace-change"),
      );
      await settle();
    });
    assert.equal(
      document.querySelector('[aria-label="Frozen comparison"]'),
      null,
    );
  } finally {
    await page.close();
  }
});

test("a stale workspace preset cannot silently fall back to campaign defaults", async () => {
  const page = await mount("http://khipu/eval?view=runs", (url) =>
    url.endsWith("/presets/current")
      ? answer({ detail: "Workspace preset changed" }, 409)
      : answer(
          url.endsWith("/qualification")
            ? { live: { reasons: [] } }
            : { campaigns: [], unavailable: 0 },
        ),
  );
  try {
    assert.match(document.body.textContent!, /Workspace preset changed/);
    const preview = [...document.querySelectorAll("button")].find(
      (b) => b.textContent === "Preview campaign",
    )!;
    assert.equal(preview.disabled, true);
    await click("Use a custom configuration");
    assert.equal(preview.disabled, false);
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
  } finally {
    await page.close();
  }
});

const portableReport = {
  sha256: "a".repeat(64),
  expected: "b".repeat(64),
  campaigns: 1,
  counts: { references: 0, evaluations: 0, reviews: 0, comparisons: 0 },
  decoded_bytes: 200,
  origin_assurance: "Checksums do not authenticate origin",
  source_workspace: { id: "old" },
  campaign_details: [],
  comparisons: [],
};
function packageListing(url: string) {
  if (url.endsWith("/campaigns"))
    return { campaigns: [{ id: "c".repeat(32), status: "complete" }] };
  if (url.endsWith("/comparisons")) return { comparisons: [] };
  if (url.endsWith("/packages"))
    return { packages: [], unavailable: 0, index: { state: "missing" } };
  throw new Error(`Unexpected package call ${url}`);
}

test("portable export needs preview then explicit byte-bound save without dispatch", async () => {
  let saved = false;
  const page = await mount(
    "http://khipu/eval?view=data",
    (url, options) => {
      if (url.endsWith("/exports/preview")) return answer(portableReport);
      if (url.endsWith("/exports")) {
        assert.equal(
          JSON.parse(options.body as string).expected,
          portableReport.sha256,
        );
        saved = true;
        return answer({ id: "f".repeat(64), origin: "local_export" });
      }
      return answer(packageListing(url));
    },
    <Packages />,
  );
  try {
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
    await act(async () => {
      document
        .querySelector<HTMLInputElement>('input[type="checkbox"]')!
        .click();
      await settle();
    });
    await click("Preview private export");
    assert.equal(saved, false);
    assert.match(document.body.textContent!, /Package SHA-256/);
    await click("Save reviewed export");
    assert.equal(saved, true);
    assert.ok(!page.calls.some((c) => /\/start|\/freeze/.test(c.url)));
  } finally {
    await page.close();
  }
});

test("portable import preserves original text and waits for explicit reviewed import", async () => {
  const documentText = '  {"package":"fixture"}\n';
  let imported = false;
  const page = await mount(
    "http://khipu/eval?view=data",
    (url, options) => {
      if (url.includes("/packages/import")) {
        const body = JSON.parse(options.body as string);
        assert.equal(body.document, documentText);
        if (url.endsWith("/preview")) return answer(portableReport);
        assert.equal(body.expected, portableReport.expected);
        imported = true;
        return answer({ id: "f".repeat(64), origin: "imported_copy" });
      }
      return answer(packageListing(url));
    },
    <Packages />,
  );
  try {
    await act(async () => {
      const input =
        document.querySelector<HTMLInputElement>('input[type="file"]')!;
      Object.defineProperty(input, "files", {
        value: [{ size: 30, text: async () => documentText }],
        configurable: true,
      });
      input.dispatchEvent(
        new page.dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    assert.equal(imported, false);
    await click("Import reviewed archive");
    assert.equal(imported, true);
  } finally {
    await page.close();
  }
});

test("workspace switch aborts portable preview and drops a late private reply", async () => {
  let resolve!: (r: Response) => void;
  const page = await mount(
    "http://khipu/eval?view=data",
    (url) =>
      url.endsWith("/exports/preview")
        ? new Promise((r) => (resolve = r))
        : answer(packageListing(url)),
    <Packages />,
  );
  try {
    await act(async () => {
      document
        .querySelector<HTMLInputElement>('input[type="checkbox"]')!
        .click();
      await settle();
    });
    await click("Preview private export");
    await act(async () => {
      window.dispatchEvent(
        new page.dom.window.CustomEvent("khipu-workspace-change"),
      );
      resolve(
        answer({
          ...portableReport,
          source_workspace: { name: "Private old workspace" },
        }),
      );
      await settle();
    });
    assert.equal(
      document.querySelector('[aria-label="Portable package preview"]'),
      null,
    );
    assert.doesNotMatch(document.body.textContent!, /Private old workspace/);
    assert.ok(
      page.calls.find((c) => c.url.endsWith("/exports/preview"))!.options
        .signal!.aborted,
    );
  } finally {
    await page.close();
  }
});

test("archive opens reproduced scores as read-only evidence and hiding clears it", async () => {
  const id = "d".repeat(64);
  const page = await mount(
    "http://khipu/eval?view=data",
    (url) => {
      if (url.endsWith(`/packages/${id}`))
        return answer({
          ...portableReport,
          id,
          comparisons: [
            {
              id: "a".repeat(32),
              body: {
                eligibility_reasons: ["synthetic_fixture"],
                result: {
                  exercises: {
                    fart: {
                      a: 0,
                      b: null,
                      difference: null,
                      paired_items: 0,
                      total_items: 1,
                      interval_95: null,
                    },
                  },
                },
              },
            },
          ],
        });
      if (url.endsWith("/packages"))
        return answer({
          packages: [{ id, origin: "imported_copy", campaigns: 1, counts: {} }],
          unavailable: 0,
          index: { state: "current" },
        });
      return answer(packageListing(url));
    },
    <Packages />,
  );
  try {
    await click("Open and recompute " + id.slice(0, 8));
    assert.match(
      document.querySelector("tbody")!.textContent!,
      /0.00Unassessable/,
    );
    assert.equal(
      document.querySelector("a[download]")!.getAttribute("href"),
      `/api/owner/benchmark/packages/${id}/download`,
    );
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
    Object.defineProperty(document, "visibilityState", {
      value: "hidden",
      configurable: true,
    });
    await act(async () => {
      document.dispatchEvent(new page.dom.window.Event("visibilitychange"));
      await settle();
    });
    assert.equal(
      document.querySelector('[aria-label="Reproduced archive"]'),
      null,
    );
    assert.equal(document.querySelector("a[download]"), null);
  } finally {
    await page.close();
  }
});

test("release readiness is explicit, stays blocked, and clears on workspace change", async () => {
  const id = "e".repeat(64);
  let fail = false;
  const page = await mount(
    "http://khipu/eval?view=data",
    (url) => {
      if (url.endsWith("/readiness"))
        return fail
          ? answer({ detail: "Package source changed" }, 409)
          : answer({
              package_file_sha256: id,
              sha256: "f".repeat(64),
              gates: [
                {
                  id: "calibration",
                  title: "Listener calibration",
                  status: "not_verified",
                  evidence: "No independent calibration.",
                  next_step: "Collect blind reviews.",
                },
              ],
            });
      if (url.endsWith(`/packages/${id}`))
        return answer({ ...portableReport, id, comparisons: [] });
      if (url.endsWith("/packages"))
        return answer({
          packages: [{ id, origin: "imported_copy", campaigns: 1, counts: {} }],
          unavailable: 0,
          index: { state: "missing" },
        });
      return answer(packageListing(url));
    },
    <Packages />,
  );
  try {
    await click("Open and recompute " + id.slice(0, 8));
    assert.ok(!page.calls.some((c) => c.url.endsWith("/readiness")));
    await click("Check release readiness");
    assert.match(document.body.textContent!, /Scientific release is blocked/);
    assert.match(document.body.textContent!, /Listener calibration/);
    assert.ok(
      document.querySelector(
        `a[href="/api/owner/benchmark/packages/${id}/readiness/download"]`,
      ),
    );
    fail = true;
    await click("Check release readiness");
    assert.match(document.body.textContent!, /Package source changed/);
    assert.equal(document.querySelector(`a[href$="readiness/download"]`), null);
    fail = false;
    await click("Open and recompute " + id.slice(0, 8));
    await click("Check release readiness");
    await act(async () => {
      window.dispatchEvent(new page.dom.window.Event("khipu-workspace-change"));
      await settle();
    });
    assert.equal(
      document.querySelector('[aria-label="Local release review"]'),
      null,
    );
    assert.ok(page.calls.every((c) => c.options.method === "GET"));
  } finally {
    await page.close();
  }
});

test("historical upload sends duplicate fields intact for server rejection", async () => {
  const raw = ' {"record_ids":["first"],"record_ids":[]}\n';
  let received = "";
  const page = await mount("http://khipu/eval?view=data", (url, options) => {
    if (url.endsWith("/exercises")) return answer(recipes);
    if (url.endsWith("/suites"))
      return answer({ suites: [builtin], withheld: 0 });
    if (url.endsWith("/import/preview")) {
      received = String(options.body);
      return answer({ detail: "Duplicate JSON key" }, 422);
    }
    return answer(fixture());
  });
  try {
    await act(async () => {
      const input =
        document.querySelector<HTMLInputElement>('input[type="file"]')!;
      Object.defineProperty(input, "files", {
        value: [
          {
            size: raw.length,
            arrayBuffer: async () => new TextEncoder().encode(raw).buffer,
          },
        ],
        configurable: true,
      });
      input.dispatchEvent(
        new page.dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    assert.equal(received, raw);
    assert.match(document.body.textContent!, /Duplicate JSON key/);
    assert.equal(document.querySelector('[aria-label="Import preview"]'), null);
    assert.ok(!page.calls.some((c) => c.url.includes("/import?")));
  } finally {
    await page.close();
  }
});

for (const failRefresh of [false, true]) {
  test(`comparison refresh removes old evidence when source ${failRefresh ? "fails" : "disappears"}`, async () => {
    const id = "f".repeat(32),
      sha256 = "a".repeat(64);
    let withdrawn = false;
    const comparison = {
      id,
      sha256,
      body: {
        eligibility_reasons: ["synthetic_fixture"],
        coverage: [],
        result: {
          exercises: {},
          composite: null,
          composite_difference_interval_95: null,
        },
      },
    };
    const page = await mount("http://khipu/eval?view=compare", (url) => {
      if (url.endsWith("/comparisons")) {
        if (withdrawn && failRefresh)
          return answer({ detail: "Source unavailable" }, 409);
        return answer({
          comparisons: withdrawn ? [] : [{ id }],
          unavailable: withdrawn ? 1 : 0,
        });
      }
      if (url.endsWith(`/comparisons/${id}`)) return answer(comparison);
      if (url.endsWith("/evidence"))
        return answer({ sha256, campaigns: [], evaluations: [] });
      return answer(reviewResponse(url));
    });
    try {
      await click("Open comparison " + id.slice(0, 8));
      await act(async () => {
        await settle();
      });
      assert.ok(document.querySelector('[aria-label="Frozen comparison"]'));
      withdrawn = true;
      await click("Refresh review data");
      assert.equal(
        document.querySelector('[aria-label="Frozen comparison"]'),
        null,
      );
      assert.equal(
        document.querySelector('[aria-label="Comparison evidence detail"]'),
        null,
      );
    } finally {
      await page.close();
    }
  });
}

test("historical upload binds the original UTF-8 document including BOM and whitespace", async () => {
  const raw = '\uFEFF {"fixture":"ó"}\n',
    hash = "f".repeat(64);
  let saved = false;
  const page = await mount("http://khipu/eval?view=data", (url, options) => {
    if (url.endsWith("/exercises")) return answer(recipes);
    if (url.endsWith("/suites"))
      return answer({ suites: [builtin], withheld: 0 });
    if (url.endsWith("/import/preview")) {
      assert.equal(options.body, raw);
      return answer({ ...builtin, key: hash, file_sha256: hash });
    }
    if (url.includes("/import?")) {
      assert.equal(options.body, raw);
      assert.ok(url.endsWith(`&file_sha256=${hash}`));
      saved = true;
      return answer({ state: "imported" });
    }
    return answer(fixture());
  });
  try {
    await act(async () => {
      const input =
        document.querySelector<HTMLInputElement>('input[type="file"]')!;
      Object.defineProperty(input, "files", {
        value: [
          {
            size: raw.length,
            arrayBuffer: async () => new TextEncoder().encode(raw).buffer,
          },
        ],
        configurable: true,
      });
      input.dispatchEvent(
        new page.dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    await click("Import reviewed package");
    assert.equal(saved, true);
  } finally {
    await page.close();
  }
});

for (const failure of ["withdrawn", "expired"] as const) {
  test(`open comparison stops showing evidence when revalidation is ${failure}`, async () => {
    const id = "f".repeat(32),
      sha256 = "a".repeat(64);
    let withdrawn = false;
    let poll: (() => void) | undefined, expire: (() => void) | undefined;
    const interval = globalThis.setInterval,
      timeout = globalThis.setTimeout;
    const page = await mount(
      "http://khipu/eval?view=compare",
      (url, options) => {
        if (url.endsWith("/comparisons"))
          return answer({ comparisons: [{ id }], unavailable: 0 });
        if (url.endsWith(`/comparisons/${id}`))
          return answer({
            id,
            sha256,
            body: {
              eligibility_reasons: [],
              coverage: [],
              result: {
                exercises: {},
                composite: null,
                composite_difference_interval_95: null,
              },
            },
          });
        if (url.endsWith("/evidence")) {
          if (!withdrawn)
            return answer({ sha256, campaigns: [], evaluations: [] });
          if (failure === "withdrawn")
            return answer({ detail: "Source withdrawn" }, 409);
          return new Promise((_resolve, reject) =>
            options.signal?.addEventListener("abort", () =>
              reject(new DOMException("Aborted", "AbortError")),
            ),
          );
        }
        return answer(reviewResponse(url));
      },
    );
    globalThis.setInterval = ((
      fn: () => void,
      ms: number,
      ...args: unknown[]
    ) => {
      if (ms === 15000) poll = fn;
      return interval(fn, ms, ...args);
    }) as typeof setInterval;
    globalThis.setTimeout = ((
      fn: () => void,
      ms: number,
      ...args: unknown[]
    ) => {
      if (ms === 30000) expire = fn;
      return timeout(fn, ms, ...args);
    }) as typeof setTimeout;
    try {
      await click("Open comparison " + id.slice(0, 8));
      await act(async () => {
        await settle();
      });
      assert.ok(document.querySelector('[aria-label="Frozen comparison"]'));
      withdrawn = true;
      await act(async () => {
        assert.ok(poll);
        poll();
        if (failure === "expired") {
          assert.ok(expire);
          expire();
        }
        await settle();
      });
      assert.equal(
        document.querySelector('[aria-label="Frozen comparison"]'),
        null,
      );
      assert.match(document.body.textContent!, /Comparison unavailable/);
    } finally {
      globalThis.setInterval = interval;
      globalThis.setTimeout = timeout;
      await page.close();
    }
  });
}

async function fill(
  label: string,
  value: string,
  scope: ParentNode = document,
) {
  const field = [...scope.querySelectorAll("label")]
    .find((l) => l.textContent?.startsWith(label))
    ?.querySelector("input,textarea,select") as
    HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
  assert.ok(field, `Missing field: ${label}`);
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      Object.getPrototypeOf(field),
      "value",
    )!.set!.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
    field.dispatchEvent(new window.Event("change", { bubbles: true }));
    await settle();
  });
}
function richTask(): Task {
  const task = reviewResponse("/task") as Task;
  task.rubric.penalty.maximum = 20;
  task.reference.assertions = [
    {
      id: "grounding",
      criterion: "grounding",
      text: "Fixture assertion",
      basis: "synthetic_generator",
      source: "Test generator",
    },
  ];
  return task;
}

test("review UI authors multiple penalties and all claim types with explicit removals and bounds", async () => {
  clearReviewDrafts();
  let submitted: any;
  const task = richTask();
  const page = await mount(
    "http://khipu/eval?view=review",
    () => answer({}),
    <Judge
      task={task}
      busy={false}
      submit={(v) => {
        submitted = v;
      }}
      close={() => {}}
    />,
  );
  try {
    await fill("Reviewer name", "listener");
    await fill("Assessment", "4");
    await fill("Rationale or missing evidence", "Matches fixture");
    await fill("Exact response quote", "Private synthetic response");
    await act(async () => {
      (
        document.querySelector('input[type="checkbox"]') as HTMLInputElement
      ).click();
      await settle();
    });
    for (let i = 0; i < 5; i++) await click("Add penalty");
    assert.equal(
      [...document.querySelectorAll("button")].find(
        (b) => b.textContent === "Add penalty",
      )!.disabled,
      true,
    );
    for (let i = 5; i >= 3; i--) await click(`Remove penalty ${i}`);
    const penalties = [...document.querySelectorAll("fieldset")].filter((f) =>
      /^Penalty \d+$/.test(f.querySelector("legend")?.textContent ?? ""),
    );
    for (const [i, p] of penalties.entries()) {
      await fill("Exact unsupported quote", i ? "response" : "Private", p);
      await fill("Why unsupported", `Evidence reason ${i}`, p);
      await fill("Reference evidence", "grounding", p);
    }
    await fill("Severity", "major", penalties[1]);
    const kinds = [
      "acoustic_description",
      "source_hypothesis",
      "evocation",
      "measurement",
      "unknown",
    ];
    for (let i = 0; i < 40; i++) await click("Add claim");
    assert.equal(
      [...document.querySelectorAll("button")].find(
        (b) => b.textContent === "Add claim",
      )!.disabled,
      true,
    );
    for (let i = 40; i > 5; i--) await click(`Remove claim ${i}`);
    const claims = [...document.querySelectorAll("fieldset")].filter((f) =>
      /^Claim \d+$/.test(f.querySelector("legend")?.textContent ?? ""),
    );
    for (const [i, c] of claims.entries()) {
      await fill("Exact claim quote", "synthetic", c);
      await fill("Claim kind", kinds[i], c);
      await fill(
        "Evidence support",
        i === 0 ? "supported" : i === 1 ? "contradicted" : "undetermined",
        c,
      );
      if (i < 2)
        await act(async () => {
          (
            c.querySelector('input[type="checkbox"]') as HTMLInputElement
          ).click();
          await settle();
        });
    }
    await fill("Response classification", "target");
    await act(async () => {
      const labels = [...document.querySelectorAll("label")];
      (
        labels
          .find((l) => l.textContent?.includes("Response refuses"))!
          .querySelector("input") as HTMLInputElement
      ).click();
      (
        labels
          .find((l) => l.textContent?.includes("I have not seen"))!
          .querySelector("input") as HTMLInputElement
      ).click();
      await settle();
    });
    await click("Submit independent review");
    assert.equal(submitted.penalties.length, 2);
    assert.equal(submitted.penalties[1].severity, "major");
    assert.deepEqual(
      submitted.claims.map((c: any) => c.kind),
      kinds,
    );
    assert.deepEqual(submitted.claims[0].reference_assertions, ["grounding"]);
    assert.equal(submitted.prediction, "target");
    assert.equal(submitted.refusal, true);
    assert.equal(reviewDrafts().length, 1);
    assert.equal(window.localStorage.length, 0);
  } finally {
    clearReviewDrafts();
    await page.close();
  }
});

for (const result of [
  "restored",
  "withdrawn",
  "changed",
  "workspace",
] as const) {
  test(`hidden draft is safely ${result} after explicit resume`, async () => {
    clearReviewDrafts();
    let next = false;
    let submissions = 0;
    const page = await mount(
      "http://khipu/eval?view=review",
      (url, options) => {
        if (url.endsWith("/reviews") && options.method === "POST") {
          submissions++;
          return answer({});
        }
        if (url.endsWith("/task")) {
          if (next && result === "withdrawn")
            return answer({ detail: "Campaign not found" }, 404);
          return answer({
            ...richTask(),
            sha256:
              next && result === "changed" ? "b".repeat(64) : "a".repeat(64),
          });
        }
        return answer(reviewResponse(url));
      },
    );
    try {
      await click("queue");
      await click("Open task " + reviewId.slice(0, 8));
      await fill("Reviewer name", "draft-listener");
      await fill("Rationale or missing evidence", "Private draft rationale");
      await click("Add claim");
      await fill("Exact claim quote", "Private");
      await act(async () => {
        Object.defineProperty(document, "visibilityState", {
          configurable: true,
          value: "hidden",
        });
        document.dispatchEvent(new window.Event("visibilitychange"));
        await settle();
      });
      assert.equal(
        document.querySelector('[aria-label="Blind review task"]'),
        null,
      );
      assert.ok(
        !document.body.textContent!.includes("Private draft rationale"),
      );
      assert.equal(reviewDrafts().length, 1);
      next = true;
      await act(async () => {
        Object.defineProperty(document, "visibilityState", {
          configurable: true,
          value: "visible",
        });
        document.dispatchEvent(new window.Event("visibilitychange"));
        await settle();
      });
      if (result === "workspace") {
        await act(async () => {
          window.dispatchEvent(
            new window.CustomEvent("khipu-workspace-change"),
          );
          await settle();
        });
        assert.equal(reviewDrafts().length, 0);
        assert.ok(!document.body.textContent!.includes("Resume review"));
      } else {
        await click("Resume review " + reviewId.slice(0, 8));
        if (result === "restored") {
          assert.match(
            document.body.textContent!,
            /Draft restored after task verification/,
          );
          assert.equal(
            (document.querySelector("input") as HTMLInputElement).value,
            "draft-listener",
          );
          assert.ok(
            [...document.querySelectorAll("textarea")].some(
              (t) => t.value === "Private draft rationale",
            ),
          );
          assert.equal(
            [...document.querySelectorAll("button")].find(
              (b) => b.textContent === "Submit independent review",
            )!.disabled,
            true,
          );
          await click("Discard draft and close");
          assert.equal(reviewDrafts().length, 0);
        } else
          assert.equal(
            document.querySelector('[aria-label="Blind review task"]'),
            null,
          );
      }
      assert.equal(submissions, 0);
    } finally {
      clearReviewDrafts();
      await page.close();
    }
  });
}

test("draft expiry and workspace changes discard saved fields", async () => {
  clearReviewDrafts();
  const task = richTask();
  const fields = {
    reviewer: "private",
    grades: {},
    prediction: "undetermined",
    refusal: false,
    adjudication: "",
    penalties: [],
    claims: [],
  };
  const page = await mount("http://khipu/eval?view=review", (url) =>
    answer(reviewResponse(url)),
  );
  try {
    saveReviewDraft(task, fields, draftScope());
    const now = Date.now;
    try {
      Date.now = () => now() + 31 * 60 * 1000;
      assert.equal(reviewDrafts().length, 0);
    } finally {
      Date.now = now;
    }
    saveReviewDraft(task, fields, draftScope());
    await act(async () => {
      window.dispatchEvent(new window.CustomEvent("khipu-workspace-change"));
      await settle();
    });
    assert.equal(reviewDrafts().length, 0);
  } finally {
    clearReviewDrafts();
    await page.close();
  }
});

for (const event of ["permission", "hidden", "workspace"]) {
  test(`audition requires explicit load and revokes buffered audio on ${event}`, async () => {
    notePlayback(false);
    const create = URL.createObjectURL,
      revoke = URL.revokeObjectURL;
    const revoked: string[] = [];
    URL.createObjectURL = () => "blob:private-eval";
    URL.revokeObjectURL = (v) => revoked.push(v);
    const page = await mount(
      "http://khipu/eval?view=review",
      () =>
        new Response(new Uint8Array([82, 73, 70, 70]), {
          headers: { "Content-Type": "audio/wav" },
        }),
      <Audition path="/audio/tasks/anonymous?expected=hash" />,
    );
    page.dom.window.HTMLMediaElement.prototype.pause = () => {};
    try {
      assert.equal(page.calls.length, 0);
      await act(async () => {
        notePlayback(true);
        window.dispatchEvent(new window.CustomEvent("khipu-playback-change"));
        await settle();
      });
      assert.equal(page.calls.length, 0);
      await click("Load audition");
      assert.equal(page.calls.length, 1);
      const audio = document.querySelector("audio")!;
      assert.ok(audio && !audio.autoplay && audio.preload === "none");
      await act(async () => {
        if (event === "permission") {
          notePlayback(false);
          window.dispatchEvent(new window.CustomEvent("khipu-playback-change"));
        }
        if (event === "workspace")
          window.dispatchEvent(
            new window.CustomEvent("khipu-workspace-change"),
          );
        if (event === "hidden") {
          Object.defineProperty(document, "visibilityState", {
            configurable: true,
            value: "hidden",
          });
          document.dispatchEvent(new window.Event("visibilitychange"));
        }
        await settle();
      });
      assert.equal(document.querySelector("audio"), null);
      assert.deepEqual(revoked, ["blob:private-eval"]);
    } finally {
      await page.close();
      notePlayback(false);
      URL.createObjectURL = create;
      URL.revokeObjectURL = revoke;
    }
  });
}

test("adjudication draft refuses changed parent evidence even with the same task hash", async () => {
  clearReviewDrafts();
  const task = richTask();
  task.adjudication_reviews = ["1", "2"].map((n) => ({
    id: n.repeat(32),
    grades: {},
    penalties: [],
    claims: [],
    prediction: "undetermined",
    refusal: false,
  }));
  const page = await mount("http://khipu/eval?view=review", (url) => {
    if (url.endsWith("/adjudication-preview"))
      return answer({
        ...task,
        adjudication_reviews: task.adjudication_reviews!.map((r) => ({
          ...r,
          refusal: true,
        })),
      });
    return answer(reviewResponse(url));
  });
  try {
    saveReviewDraft(
      task,
      {
        reviewer: "adjudicator",
        grades: {},
        prediction: "undetermined",
        refusal: false,
        adjudication: "private resolution",
        penalties: [],
        claims: [],
      },
      draftScope(),
    );
    await click("Refresh review data");
    await click("Resume adjudication " + reviewId.slice(0, 8));
    assert.equal(
      document.querySelector('[aria-label="Blind review task"]'),
      null,
    );
    assert.match(document.body.textContent!, /Draft expired or task changed/);
    assert.ok(!document.body.textContent!.includes("private resolution"));
  } finally {
    clearReviewDrafts();
    await page.close();
  }
});

test("review results expose saved claim/penalty evidence and per-artifact unavailability", async () => {
  const id = "7".repeat(32);
  const page = await mount("http://khipu/eval?view=review", (url) => {
    if (url.endsWith("/reviews"))
      return answer({
        reviews: [{ id, evaluation_id: reviewId, reviewer: "listener" }],
        unavailable: 1,
        unavailable_details: [
          { id: "8".repeat(32), reason: "Source journal is missing" },
        ],
      });
    if (url.endsWith(`/reviews/${id}`))
      return answer({
        id,
        body: {
          penalties: [
            {
              severity: "major",
              quote: "exact quote",
              rationale: "evidence reason",
            },
          ],
          claims: [{ kind: "evocation", support: "undetermined" }],
        },
      });
    return answer(reviewResponse(url));
  });
  try {
    assert.match(
      document.body.textContent!,
      /88888888: Source journal is missing/,
    );
    await click("results");
    await fill("Evaluation", reviewId);
    await click("Inspect review " + id.slice(0, 8));
    const detail = document.querySelector(
      '[aria-label="Saved review evidence"]',
    )!;
    assert.match(detail.textContent!, /exact quote/);
    assert.match(detail.textContent!, /evocation/);
    await click("Refresh review data");
    assert.equal(
      document.querySelector('[aria-label="Saved review evidence"]'),
      null,
    );
  } finally {
    await page.close();
  }
});

test("a late audio response cannot restore bytes after playback is revoked", async () => {
  notePlayback(true);
  let resolve!: (value: Response) => void;
  let created = 0;
  const old = URL.createObjectURL;
  URL.createObjectURL = () => {
    created++;
    return "blob:late";
  };
  const page = await mount(
    "http://khipu/eval",
    () =>
      new Promise<Response>((r) => {
        resolve = r;
      }),
    <Audition path="/audio/tasks/test?expected=hash" />,
  );
  try {
    await click("Load audition");
    await act(async () => {
      notePlayback(false);
      window.dispatchEvent(new window.CustomEvent("khipu-playback-change"));
      resolve(
        new Response(new Uint8Array([1]), {
          headers: { "Content-Type": "audio/wav" },
        }),
      );
      await settle();
    });
    assert.equal(created, 0);
    assert.equal(document.querySelector("audio"), null);
  } finally {
    await page.close();
    notePlayback(false);
    URL.createObjectURL = old;
  }
});

const datasetAsset = {
  id: "1".repeat(32),
  sha256: "a".repeat(64),
  body: {
    name: "Generated clip",
    duration_seconds: 12,
    sample_rate: 8000,
    frames: 96000,
    parents: [],
    rights: "generated_fixture",
    source: "test generator",
  },
};
const datasetRow = {
  id: "2".repeat(32),
  sha256: "b".repeat(64),
  body: {
    name: "Test dataset",
    items: [
      {
        id: "item-1",
        exercise: "sound_matter",
        asset_ids: [datasetAsset.id],
        roles: [],
        label: "undetermined",
        label_source: "",
        split: "pilot",
      },
    ],
  },
};
const datasetsListing = {
  audio_assets: [datasetAsset],
  datasets: [datasetRow],
  audio_assets_unavailable: 0,
  datasets_unavailable: 0,
};

test("dataset preview freezes explicit membership and preset links retain the dataset", async () => {
  let saved: Record<string, unknown> = {};
  const page = await mount(
    "http://khipu/eval?view=datasets",
    (url, options) => {
      if (url.endsWith("/datasets/preview"))
        return answer({
          sha256: "c".repeat(64),
          plan: JSON.parse(String(options.body)),
        });
      if (url.endsWith("/datasets") && options.method === "POST") {
        saved = JSON.parse(String(options.body));
        return answer(datasetRow);
      }
      if (url.endsWith("/datasets/" + datasetRow.id)) return answer(datasetRow);
      if (url.includes("/collections/datasets"))
        return answer({
          ...collectionPage,
          rows: datasetsListing.datasets.map((d) => ({
            ...d,
            body: {
              name: d.body.name,
              item_count: d.body.items.length,
              exercises: [...new Set(d.body.items.map((i) => i.exercise))],
            },
          })),
        });
      if (url.endsWith("/datasets")) return answer(datasetsListing);
      if (url.endsWith("/rubrics")) return answer({ rubrics: [] });
      if (url.includes("/activity?")) return answer(fixture());
      return answer({});
    },
  );
  try {
    assert.equal(
      page.calls.filter((c) => c.url.includes("/activity")).length,
      0,
    );
    await fill("Dataset name", "Test dataset");
    await fill("input audio", datasetAsset.id);
    await click("Add item");
    await click("Preview dataset");
    assert.match(document.body.textContent!, /Freeze reviewed dataset/);
    await fill("Description", "Changed draft");
    assert.doesNotMatch(document.body.textContent!, /Freeze reviewed dataset/);
    await click("Preview dataset");
    await click("Freeze reviewed dataset");
    assert.ok(saved);
    assert.equal(saved.expected, "c".repeat(64));
    assert.equal(
      (saved.items as { asset_ids: string[] }[])[0].asset_ids[0],
      datasetAsset.id,
    );
    const link = [...document.querySelectorAll("a")].find(
      (a) => a.textContent === "sound matter conformance preset",
    );
    assert.ok(link?.href.includes(`dataset=${datasetRow.id}`));
    await act(async () => {
      window.dispatchEvent(new window.Event("khipu-workspace-change"));
      await settle();
    });
    assert.doesNotMatch(
      document.body.textContent!,
      /Generated clip|Test dataset/,
    );
  } finally {
    await page.close();
  }
});

test("dataset upload preserves file bytes and provenance without executing a model", async () => {
  let saved: Record<string, unknown> = {};
  const page = await mount(
    "http://khipu/eval?view=datasets",
    (url, options) => {
      if (url.endsWith("/datasets/audio")) {
        saved = JSON.parse(String(options.body));
        return answer(datasetAsset);
      }
      return answer(datasetsListing);
    },
  );
  try {
    const input = document.querySelector('input[type="file"]:not([multiple])')!;
    Object.defineProperty(input, "files", {
      value: [
        {
          name: "fixture.wav",
          size: 4,
          arrayBuffer: async () => new Uint8Array([82, 73, 70, 70]).buffer,
        },
      ],
    });
    await fill("Source / recording provenance", "Test generator");
    await fill("Rights", "generated_fixture");
    await fill("Rights details", "Software fixture");
    input.removeAttribute("required"); // jsdom does not validate mocked FileList.
    await click("Save audio");
    assert.ok(saved);
    assert.equal(saved.content_base64, "UklGRg==");
    assert.equal(saved.source, "Test generator");
    assert.equal(saved.rights, "generated_fixture");
    assert.ok(page.calls.every((c) => !c.url.includes("/campaigns")));
  } finally {
    await page.close();
  }
});

test("retrospective mapping binds the chosen retained revision and clears private text on hide", async () => {
  let mapping: Record<string, unknown> = {};
  const source = fixture().rows[0];
  const page = await mount(
    "http://khipu/eval?view=datasets",
    (url, options) => {
      if (url.endsWith("/datasets/" + datasetRow.id)) return answer(datasetRow);
      if (url.includes("/collections/datasets"))
        return answer({
          ...collectionPage,
          rows: datasetsListing.datasets.map((d) => ({
            ...d,
            body: {
              name: d.body.name,
              item_count: d.body.items.length,
              exercises: [...new Set(d.body.items.map((i) => i.exercise))],
            },
          })),
        });
      if (url.endsWith("/datasets")) return answer(datasetsListing);
      if (url.includes("/activity?")) return answer(fixture());
      if (url.endsWith("/rubrics")) return answer({ rubrics: [] });
      if (url.includes("/responses?"))
        return answer({
          key: source.key,
          sha256: source.sha256,
          responses: [
            {
              path: ["results", "summary"],
              text: "Private retained response",
              sha256: "e".repeat(64),
            },
          ],
          note: "Observational",
        });
      if (url.endsWith("/retrospective/preview")) {
        mapping = JSON.parse(String(options.body));
        return answer({ sha256: "f".repeat(64), plan: mapping });
      }
      if (url.includes("/retrospective?expected="))
        return answer({ id: "3".repeat(32) });
      return answer({});
    },
  );
  try {
    await fill("Dataset revision", datasetRow.id);
    await fill("Retained receipt", source.key);
    assert.match(document.body.textContent!, /Private retained response/);
    await fill(
      "Association evidence and limitations",
      "Generated association only",
    );
    await click("Preview retrospective mapping");
    assert.ok(mapping);
    assert.equal(mapping.receipt_sha256, source.sha256);
    assert.deepEqual(mapping.response_path, ["results", "summary"]);
    await fill("Association evidence and limitations", "Changed association");
    assert.doesNotMatch(
      document.body.textContent!,
      /Create observational review task/,
    );
    await click("Preview retrospective mapping");
    await click("Create observational review task");
    assert.match(document.body.textContent!, /is ready in the review queue/);
    await act(async () => {
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        value: "hidden",
      });
      document.dispatchEvent(new window.Event("visibilitychange"));
      await settle();
    });
    assert.doesNotMatch(
      document.body.textContent!,
      /Private retained response|Changed association/,
    );
  } finally {
    await page.close();
  }
});

test("dataset campaign route resolves and submits its dataset-bound preset", async () => {
  const page = await mount(
    `http://khipu/eval?view=runs&preset=sound_matter-v1&dataset=${datasetRow.id}`,
    (url) => {
      if (url.includes("/presets/"))
        return answer({
          id: "custom",
          name: "Dataset preset",
          version: "1",
          configuration: {
            suite: `dataset-${datasetRow.id}`,
            deployment: "khipu-conformance-v1",
            exercises: ["sound_matter"],
            conditions: ["native"],
            seed: 0,
            include_spontaneous: false,
            max_attempts: 1,
          },
        });
      if (url.endsWith("/campaigns"))
        return answer({ campaigns: [], unavailable: 0 });
      if (url.endsWith("/qualification"))
        return answer({ live: { reasons: [] } });
      return answer({
        sha256: "a".repeat(64),
        runnable: false,
        reasons: [],
        plan: {
          configuration: {},
          subject_invocations: 1,
          process_passes: 1,
          maximum_attempts: 1,
        },
      });
    },
  );
  try {
    assert.ok(
      page.calls.some((c) =>
        c.url.includes(`/presets/sound_matter-v1?dataset=${datasetRow.id}`),
      ),
    );
    await click("Preview campaign");
    const request = page.calls.find((c) =>
      c.url.endsWith("/campaigns/preview"),
    );
    assert.ok(request);
    assert.equal(
      JSON.parse(String(request.options.body)).suite,
      `dataset-${datasetRow.id}`,
    );
  } finally {
    await page.close();
  }
});

test("historical inspector pages original records and clears withdrawn content", async () => {
  const { default: Historical } =
    await import("../web/src/benchmark/Historical.tsx");
  let denied = false;
  const page = await mount(
    "http://khipu/eval?view=data",
    (url) =>
      denied
        ? answer({ detail: "Import not found or currently withheld" }, 404)
        : answer({
            records: [
              {
                original_score: url.includes("offset=20")
                  ? "second-page"
                  : "first-page",
              },
            ],
            total: 21,
            has_more: !url.includes("offset=20"),
            note: "Original schema only",
          }),
    <Historical identifier={"a".repeat(64)} />,
  );
  try {
    await click("Inspect historical responses and scores");
    await fill("Historical record type", "scores");
    assert.match(document.body.textContent!, /first-page/);
    await click("Next records");
    assert.match(document.body.textContent!, /second-page/);
    denied = true;
    await click("Previous records");
    assert.doesNotMatch(document.body.textContent!, /first-page|second-page/);
    assert.match(document.body.textContent!, /withheld/);
  } finally {
    await page.close();
  }
});

const studyMatrix = {
  name: "Fixture process study",
  dataset_id: datasetRow.id,
  comparison_type: "process",
  exercises: ["sound_matter"],
  seed: 0,
  arms: [
    {
      id: "a",
      name: "Native",
      deployment: "khipu-conformance-v1",
      condition: "native",
    },
    {
      id: "b",
      name: "Guided",
      deployment: "khipu-conformance-v1",
      condition: "guided",
    },
  ],
};
const studyPlan = {
  configuration: studyMatrix,
  runnable: true,
  reasons: [],
  maximum_cost_usd: 0,
  arms: studyMatrix.arms,
};
const studyRow = {
  id: "7".repeat(32),
  sha256: "e".repeat(64),
  body: studyPlan,
  campaigns: {},
};
const studyResult = {
  id: "8".repeat(32),
  body: {
    configuration: { study_id: studyRow.id },
    eligibility_reasons: ["synthetic_fixture"],
    coverage: [],
    result: {
      exercises: {
        sound_matter: {
          a: null,
          b: null,
          difference: null,
          paired_items: 0,
          total_items: 1,
        },
      },
      composite: null,
      composite_difference_interval_95: null,
    },
    execution: [
      {
        arm: "a",
        sealed_passes: 1,
        physical_model_calls: 0,
        reported_cost_usd: 0,
        process_wall_ms: 1,
      },
    ],
    fart_classification: [],
    classification_note: "User-declared labels",
  },
};

test("study matrix invalidates edited previews, freezes explicitly and clears private evidence", async () => {
  let frozen: Record<string, unknown> = {};
  const page = await mount("http://khipu/eval?view=studies", (url, options) => {
    if (url.includes("/collections/datasets"))
      return answer({
        ...collectionPage,
        rows: datasetsListing.datasets.map((d) => ({
          ...d,
          body: {
            name: d.body.name,
            item_count: d.body.items.length,
            exercises: [...new Set(d.body.items.map((i) => i.exercise))],
          },
        })),
      });
    if (url.endsWith("/datasets")) return answer(datasetsListing);
    if (url.endsWith("/studies/preview"))
      return answer({
        plan: { ...studyPlan, configuration: JSON.parse(String(options.body)) },
        sha256: "f".repeat(64),
      });
    if (url.endsWith("/studies") && options.method === "POST") {
      frozen = JSON.parse(String(options.body));
      return answer(studyRow);
    }
    if (url.endsWith("/studies"))
      return answer({
        studies: [studyRow],
        study_comparisons: [],
        unavailable: 0,
      });
    if (url.includes(`/studies/${studyRow.id}`)) return answer(studyRow);
    return answer({});
  });
  try {
    assert.equal(
      page.calls.filter((c) => c.url.includes("/activity")).length,
      0,
    );
    await fill("Study dataset", datasetRow.id);
    await click("Preview study matrix");
    assert.match(document.body.textContent!, /Freeze reviewed matrix/);
    await fill("Arm b process", "instrumented");
    assert.doesNotMatch(document.body.textContent!, /Freeze reviewed matrix/);
    await click("Preview study matrix");
    await click("Freeze reviewed matrix");
    assert.equal(frozen.expected, "f".repeat(64));
    assert.equal(
      (frozen.arms as { condition: string }[])[1].condition,
      "instrumented",
    );
    assert.equal(
      page.calls.filter(
        (c) => c.url.endsWith("/start") || c.url.endsWith("/study-deployments"),
      ).length,
      0,
    );
    await act(async () => {
      window.dispatchEvent(new window.Event("khipu-workspace-change"));
      await settle();
    });
    assert.doesNotMatch(
      document.body.textContent!,
      /Fixture process study|Study dataset/,
    );
    assert.match(document.body.textContent!, /Private evidence cleared/);
  } finally {
    await page.close();
  }
});

test("study comparison preserves unassessable results and exports the exact preview digest", async () => {
  let exported = false;
  const page = await mount("http://khipu/eval?view=studies", (url, options) => {
    if (url.includes("/collections/datasets"))
      return answer({
        ...collectionPage,
        rows: datasetsListing.datasets.map((d) => ({
          ...d,
          body: {
            name: d.body.name,
            item_count: d.body.items.length,
            exercises: [...new Set(d.body.items.map((i) => i.exercise))],
          },
        })),
      });
    if (url.endsWith("/datasets")) return answer(datasetsListing);
    if (url.endsWith("/studies"))
      return answer({
        studies: [studyRow],
        study_comparisons: [studyResult],
        unavailable: 0,
      });
    if (url.endsWith(`/studies/${studyRow.id}`)) return answer(studyRow);
    if (url.endsWith("/study-comparisons/preview"))
      return answer({ plan: studyResult.body, sha256: "d".repeat(64) });
    if (url.endsWith("/study-comparisons") && options.method === "POST")
      return answer(studyResult);
    if (url.endsWith("/export/preview"))
      return answer({ sha256: "c".repeat(64) });
    if (url.includes("/export?")) {
      assert.ok(url.endsWith("expected=" + "c".repeat(64)));
      exported = true;
      return answer({ id: "archive" });
    }
    return answer({});
  });
  try {
    await fill("Frozen study", studyRow.id);
    await fill("Comparison arm A", "a");
    await fill("Comparison arm B", "b");
    await click("Preview study comparison");
    assert.match(document.body.textContent!, /Unassessable/);
    assert.match(document.body.textContent!, /not model latency/);
    await click("Save reviewed study comparison");
    await click("Preview portable study export");
    await click("Save portable study archive");
    assert.equal(exported, true);
    assert.equal(
      page.calls.filter((c) => /\/comparisons\/.*\/evidence/.test(c.url))
        .length,
      0,
    );
    assert.equal(page.calls.filter((c) => c.url.endsWith("/start")).length, 0);
  } finally {
    await page.close();
  }
});

const collectionPage = {
  offset: 0,
  limit: 20,
  total: 1,
  has_more: false,
  cohort: "c".repeat(64),
  unavailable: 0,
  checked: 1,
  invalid_locators: 0,
  elapsed_ms: 1,
};

test("artifact routes validate identifiers and bound collection cursors", () => {
  const route = readBenchmarkRoute(
    `/eval?view=studies&study=${studyRow.id}&dataset=../../private&campaign=bad&preset=sound_matter-v1&study_offset=20&study_cohort=${"a".repeat(64)}&asset_offset=20&dataset_offset=9999&dataset_cohort=${"a".repeat(64)}#ignored`,
  );
  assert.equal(route.artifacts.study, studyRow.id);
  assert.equal(route.artifacts.dataset, "");
  assert.equal(route.artifacts.campaign, "");
  assert.equal(route.artifacts.preset, "sound_matter-v1");
  assert.equal(route.pages.study.offset, 20);
  assert.equal(route.pages.asset.offset, 0);
  assert.equal(route.pages.dataset.offset, 0);
  assert.doesNotMatch(
    benchmarkUrl("/eval?view=runs#memory", { campaign: studyRow.id }),
    /memory/,
  );
});

test("dataset selection follows Back/Forward and same-view links while authored text survives", async () => {
  const other = {
    ...datasetRow,
    id: "9".repeat(32),
    body: { ...datasetRow.body, name: "Other dataset" },
  };
  const page = await mount(
    `http://khipu/eval?view=datasets&dataset=${datasetRow.id}`,
    (url) =>
      url.endsWith("/rubrics")
        ? answer({ rubrics: [] })
        : answer(
            url.endsWith("/" + other.id)
              ? other
              : url.endsWith("/" + datasetRow.id)
                ? datasetRow
                : { ...datasetsListing, datasets: [datasetRow, other] },
          ),
  );
  try {
    await fill("Dataset name", "Authored draft");
    await fill("Dataset revision", other.id);
    assert.equal(new URLSearchParams(location.search).get("dataset"), other.id);
    const select = () =>
      [...document.querySelectorAll("label")]
        .find((node) => node.textContent?.startsWith("Dataset revision"))!
        .querySelector("select")!;
    await act(async () => {
      history.back();
      await settle();
    });
    assert.equal(select().value, datasetRow.id);
    await act(async () => {
      history.forward();
      await settle();
    });
    assert.equal(select().value, other.id);
    await act(async () => {
      history.pushState(
        null,
        "",
        `/eval?view=datasets&dataset=${datasetRow.id}`,
      );
      window.dispatchEvent(new PopStateEvent("popstate"));
      await settle();
    });
    assert.equal(select().value, datasetRow.id);
    assert.equal(
      [...document.querySelectorAll("input")].find(
        (node) => node.value === "Authored draft",
      )?.value,
      "Authored draft",
    );
    assert.ok(page.calls.every((call) => call.options.method === "GET"));
  } finally {
    await page.close();
  }
  const reopened = await mount(
    `http://khipu/eval?view=datasets&dataset=${other.id}`,
    (url) =>
      url.endsWith("/rubrics")
        ? answer({ rubrics: [] })
        : answer(
            url.endsWith("/" + other.id)
              ? other
              : { ...datasetsListing, datasets: [datasetRow] },
          ),
  );
  try {
    assert.match(
      document.querySelector('[aria-label="Selected dataset"]')?.textContent ??
        document.body.textContent!,
      /Other dataset/,
    );
    assert.ok(reopened.calls.some((call) => call.url.endsWith("/" + other.id)));
  } finally {
    await reopened.close();
  }
});

test("study selection and all collection pages follow URL history without clearing matrix authoring", async () => {
  const other = {
    ...studyRow,
    id: "9".repeat(32),
    body: {
      ...studyPlan,
      configuration: { ...studyMatrix, name: "Other study" },
    },
  };
  const page = await mount(
    `http://khipu/eval?view=studies&study=${studyRow.id}`,
    (url) => {
      if (url.includes("/datasets"))
        return answer({
          rows: datasetsListing.datasets.map((d) => ({
            ...d,
            body: {
              name: d.body.name,
              item_count: d.body.items.length,
              exercises: [...new Set(d.body.items.map((i) => i.exercise))],
            },
          })),
          ...collectionPage,
          total: 21,
          checked: 20,
          has_more: true,
        });
      if (url.endsWith("/" + other.id)) return answer(other);
      if (url.endsWith("/" + studyRow.id)) return answer(studyRow);
      const params = new URLSearchParams(url.split("?")[1]);
      return answer({
        studies: [studyRow, other],
        study_comparisons: [],
        unavailable: 0,
        studies_page: {
          ...collectionPage,
          offset: Number(params.get("offset") ?? 0),
          total: 21,
          checked: 20,
          has_more: !params.has("offset"),
        },
        comparisons_page: {
          ...collectionPage,
          offset: Number(params.get("comparison_offset") ?? 0),
          total: 21,
          checked: 20,
          has_more: !params.has("comparison_offset"),
        },
      });
    },
  );
  try {
    await fill("Study name", "Matrix draft");
    await fill("Frozen study", other.id);
    assert.equal(new URLSearchParams(location.search).get("study"), other.id);
    await click("Next studies");
    await click("Next study comparisons");
    await click("Next study datasets");
    const params = new URLSearchParams(location.search);
    for (const prefix of ["study", "comparison", "dataset"]) {
      assert.equal(params.get(prefix + "_offset"), "20");
      assert.equal(params.get(prefix + "_cohort"), collectionPage.cohort);
    }
    assert.ok(
      page.calls.some(
        (call) =>
          call.url.includes("/studies?offset=20") &&
          call.url.includes("comparison_offset=20"),
      ),
    );
    await act(async () => {
      history.back();
      await settle();
    });
    assert.equal(
      new URLSearchParams(location.search).has("dataset_offset"),
      false,
    );
    assert.equal(
      [...document.querySelectorAll("input")].find(
        (node) => node.value === "Matrix draft",
      )?.value,
      "Matrix draft",
    );
    await act(async () => {
      history.pushState(null, "", `/eval?view=studies&study=${studyRow.id}`);
      window.dispatchEvent(new PopStateEvent("popstate"));
      await settle();
    });
    assert.match(
      document.querySelector('[aria-label="Frozen study detail"]')!
        .textContent!,
      /Fixture process study/,
    );
    assert.doesNotMatch(
      document.querySelector('[aria-label="Frozen study detail"]')!
        .textContent!,
      /Other study/,
    );
    assert.ok(page.calls.every((call) => call.options.method === "GET"));
  } finally {
    await page.close();
  }
});

test("campaign row selection follows same-view routes and history without starting work", async () => {
  const config = {
    deployment: "khipu-conformance-v1",
    exercises: ["fart"],
    conditions: ["native"],
    seed: 0,
    include_spontaneous: true,
    max_attempts: 1,
  };
  const one = {
    id: "1".repeat(32),
    status: "frozen",
    counts: { planned: 1 },
    configuration: config,
    plan_sha256: "a".repeat(64),
    trials: [],
  };
  const two = { ...one, id: "2".repeat(32), plan_sha256: "b".repeat(64) };
  const page = await mount(
    `http://khipu/eval?view=runs&campaign=${one.id}`,
    (url) =>
      url.endsWith("/rubrics")
        ? answer({ rubrics: [] })
        : answer(
            url.endsWith("/campaigns")
              ? { campaigns: [one, two], unavailable: 0 }
              : url.endsWith("/" + one.id)
                ? one
                : url.endsWith("/" + two.id)
                  ? two
                  : url.endsWith("/qualification")
                    ? { live: { reasons: [] } }
                    : { preset: null },
          ),
  );
  try {
    await click(two.id.slice(0, 12));
    assert.equal(new URLSearchParams(location.search).get("campaign"), two.id);
    assert.match(document.body.textContent!, new RegExp(two.plan_sha256));
    await act(async () => {
      history.back();
      await settle();
    });
    assert.match(document.body.textContent!, new RegExp(one.plan_sha256));
    assert.doesNotMatch(
      document.body.textContent!,
      new RegExp(two.plan_sha256),
    );
    await act(async () => {
      history.pushState(null, "", "/eval?view=runs&campaign=invalid");
      window.dispatchEvent(new PopStateEvent("popstate"));
      await settle();
    });
    assert.doesNotMatch(document.body.textContent!, /Plan SHA-256/);
    assert.ok(!page.calls.some((call) => call.url.endsWith("/invalid")));
    assert.ok(page.calls.every((call) => call.options.method === "GET"));
  } finally {
    await page.close();
  }
});

test("dataset paging starts from a reloaded URL and resets its stored cursor on mutation", async () => {
  const second = {
    ...datasetAsset,
    id: "9".repeat(32),
    body: { ...datasetAsset.body, name: "Later audio" },
  };
  const page = await mount(
    `http://khipu/eval?view=datasets&dataset=${datasetRow.id}&asset_offset=20&asset_cohort=${collectionPage.cohort}`,
    (url) => {
      if (url.endsWith("/rubrics")) return answer({ rubrics: [] });
      if (url.endsWith("/datasets/crop")) return answer(second);
      if (url.endsWith("/" + datasetRow.id)) return answer(datasetRow);
      const later = url.includes("asset_offset=20");
      return answer({
        ...datasetsListing,
        audio_assets: [later ? second : datasetAsset],
        audio_page: {
          ...collectionPage,
          offset: later ? 20 : 0,
          total: 21,
          has_more: !later,
        },
        dataset_page: collectionPage,
      });
    },
  );
  try {
    assert.ok(
      page.calls.some(
        (call) =>
          call.url.includes("asset_offset=20") &&
          call.url.includes("asset_cohort=" + collectionPage.cohort),
      ),
    );
    await fill("Dataset name", "Paging draft");
    await fill("Original file", second.id);
    await click("Save crop");
    assert.equal(
      new URLSearchParams(location.search).has("asset_offset"),
      false,
    );
    assert.equal(
      new URLSearchParams(location.search).get("dataset"),
      datasetRow.id,
    );
    assert.equal(
      [...document.querySelectorAll("input")].find(
        (node) => node.value === "Paging draft",
      )?.value,
      "Paging draft",
    );
    assert.ok(
      !page.calls
        .filter(
          (call) =>
            call.url.includes("/datasets") && call.options.method === "GET",
        )
        .at(-1)!
        .url.includes("asset_offset"),
    );
  } finally {
    await page.close();
  }
});
test("Manage previews provisioning and removal without starting work or deleting sources on browse", async () => {
  const archive = {
    id: "e".repeat(64),
    origin: "imported_copy",
    campaigns: 0,
    counts: { datasets: 1 },
  };
  const page = await mount("http://khipu/eval?view=manage", (url, options) => {
    if (url.endsWith("/capacity"))
      return answer({
        configured: true,
        partial: false,
        elapsed_ms: 1,
        scope: "Filesystem metadata",
        retention: "No automatic deletion",
        limits: {},
        collections: [],
      });
    if (url.includes("/packages"))
      return answer({ packages: [archive], page: collectionPage });
    if (url.endsWith("/provision/preview"))
      return answer({
        sha256: "f".repeat(64),
        plan: JSON.parse(String(options.body)),
      });
    if (url.endsWith("/provision/save"))
      return answer({ dataset: datasetRow, execution_started: false });
    if (url.endsWith("/retention/preview"))
      return answer({
        sha256: "a".repeat(64),
        plan: { copies: [archive.id], original_sources_removed: false },
      });
    if (url.endsWith("/retention/remove"))
      return answer({ status: "removed", original_sources_removed: false });
    return answer({});
  });
  try {
    assert.ok(page.calls.every((c) => c.options.method !== "POST"));
    assert.equal(
      page.calls.filter((c) => c.url.includes("/activity")).length,
      0,
    );
    await fill("Dataset archive", archive.id);
    await fill("Provisioned dataset name", "Local copy");
    await act(async () => {
      const input = [...document.querySelectorAll("label")]
        .find((l) => l.textContent?.includes("I have permission"))!
        .querySelector("input")!;
      input.click();
      await settle();
    });
    await click("Preview dataset provisioning");
    assert.match(document.body.textContent!, /Provision reviewed dataset/);
    await fill("Provisioned dataset name", "Changed copy");
    assert.doesNotMatch(
      document.body.textContent!,
      /Provision reviewed dataset/,
    );
    await click("Preview dataset provisioning");
    await click("Provision reviewed dataset");
    assert.ok(
      document.querySelector<HTMLAnchorElement>(
        `a[href="/eval?view=datasets&dataset=${datasetRow.id}"]`,
      ),
    );
    const sent = page.calls.find((c) => c.url.endsWith("/provision/save"))!;
    assert.equal(
      JSON.parse(String(sent.options.body)).expected,
      "f".repeat(64),
    );
    await act(async () => {
      document
        .querySelector<HTMLInputElement>(".benchmark-choice input")!
        .click();
      await settle();
    });
    await click("Preview archive removal");
    assert.match(document.body.textContent!, /Original audio/);
    assert.ok(!page.calls.some((c) => c.url.endsWith("/retention/remove")));
    await click("Remove reviewed archive copies");
    assert.equal(
      JSON.parse(
        String(
          page.calls.find((c) => c.url.endsWith("/retention/remove"))!.options
            .body,
        ),
      ).expected,
      "a".repeat(64),
    );
    assert.ok(!page.calls.some((c) => c.url.includes("/start")));
    await act(async () => {
      window.dispatchEvent(new window.Event("khipu-workspace-change"));
      await settle();
    });
    assert.match(document.body.textContent!, /Private evidence cleared/);
  } finally {
    await page.close();
  }
});

test("reference batch review invalidates edits and reports partial saves", async () => {
  const page = await mount(
    "http://khipu/eval?view=datasets",
    (url, options) => {
      if (url.endsWith("/references/preview"))
        return answer({
          sha256: "f".repeat(64),
          plan: JSON.parse(String(options.body)),
        });
      if (url.endsWith("/references/save"))
        return answer({
          status: "partial",
          rows: [{ id: "one", body: { item_id: "item-1", author: "curator" } }],
          remaining: 1,
        });
      return answer({});
    },
    <Preparation dataset={datasetRow} onSaved={() => {}} />,
  );
  try {
    await fill("Reference batch JSON", JSON.stringify([{ item_id: "item-1" }]));
    await click("Preview references batch");
    await fill(
      "Reference batch JSON",
      JSON.stringify([{ item_id: "item-1", author: "curator" }]),
    );
    assert.doesNotMatch(
      document.body.textContent!,
      /Save reviewed references batch/,
    );
    await click("Preview references batch");
    await click("Save reviewed references batch");
    assert.match(document.body.textContent!, /partial/);
    assert.match(document.body.textContent!, /retained rows are reused/);
    assert.equal(
      JSON.parse(
        String(
          page.calls.find((c) => c.url.endsWith("/references/save"))!.options
            .body,
        ),
      ).expected,
      "f".repeat(64),
    );
  } finally {
    await page.close();
  }
});

test("dataset reference adjudication previews selected parents and clears stale edits", async () => {
  const refs = ["a", "b"].map((id) => ({
    id: id.repeat(32),
    sha256: id.repeat(64),
    body: {
      dataset_id: datasetRow.id,
      item_id: "item-1",
      author: "curator-" + id,
      parents: [],
      assertions: [{ id: "grounding", text: "Generated fixture assertion" }],
    },
  }));
  const page = await mount(
    "http://khipu/eval?view=datasets",
    (url, options) => {
      if (url.includes("/collections/references"))
        return answer({ ...collectionPage, rows: refs });
      if (url.includes("/reference-annotations/"))
        return answer(refs.find((r) => url.endsWith(r.id)));
      if (url.endsWith("/references/preview"))
        return answer({
          sha256: "f".repeat(64),
          plan: JSON.parse(String(options.body)),
        });
      if (url.endsWith("/references/save"))
        return answer({ status: "complete", rows: [{ id: "c".repeat(32) }] });
      return answer({});
    },
    <ReferenceAdjudication dataset={datasetRow} />,
  );
  try {
    await act(async () => {
      const details = document.querySelector("details")!;
      details.open = true;
      details.dispatchEvent(new window.Event("toggle"));
      await settle();
    });
    await act(async () => {
      for (const i of document.querySelectorAll<HTMLInputElement>(
        'input[type="checkbox"]',
      ))
        i.click();
      await settle();
    });
    await fill("Adjudicating curator", "curator-c");
    await fill("Reference reconciliation rationale", "Fixture reconciliation");
    await fill("Reconciled assertions JSON", "[]");
    await click("Preview reference adjudication");
    const sent = JSON.parse(
      String(
        page.calls.find((c) => c.url.endsWith("/references/preview"))!.options
          .body,
      ),
    );
    assert.deepEqual(
      sent.references[0].parents,
      refs.map((r) => r.id),
    );
    await fill(
      "Reference reconciliation rationale",
      "Revised fixture rationale",
    );
    assert.doesNotMatch(
      document.body.textContent!,
      /Save reference adjudication/,
    );
    await click("Preview reference adjudication");
    await click("Save reference adjudication");
    assert.match(document.body.textContent!, /Adjudicated reference saved/);
  } finally {
    await page.close();
  }
});

test("copied reference drafts clear on failed recheck and late preview cannot restore them", async () => {
  const refs = ["a", "b"].map((n) => ({
    id: n.repeat(32),
    sha256: n.repeat(64),
    body: {
      dataset_id: datasetRow.id,
      item_id: "item-1",
      author: n,
      parents: [],
      assertions: [{ text: "PRIVATE SOURCE CANARY" }],
    },
  }));
  let withdrawn = false;
  let late: ((r: Response) => void) | undefined;
  const page = await mount(
    "http://khipu/eval?view=datasets",
    (url) => {
      if (url.includes("/collections/references"))
        return withdrawn
          ? new Response('{"detail":"source withdrawn"}', { status: 409 })
          : answer({ ...collectionPage, rows: refs });
      if (url.includes("/reference-annotations/"))
        return answer(refs.find((r) => url.endsWith(r.id)));
      if (url.endsWith("/references/preview"))
        return new Promise<Response>((resolve) => {
          late = resolve;
        });
      return answer({});
    },
    <ReferenceAdjudication dataset={datasetRow} />,
  );
  try {
    await act(async () => {
      const d = document.querySelector("details")!;
      d.open = true;
      d.dispatchEvent(new window.Event("toggle"));
      await settle();
    });
    await act(async () => {
      document
        .querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
        .forEach((i) => i.click());
      await settle();
    });
    await click("Use these assertions as an editable draft");
    const textarea = () =>
      [...document.querySelectorAll("label")]
        .find((l) => l.textContent?.includes("Reconciled assertions JSON"))!
        .querySelector("textarea")!;
    assert.match(textarea().value, /PRIVATE SOURCE CANARY/);
    withdrawn = true;
    await click("Refresh references");
    assert.equal(textarea().value, "");
    assert.doesNotMatch(document.body.textContent!, /PRIVATE SOURCE CANARY/);
    assert.match(document.body.textContent!, /Draft cleared/);
    withdrawn = false;
    await click("Refresh references");
    await act(async () => {
      document
        .querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
        .forEach((i) => i.click());
      await settle();
    });
    await fill("Adjudicating curator", "third");
    await fill("Reference reconciliation rationale", "test");
    await fill("Reconciled assertions JSON", "[]");
    await click("Preview reference adjudication");
    assert.ok(late);
    await act(async () => {
      const d = document.querySelector("details")!;
      d.open = false;
      d.dispatchEvent(new window.Event("toggle"));
      await settle();
      late!(answer({ sha256: "f".repeat(64), plan: { text: "LATE CANARY" } }));
      await settle();
    });
    assert.equal(textarea().value, "");
    assert.doesNotMatch(
      document.body.textContent!,
      /LATE CANARY|Save reference adjudication/,
    );
  } finally {
    await page.close();
  }
});

test("crop selection clears with its frames on paging and saving resets stale collection cursors", async () => {
  let wrote = false;
  const second = {
    ...datasetAsset,
    id: "9".repeat(32),
    body: { ...datasetAsset.body, name: "Second page audio" },
  };
  const page = await mount("http://khipu/eval?view=datasets", (url) => {
    if (url.endsWith("/datasets/crop")) {
      wrote = true;
      return answer(second);
    }
    if (url.includes("/datasets")) {
      const later = url.includes("asset_offset=20");
      if (wrote && later)
        return new Response('{"detail":"stale cohort"}', { status: 409 });
      return answer({
        audio_assets: [later ? second : datasetAsset],
        datasets: [datasetRow],
        audio_assets_unavailable: 0,
        datasets_unavailable: 0,
        audio_page: {
          ...collectionPage,
          offset: later ? 20 : 0,
          total: 21,
          checked: later ? 1 : 20,
          has_more: !later,
        },
        dataset_page: collectionPage,
      });
    }
    return answer({});
  });
  try {
    await fill("Original file", datasetAsset.id);
    await click("Next audio");
    const crop = [...document.querySelectorAll("label")]
      .find((l) => l.textContent?.includes("Original file"))!
      .querySelector("select")!;
    assert.equal(crop.value, "");
    assert.ok(
      [...document.querySelectorAll("button")].find(
        (b) => b.textContent === "Save crop",
      )!.disabled,
    );
    await fill("Original file", second.id);
    await click("Save crop");
    const reads = page.calls.filter(
      (c) => c.url.includes("/datasets") && c.options.method === "GET",
    );
    assert.ok(!reads.at(-1)!.url.includes("asset_offset"));
    assert.doesNotMatch(document.body.textContent!, /stale cohort/);
    assert.match(document.body.textContent!, /Exact frame crop saved/);
  } finally {
    await page.close();
  }
});

for (const operation of ["preview", "save"]) {
  for (const event of ["hidden", "workspace", "unmount"]) {
    test(`batch ${operation} late response is discarded after ${event}`, async () => {
      let resolve!: (response: Response) => void;
      let pendingSignal: AbortSignal | undefined;
      let saved = 0;
      const page = await mount(
        "http://khipu/eval",
        (url, options) => {
          if (url.endsWith(`/references/${operation}`)) {
            pendingSignal = options.signal as AbortSignal;
            return new Promise<Response>((r) => {
              resolve = r;
            });
          }
          return answer({ sha256: "a".repeat(64), plan: {} });
        },
        <PrivateEvidence>
          <Preparation dataset={datasetRow} onSaved={() => saved++} />
        </PrivateEvidence>,
      );
      let closed = false;
      try {
        await fill("Reference batch JSON", '[{"item_id":"item-1"}]');
        await click("Preview references batch");
        if (operation === "save") await click("Save reviewed references batch");
        assert.ok(pendingSignal);
        if (event === "unmount") {
          await page.close();
          closed = true;
        } else
          await act(async () => {
            if (event === "workspace")
              window.dispatchEvent(new window.Event("khipu-workspace-change"));
            else {
              Object.defineProperty(document, "visibilityState", {
                configurable: true,
                value: "hidden",
              });
              document.dispatchEvent(new window.Event("visibilitychange"));
            }
            await settle();
          });
        assert.equal(pendingSignal.aborted, true);
        await act(async () => {
          resolve(
            answer(
              operation === "preview"
                ? {
                    sha256: "f".repeat(64),
                    plan: { text: "LATE PRIVATE CANARY" },
                  }
                : {
                    status: "complete",
                    rows: [
                      { id: "late", body: { name: "LATE PRIVATE CANARY" } },
                    ],
                    remaining: 0,
                  },
            ),
          );
          await settle();
        });
        assert.equal(saved, 0);
        assert.doesNotMatch(
          document.body.textContent!,
          /LATE PRIVATE CANARY|Save reviewed references batch/,
        );
      } finally {
        if (!closed) await page.close();
      }
    });
  }
}
