import "./station-dom-first.ts";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import assert from "node:assert/strict";
import { test } from "node:test";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";
import { refreshRuntime } from "../web/src/runtime.ts";
import { PRIVATE_LEASE_MS } from "../web/src/privateRead.ts";
import {
  statementChanges,
  sourceData,
  sourceLink,
  exposureState,
  type ResearchSession,
} from "../web/src/researchContext.ts";
registerHooks({
  load(url, context, next) {
    return url.endsWith(".css")
      ? { format: "module", source: "", shortCircuit: true }
      : next(url, context);
  },
});
const { AccountResearch, ResearchSessionView } =
  await import("../web/src/ResearchAccount.tsx");
const { ResearchWorkspace } = await import("../web/src/ResearchWorkspace.tsx");
const { ResearchSource } = await import("../web/src/ResearchSource.tsx");
const fixture = JSON.parse(
  readFileSync(
    new URL("./fixtures/research-context.json", import.meta.url),
    "utf8",
  ),
);
const settle = async () => {
  for (let i = 0; i < 60; i++) await Promise.resolve();
};
const response = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
const textOf = (node: Element) => node.textContent ?? "";

async function mount(
  component: React.ReactNode,
  respond: (path: string, options: RequestInit) => Response | Promise<Response>,
  path = "/history",
) {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "http://khipu.test" + path,
    pretendToBeVisual: true,
  });
  const previous = {
    fetch: globalThis.fetch,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    now: Date.now,
  };
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    history: dom.window.history,
    PopStateEvent: dom.window.PopStateEvent,
    CustomEvent: dom.window.CustomEvent,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  let now = Date.now(),
    serial = 0;
  const timers = new Map<number, { at: number; run: () => void }>();
  globalThis.setTimeout = ((run: () => void, ms = 0) => {
    const id = ++serial;
    timers.set(id, { at: now + ms, run });
    return id;
  }) as typeof setTimeout;
  globalThis.clearTimeout = ((id: number) => {
    timers.delete(id);
  }) as typeof clearTimeout;
  Date.now = () => now;
  const calls: { path: string; options: RequestInit }[] = [];
  globalThis.fetch = (async (
    url: RequestInfo | URL,
    options: RequestInit = {},
  ) => {
    const path = String(url);
    calls.push({ path, options });
    return respond(path, options);
  }) as typeof fetch;
  setWorkspaceContext(null);
  const container = dom.window.document.getElementById("root")!;
  const root = createRoot(container);
  await act(async () => {
    await refreshRuntime().catch(() => {});
    root.render(component);
    await settle();
  });
  const click = async (label: string) => {
    const button = [...container.querySelectorAll("button")].find(
      (b) => textOf(b).trim() === label,
    );
    assert.ok(button, `Missing button ${label}`);
    await act(async () => {
      button.click();
      await settle();
    });
  };
  const select = async (label: string, value: string) => {
    const target = [...container.querySelectorAll("label")]
      .find((l) => textOf(l).trim().startsWith(label))
      ?.querySelector("select");
    assert.ok(target, `Missing select ${label}`);
    await act(async () => {
      target.value = value;
      target.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
      await settle();
    });
  };
  const input = async (label: string, value: string) => {
    const target = [...container.querySelectorAll("label")]
      .find((l) => textOf(l).trim().startsWith(label))
      ?.querySelector("input,textarea") as
      HTMLInputElement | HTMLTextAreaElement | undefined;
    assert.ok(target, `Missing input ${label}`);
    const prototype =
      target.tagName === "TEXTAREA"
        ? dom.window.HTMLTextAreaElement.prototype
        : dom.window.HTMLInputElement.prototype;
    await act(async () => {
      Object.getOwnPropertyDescriptor(prototype, "value")!.set!.call(
        target,
        value,
      );
      target.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
      await settle();
    });
  };
  const advance = async (ms: number) => {
    await act(async () => {
      const until = now + ms;
      for (;;) {
        const next = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
        if (!next || next[1].at > until) break;
        timers.delete(next[0]);
        now = next[1].at;
        next[1].run();
        await settle();
      }
      now = until;
      await settle();
    });
  };
  const hidden = async () => {
    await act(async () => {
      Object.defineProperty(dom.window.document, "visibilityState", {
        value: "hidden",
        configurable: true,
      });
      dom.window.document.dispatchEvent(
        new dom.window.Event("visibilitychange"),
      );
      await settle();
    });
  };
  const close = async () => {
    await act(async () => root.unmount());
    Object.assign(globalThis, {
      fetch: previous.fetch,
      setTimeout: previous.setTimeout,
      clearTimeout: previous.clearTimeout,
    });
    Date.now = previous.now;
    dom.window.close();
  };
  return {
    container,
    calls,
    click,
    select,
    input,
    advance,
    hidden,
    close,
    dom,
  };
}

const reads = (path: string) => {
  if (path === "/runtime.json") return response(fixture.runtime);
  if (path.startsWith("/api/owner/research/local/records/"))
    return response(fixture.record);
  if (path.startsWith("/api/owner/research/local/sessions/"))
    return response(fixture.session);
  if (path.startsWith("/api/owner/research/local/relations/"))
    return response(fixture.relations);
  if (path === "/api/owner/research/local/catalog")
    return response(fixture.catalog);
  if (path === "/api/owner/reasoning/options")
    return response({
      providers: [
        {
          id: "local_structured",
          name: "Local inspection",
          enabled: true,
          locality: "local",
        },
      ],
    });
  if (path.startsWith("/api/owner/memory?"))
    return response({
      records: [{ akousma_id: "akm_fixture", summary: "Synthetic account" }],
    });
  return response({ detail: "Fixture route unavailable" }, 404);
};

test("exact text changes and source guards cannot imply semantic improvement or downgrade a wrapper", () => {
  const result = statementChanges(
    [
      { text: "same", category: "measured", refs: [] },
      { text: "old", category: "inference", refs: [] },
    ],
    [
      { text: "same", category: "answer", refs: [] },
      { text: "new", category: "interpretation", refs: [] },
    ],
  );
  assert.deepEqual(
    result.unchanged.map((s) => s.text),
    ["same"],
  );
  assert.deepEqual(
    result.earlierOnly.map((s) => s.text),
    ["old"],
  );
  assert.equal(
    sourceData({
      kind: "local_passage",
      reference: fixture.localReference.reference_ref,
      local_reference: { ...fixture.localReference, contract: "future/v9" },
    }),
    null,
  );
  assert.equal(sourceLink("javascript:alert('x')"), undefined);
  assert.equal(sourceLink("https://user:secret@example.org"), undefined);
  const turn = structuredClone(fixture.session.turns[0]);
  const ref = turn.research.exposure.reference_refs[0];
  assert.equal(exposureState(turn, ref, "akm_fixture"), "Prepared context");
  assert.equal(exposureState(turn, ref, "another_account"), "Exposure unknown");
  turn.research.exposure.withheld_reference_refs = [ref];
  assert.equal(exposureState(turn, ref, "akm_fixture"), "Exposure unknown");
});

test("rendered initial/return inspection resolves citations and preserves separate page/language/ancestry fields", async () => {
  const view = await mount(
    <ResearchSessionView session={fixture.session as ResearchSession} />,
    reads,
  );
  try {
    assert.match(view.container.textContent!, /A sustained low hum/);
    assert.match(view.container.textContent!, /Exact statement matches only/);
    assert.match(view.container.textContent!, /Prepared context/);
    const citation = "context:" + fixture.localReference.reference_ref;
    await view.click(citation);
    assert.match(view.container.textContent!, /PRIVATE_PASSAGE_CANARY/);
    assert.match(view.container.textContent!, /EDITORIAL_CANARY/);
    assert.match(view.container.textContent!, /Printed page54/);
    assert.match(view.container.textContent!, /PDF sheet50/);
    assert.match(view.container.textContent!, /Original languagees/);
    assert.match(view.container.textContent!, /Editorial paraphrase · en/);
    assert.match(view.container.textContent!, /Shared ancestry/);
    assert.equal(
      view.calls.filter((c) => c.options.method === "POST").length,
      0,
    );
  } finally {
    await view.close();
  }
});

test("source current-version failure withholds private text and does not reconstruct it", async () => {
  const source = fixture.session.turns[0].research.sources.find(
    (s: any) => s.kind === "local_passage",
  );
  const view = await mount(<ResearchSource source={source} />, (path) =>
    path.endsWith("/read")
      ? response({ detail: "Current uses withdrawn" }, 423)
      : reads(path),
  );
  try {
    await view.click("Check current source version");
    assert.doesNotMatch(
      view.container.textContent!,
      /PRIVATE_PASSAGE_CANARY|EDITORIAL_CANARY|fixture:local/,
    );
    assert.match(view.container.textContent!, /Source withheld/);
  } finally {
    await view.close();
  }
});

test("private owner read denial clears the complete research account, including source payloads", async () => {
  let allowed = true;
  const view = await mount(
    <AccountResearch recordId="akm_fixture" />,
    (path) =>
      path.includes("/research/local/") && !allowed
        ? response({ detail: "Permission withheld" }, 423)
        : reads(path),
  );
  try {
    await view.click("context:" + fixture.localReference.reference_ref);
    assert.match(view.container.textContent!, /PRIVATE_PASSAGE_CANARY/);
    allowed = false;
    await view.advance(10000);
    assert.doesNotMatch(
      view.container.textContent!,
      /INITIAL_CANARY|PRIVATE_PASSAGE_CANARY|EDITORIAL_CANARY|UNRESOLVED_CANARY/,
    );
    assert.match(view.container.textContent!, /Permission withheld/);
  } finally {
    await view.close();
  }
});

test("stalled checks expire research payloads independently; hidden and switched workspaces discard late data", async () => {
  let stalled = false;
  const pending: { resolve: (v: Response) => void }[] = [];
  const view = await mount(
    <AccountResearch recordId="akm_fixture" />,
    (path) =>
      path.includes("/research/local/") && stalled
        ? new Promise((resolve) => pending.push({ resolve }))
        : reads(path),
  );
  try {
    await view.click("context:" + fixture.localReference.reference_ref);
    stalled = true;
    await view.advance(PRIVATE_LEASE_MS);
    assert.doesNotMatch(
      view.container.textContent!,
      /INITIAL_CANARY|PRIVATE_PASSAGE_CANARY|EDITORIAL_CANARY/,
    );
    await view.hidden();
    await act(async () => {
      for (const p of pending) p.resolve(response(fixture.session));
      await settle();
    });
    assert.doesNotMatch(view.container.textContent!, /PRIVATE_PASSAGE_CANARY/);
    await act(async () => {
      setWorkspaceContext({
        id: "new",
        slug: "new",
        name: "New",
        kind: "testing",
        generation: "new-generation",
      });
      await settle();
    });
    assert.doesNotMatch(
      view.container.textContent!,
      /PRIVATE_PASSAGE_CANARY|INITIAL_CANARY/,
    );
  } finally {
    await view.close();
  }
});

test("research submission is explicit, bound to the selected account, and never resubmitted by private polling", async () => {
  let submitted: any = null;
  const view = await mount(
    <ResearchWorkspace connected />,
    (path, options) => {
      if (path === "/api/owner/sonicfield/search")
        return response(fixture.publicResult);
      if (path === "/api/owner/research/local/ask") {
        submitted = JSON.parse(options.body as string);
        return response({ id: submitted.request_id, status: "queued" });
      }
      if (path.includes("/research/local/jobs/"))
        return response({ id: submitted?.request_id, status: "queued" });
      return reads(path);
    },
    "/stack/reasoning?record=akm_fixture",
  );
  try {
    await view.advance(250);
    assert.equal(submitted, null);
    await view.input("Public search terms", "listening");
    await view.click("Search public sources");
    await view.click("Select this public source");
    assert.ok(
      textOf(view.container).includes(
        "It does not read the selected sources; choose a text model to use them.",
      ),
    );
    await view.input(
      "Question about this account",
      "PRIVATE_QUESTION_CANARY: Compare these frames.",
    );
    await view.click("Reason with selected context");
    const sent = view.calls.find(
      (c) => c.path === "/api/owner/research/local/ask",
    );
    assert.ok(sent);
    const payload = JSON.parse(sent.options.body as string);
    assert.equal(payload.record_id, "akm_fixture");
    assert.equal(payload.scope.web, false);
    assert.equal(payload.scope.memories, false);
    assert.equal(payload.sonicfield_records.length, 1);
    assert.equal(payload.comparison.kind, "initial_account");
    assert.equal(payload.comparison.sha256, fixture.record.record_sha256);
    assert.deepEqual(payload.local_passages, []);
    await view.advance(PRIVATE_LEASE_MS + 1000);
    assert.equal(
      view.calls.filter((c) => c.path === "/api/owner/research/local/ask")
        .length,
      1,
    );
    assert.equal(
      view.calls.filter((c) => c.path === "/api/owner/sonicfield/search")
        .length,
      1,
    );
    await view.hidden();
    assert.doesNotMatch(
      view.container.textContent!,
      /PRIVATE_QUESTION_CANARY|PRIVATE_PASSAGE_CANARY/,
    );
    assert.equal(view.dom.window.localStorage.length, 0);
    assert.equal(view.dom.window.sessionStorage.length, 0);
  } finally {
    await view.close();
  }
});

test("bounded recipes require a fresh exact preview and never start from an expired or edited selection", async () => {
  let sent: any = null;
  let previews = 0;
  const view = await mount(
    <ResearchWorkspace connected />,
    (path, options) => {
      if (path === "/api/owner/sonicfield/search")
        return response(fixture.publicResult);
      if (path === "/api/owner/research/local/recipes/preview") {
        previews++;
        const input = JSON.parse(options.body as string);
        return response({
          contract: "oida/research-recipe/v1",
          plan_sha256: "a".repeat(64),
          steps: ["selected_context", "reason"],
          selection: input,
          limits: input.recipe.limits,
        });
      }
      if (path === "/api/owner/research/local/ask") {
        sent = JSON.parse(options.body as string);
        return response({ id: sent.request_id, status: "queued" });
      }
      if (path.includes("/research/local/jobs/"))
        return response({ id: sent?.request_id, status: "queued" });
      return reads(path);
    },
    "/stack/reasoning?record=akm_fixture",
  );
  const start = () =>
    [...view.container.querySelectorAll("button")].find(
      (b) => b.textContent === "Start exact bounded recipe",
    )!;
  try {
    await view.advance(250);
    await view.input("Public search terms", "listening");
    await view.click("Search public sources");
    await view.click("Select this public source");
    await view.input(
      "Question about this account",
      "Frame the retained difference",
    );
    await view.select("Workflow", "selected_context_return");
    assert.equal(start().disabled, true);
    assert.equal(previews, 0);
    await view.click("Preview bounded recipe");
    assert.equal(previews, 1);
    assert.equal(start().disabled, false);
    assert.equal(sent, null);
    await view.input("Time limit (seconds)", "45");
    assert.equal(start().disabled, true);
    await view.click("Preview bounded recipe");
    await view.advance(PRIVATE_LEASE_MS + 1000);
    assert.equal(start().disabled, true);
    assert.equal(
      view.container.querySelector('[aria-label="Exact recipe preview"]'),
      null,
    );
    assert.equal(sent, null);
    await view.click("Search public sources");
    await view.click("Select this public source");
    await view.click("Preview bounded recipe");
    await view.click("Start exact bounded recipe");
    const dispatched = JSON.parse(
      view.calls.find((c) => c.path.endsWith("/ask"))!.options.body as string,
    );
    assert.equal(dispatched.recipe_plan_sha256, "a".repeat(64));
    assert.equal(dispatched.recipe.limits.time_seconds, 45);
    assert.deepEqual(dispatched.recipe.capabilities, ["reason", "public_read"]);
    await view.advance(5000);
    assert.equal(view.calls.filter((c) => c.path.endsWith("/ask")).length, 1);
    await view.hidden();
    assert.equal(
      view.container.querySelector('[aria-label="Exact recipe preview"]'),
      null,
    );
    assert.equal(view.dom.window.sessionStorage.length, 0);
  } finally {
    await view.close();
  }
});

test("a definitive recipe admission refusal unlocks fresh selection instead of claiming an unknown dispatch", async () => {
  const view = await mount(
    <ResearchWorkspace connected />,
    (path, options) => {
      if (path === "/api/owner/sonicfield/search")
        return response(fixture.publicResult);
      if (path.endsWith("/recipes/preview"))
        return response({
          contract: "oida/research-recipe/v1",
          plan_sha256: "b".repeat(64),
          steps: ["selected_context", "reason"],
        });
      if (path.endsWith("/ask"))
        return response({ detail: "Exact recipe selection changed" }, 409);
      return reads(path);
    },
    "/stack/reasoning?record=akm_fixture",
  );
  try {
    await view.advance(250);
    await view.input("Public search terms", "listening");
    await view.click("Search public sources");
    await view.click("Select this public source");
    await view.input("Question about this account", "Frame this account");
    await view.select("Workflow", "selected_context_return");
    await view.click("Preview bounded recipe");
    await view.click("Start exact bounded recipe");
    assert.match(view.container.textContent!, /Exact recipe selection changed/);
    assert.doesNotMatch(
      view.container.textContent!,
      /Submission outcome is unknown/,
    );
    const preview = [...view.container.querySelectorAll("button")].find(
      (b) => b.textContent === "Preview bounded recipe",
    )!;
    assert.equal(preview.disabled, false);
    assert.equal(view.calls.filter((c) => c.path.endsWith("/ask")).length, 1);
  } finally {
    await view.close();
  }
});

test("an uncertain submission recovers only after the owner closes its unadmitted identity", async () => {
  let requestId = "";
  const view = await mount(
    <ResearchWorkspace connected />,
    (path, options) => {
      if (path === "/api/owner/sonicfield/search")
        return response(fixture.publicResult);
      if (path.endsWith("/ask")) {
        requestId = JSON.parse(options.body as string).request_id;
        return response({ detail: "Owner unavailable" }, 503);
      }
      if (path.endsWith("/abandon"))
        return response({
          contract: "oida/inquiry-abandonment/v1",
          id: requestId,
          status: "not_admitted",
          automatic_replay: false,
        });
      if (path.includes("/jobs/"))
        return response({ detail: "Inquiry job not found" }, 404);
      return reads(path);
    },
    "/stack/reasoning?record=akm_fixture",
  );
  try {
    await view.advance(250);
    await view.input("Public search terms", "listening");
    await view.click("Search public sources");
    await view.click("Select this public source");
    await view.input("Question about this account", "Frame this account");
    await view.click("Reason with selected context");
    assert.match(view.container.textContent!, /Submission outcome is unknown/);
    await view.advance(2000);
    assert.equal(view.calls.filter((c) => c.path.endsWith("/ask")).length, 1);
    await view.click("Resolve submission with owner");
    assert.match(
      view.container.textContent!,
      /A late arrival with that identity will be refused/,
    );
    assert.doesNotMatch(
      view.container.textContent!,
      /Submission outcome is unknown/,
    );
    const submit = [...view.container.querySelectorAll("button")].find(
      (b) => b.textContent === "Reason with selected context",
    )!;
    assert.equal(submit.disabled, false);
    assert.equal(view.calls.filter((c) => c.path.endsWith("/ask")).length, 1);
    assert.equal(
      view.calls.filter((c) => c.path.endsWith("/abandon")).length,
      1,
    );
  } finally {
    await view.close();
  }
});

test("the local reasoner's output budget is stated before a recipe is previewed", async () => {
  const { RecipeFields, emptyRecipe } =
    await import("../web/src/ResearchRecipe.tsx");
  const draft = { ...emptyRecipe(), mode: "selected_context_return" as const };
  const cases = [
    ["local_ecology", 1200, true],
    ["local_ecology", 2200, false],
    ["local_structured", 1200, false],
  ] as const;
  for (const [provider, outputTokens, shown] of cases) {
    const view = await mount(
      <RecipeFields
        draft={{ ...draft, outputTokens }}
        onChange={() => {}}
        anchor={fixture.record}
        hasLocal={false}
        provider={provider}
      />,
      reads,
    );
    try {
      assert.equal(
        textOf(view.container).includes(
          "Below 2,200 its answer can be cut off",
        ),
        shown,
      );
    } finally {
      await view.close();
    }
  }
});

test("a fallback return names the provider that failed and the one that answered", async () => {
  const session = structuredClone(fixture.session);
  session.turns[0].reasoner = {
    provider_id: "local_structured",
    model_id: "oida-deterministic-v1",
    locality: "local",
  };
  session.turns[0].fallback = {
    used: true,
    from_provider_id: "local_ecology",
    to_provider_id: "local_structured",
  };
  const view = await mount(<ResearchSessionView session={session} />, reads);
  try {
    const text = textOf(view.container);
    assert.ok(text.includes("The selected provider (local_ecology)"));
    assert.ok(
      text.includes("This return came from the fallback (local_structured)"),
    );
  } finally {
    await view.close();
  }
});
