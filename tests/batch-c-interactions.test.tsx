import "./station-dom-first.ts";
import React, { act, lazy, Suspense, useState } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import { test } from "node:test";
import { registerHooks } from "node:module";
import { ListeningDocEditor } from "../web/src/ListeningDocEditor.tsx";
import { ConfirmDialog } from "../web/src/ConfirmDialog.tsx";
import { ViewErrorBoundary } from "../web/src/ViewErrorBoundary.tsx";
import { registerUnsavedDraft } from "../web/src/draftGuards.ts";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";
import {
  applyTheme,
  readTheme,
  storeTheme,
  subscribeTheme,
} from "../web/src/theme.ts";
import { sectionForHash } from "../web/src/stackSections.ts";
registerHooks({
  load(url, context, next) {
    return url.endsWith(".css")
      ? { format: "module", source: "", shortCircuit: true }
      : next(url, context);
  },
});
const { default: SettingsPage } = await import("../web/src/SettingsPage.tsx");
const { default: WorkspacesPage } =
  await import("../web/src/WorkspacesPage.tsx");
Object.assign(globalThis, { HTMLMediaElement: window.HTMLMediaElement });
const { default: App } = await import("../web/src/App.tsx");

const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status });
const settle = () => new Promise((resolve) => setTimeout(resolve, 5));
const revision = {
  text: "Owner revision",
  sha256: "a".repeat(64),
  active: true,
  max_characters: 4000,
  starter: "Default",
  editable: true,
  source: "oida",
};
async function mount(
  component: React.ReactNode,
  respond: (
    url: string,
    options: RequestInit,
  ) => Response | Promise<Response> = () => json({}),
  path = "/settings",
) {
  const dom = new JSDOM(
    '<head><meta name="theme-color"></head><body><button id="trigger">Trigger</button><div id="root"></div></body>',
    { url: "http://khipu" + path, pretendToBeVisual: true },
  );
  const media = new Set<() => void>();
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    history: dom.window.history,
    localStorage: dom.window.localStorage,
    getComputedStyle: dom.window.getComputedStyle,
    Event: dom.window.Event,
    CustomEvent: dom.window.CustomEvent,
    PopStateEvent: dom.window.PopStateEvent,
    HashChangeEvent: dom.window.HashChangeEvent,
    Element: dom.window.Element,
    FormData: dom.window.FormData,
    IS_REACT_ACT_ENVIRONMENT: true,
    requestAnimationFrame: (run: () => void) => {
      run();
      return 0;
    },
    matchMedia: () => ({
      matches: false,
      addEventListener: (_: string, run: () => void) => media.add(run),
      removeEventListener: (_: string, run: () => void) => media.delete(run),
    }),
  });
  dom.window.matchMedia = globalThis.matchMedia;
  dom.window.scrollTo = () => {};
  dom.window.HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  dom.window.HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  setWorkspaceContext(null);
  applyTheme("system");
  const previous = globalThis.fetch;
  const calls: { url: string; options: RequestInit }[] = [];
  globalThis.fetch = (async (url, options = {}) => {
    calls.push({ url: String(url), options });
    return respond(String(url), options);
  }) as typeof fetch;
  const root = createRoot(document.getElementById("root")!);
  await act(async () => {
    root.render(component);
    await settle();
  });
  return {
    dom,
    calls,
    media,
    root,
    async close() {
      await act(async () => root.unmount());
      globalThis.fetch = previous;
      dom.window.close();
    },
  };
}
function button(text: string, scope: ParentNode = document) {
  const found = [...scope.querySelectorAll("button")].find(
    (node) => node.textContent === text,
  );
  assert.ok(found, text);
  return found;
}
async function click(text: string, scope: ParentNode = document) {
  await act(async () => {
    button(text, scope).click();
    await settle();
  });
}
async function edit(value: string) {
  const field = document.querySelector("textarea")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      window.HTMLTextAreaElement.prototype,
      "value",
    )!.set!.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
    await settle();
  });
}
function protectedUnload() {
  const event = new window.Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

test("dirty reload cancellation and failure retain text; only successful reads announce replacement", async () => {
  let response = json(revision);
  const app = await mount(<ListeningDocEditor />, () => response.clone());
  try {
    await edit("Unsaved draft");
    assert.equal(protectedUnload(), true);
    await click("Reload from Disk");
    await click("Cancel");
    assert.equal(app.calls.length, 1);
    assert.equal(document.querySelector("textarea")!.value, "Unsaved draft");
    response = json({ detail: "Owner unavailable" }, 503);
    await click("Reload from Disk");
    await click("Discard changes and reload");
    assert.equal(document.querySelector("textarea")!.value, "Unsaved draft");
    assert.match(
      document.querySelector('[role="alert"]')!.textContent!,
      /Owner unavailable/,
    );
    assert.doesNotMatch(
      document.body.textContent!,
      /Reloaded the current revision/,
    );
    assert.equal(protectedUnload(), true);
    response = json({ ...revision, text: "New owner revision" });
    await click("Reload from Disk");
    await click("Discard changes and reload");
    assert.equal(
      document.querySelector("textarea")!.value,
      "New owner revision",
    );
    assert.match(
      document.body.textContent!,
      /Reloaded the current revision from Oída/,
    );
    assert.equal(protectedUnload(), false);
  } finally {
    await app.close();
  }
});

test("save conflict retains the expected revision and mirror reload stays read-only", async () => {
  let mirror = false;
  const app = await mount(<ListeningDocEditor />, (_url, options) =>
    options.method === "PUT"
      ? json({ detail: "Revision changed" }, 409)
      : json(
          mirror
            ? {
                ...revision,
                editable: false,
                source: "workspace_mirror",
                offline_reason: "Owner unavailable",
              }
            : revision,
        ),
  );
  try {
    await edit("Conflicting draft");
    await click("Save LISTENING.md");
    const write = app.calls.find((call) => call.options.method === "PUT")!;
    assert.deepEqual(JSON.parse(String(write.options.body)), {
      text: "Conflicting draft",
      expected_sha256: revision.sha256,
    });
    assert.equal(
      document.querySelector("textarea")!.value,
      "Conflicting draft",
    );
    assert.match(document.body.textContent!, /Revision changed/);
    mirror = true;
    await click("Reload from Disk");
    await click("Discard changes and reload");
    assert.match(
      document.body.textContent!,
      /Loaded the read-only workspace mirror/,
    );
    assert.doesNotMatch(
      document.body.textContent!,
      /Reloaded the current revision from Oída/,
    );
    assert.equal(document.querySelector("textarea")!.readOnly, true);
    assert.equal(button("Save LISTENING.md").disabled, true);
  } finally {
    await app.close();
  }
});

test("workspace replacement aborts pending document reads and rejects a late old revision", async () => {
  let resolve!: (response: Response) => void;
  const app = await mount(
    <ListeningDocEditor />,
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  try {
    await act(async () => {
      window.dispatchEvent(new window.Event("khipu-workspace-change"));
      resolve(json(revision));
      await settle();
    });
    assert.equal(app.calls[0].options.signal?.aborted, true);
    assert.equal(document.querySelector("textarea")!.value, "");
    assert.equal(document.querySelector("textarea")!.readOnly, true);
    assert.match(document.body.textContent!, /The workspace changed/);
    assert.doesNotMatch(
      document.body.textContent!,
      /Owner revision|Reloaded the current revision/,
    );
  } finally {
    await app.close();
  }
});

test("workspace action asks about the retained draft and restores protection after refusal or failure", async () => {
  const ws = {
    id: "one",
    slug: "one",
    name: "Workspace one",
    kind: "project",
    description: "",
    archived: false,
    counts: { records: 0, runs: 0, programs: 0 },
  };
  let status = 503;
  const app = await mount(<WorkspacesPage />, (url) =>
    url.endsWith("/restart")
      ? json(
          status === 200
            ? { status: "pending_restart" }
            : { detail: "Restart failed" },
          status,
        )
      : url.endsWith("/transport/state")
        ? json({ active: 0 })
        : json({
            workspaces: [ws],
            active_id: ws.id,
            pending_id: null,
            restart_available: true,
            restart_in_progress: false,
          }),
  );
  const stop = registerUnsavedDraft("LISTENING.md");
  try {
    window.confirm = () => false;
    await click("Restart Khipu");
    await click("Restart Khipu", document.querySelector("dialog")!);
    assert.equal(
      app.calls.some((call) => call.url.endsWith("/restart")),
      false,
    );
    assert.equal(protectedUnload(), true);
    window.confirm = () => true;
    await click("Restart Khipu");
    await click("Restart Khipu", document.querySelector("dialog")!);
    assert.match(document.body.textContent!, /Restart failed/);
    assert.equal(protectedUnload(), true);
    status = 200;
    await click("Restart Khipu");
    await click("Restart Khipu", document.querySelector("dialog")!);
    assert.equal(
      protectedUnload(),
      true,
      "pending restart cannot waive protection indefinitely",
    );
  } finally {
    stop();
    await app.close();
  }
});

test("theme keyboard selection moves focus and only the checked choice is in the Tab sequence", async () => {
  const app = await mount(<SettingsPage />, (url) =>
    url.includes("/station")
      ? json({ detail: "Sharing unavailable" }, 503)
      : json(
          url === "/build-info.json"
            ? { commit: "fixture", dirty: true, built_at: "fixture" }
            : {},
        ),
  );
  try {
    const radio = (choice: string) =>
      document.querySelector<HTMLButtonElement>(
        `[data-theme-choice="${choice}"]`,
      )!;
    radio("system").focus();
    for (const [key, choice] of [
      ["ArrowRight", "light"],
      ["ArrowDown", "dark"],
      ["End", "system"],
      ["Home", "light"],
      ["ArrowLeft", "system"],
    ]) {
      await act(async () => {
        document.activeElement!.dispatchEvent(
          new window.KeyboardEvent("keydown", {
            key,
            bubbles: true,
            cancelable: true,
          }),
        );
        await settle();
      });
      assert.equal(document.activeElement, radio(choice));
      assert.equal(radio(choice).getAttribute("aria-checked"), "true");
      assert.deepEqual(
        [...document.querySelectorAll('[role="radio"]')].filter(
          (node) => (node as HTMLElement).tabIndex === 0,
        ),
        [radio(choice)],
      );
    }
    assert.equal(app.media.size, 1);
    await act(async () => {
      localStorage.setItem("khipu.theme", "dark");
      window.dispatchEvent(
        new window.StorageEvent("storage", { key: "khipu.theme" }),
      );
      await settle();
    });
    assert.equal(radio("dark").getAttribute("aria-checked"), "true");
    assert.equal(document.documentElement.dataset.theme, "dark");
    await act(async () => {
      localStorage.clear();
      window.dispatchEvent(new window.StorageEvent("storage", { key: null }));
      await settle();
    });
    assert.equal(radio("system").getAttribute("aria-checked"), "true");
  } finally {
    await app.close();
  }
});

test("one shell observer handles system chrome color and blocked storage keeps the chosen theme", async () => {
  const app = await mount(<div />);
  const stop = subscribeTheme(() => {});
  const stopChart = subscribeTheme(() => {});
  try {
    assert.equal(app.media.size, 1);
    document.documentElement.style.setProperty("--bg", "#123456");
    for (const changed of app.media) changed();
    assert.equal(
      document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')!
        .content,
      "#123456",
    );
    const storage = globalThis.localStorage;
    Object.assign(globalThis, {
      localStorage: {
        getItem() {
          throw new Error("blocked");
        },
        setItem() {
          throw new Error("blocked");
        },
        removeItem() {
          throw new Error("blocked");
        },
      },
    });
    try {
      storeTheme("dark");
      assert.equal(readTheme(), "dark");
      assert.equal(document.documentElement.dataset.theme, "dark");
    } finally {
      Object.assign(globalThis, { localStorage: storage });
    }
  } finally {
    stopChart();
    stop();
    assert.equal(app.media.size, 0);
    await app.close();
  }
});

test("native modal does not intercept Tab and restores focus after cancellation", async () => {
  function DialogHost() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button onClick={() => setOpen(true)}>Open modal</button>
        {open && (
          <ConfirmDialog
            title="Empty modal"
            confirm="Confirm"
            onConfirm={() => setOpen(false)}
            onCancel={() => setOpen(false)}
          >
            <audio controls />
          </ConfirmDialog>
        )}
      </>
    );
  }
  const app = await mount(<DialogHost />);
  try {
    button("Open modal").focus();
    await click("Open modal");
    const dialog = document.querySelector("dialog")!;
    assert.equal(dialog.open, true);
    const tab = new window.KeyboardEvent("keydown", {
      key: "Tab",
      bubbles: true,
      cancelable: true,
    });
    button("Cancel").dispatchEvent(tab);
    assert.equal(tab.defaultPrevented, false);
    await act(async () => {
      dialog.dispatchEvent(new window.Event("cancel", { cancelable: true }));
      await settle();
    });
    assert.equal(document.querySelector("dialog"), null);
    assert.equal(document.activeElement, button("Open modal"));
  } finally {
    await app.close();
  }
});

test("nested modal cancellation preserves its parent and returns to the inner opener", async () => {
  function Host() {
    const [outer, setOuter] = useState(false),
      [inner, setInner] = useState(false);
    return (
      <>
        <button onClick={() => setOuter(true)}>Open outer</button>
        {outer && (
          <ConfirmDialog
            title="Outer"
            confirm="Close outer"
            onCancel={() => setOuter(false)}
            onConfirm={() => setOuter(false)}
          >
            <button onClick={() => setInner(true)}>Open inner</button>
            {inner && (
              <ConfirmDialog
                title="Inner"
                confirm="Close inner"
                onCancel={() => setInner(false)}
                onConfirm={() => setInner(false)}
              >
                <audio controls />
              </ConfirmDialog>
            )}
          </ConfirmDialog>
        )}
      </>
    );
  }
  const app = await mount(<Host />);
  try {
    button("Open outer").focus();
    await click("Open outer");
    button("Open inner").focus();
    await click("Open inner");
    const inner = document.querySelectorAll("dialog")[1];
    const escape = new window.KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    });
    inner.querySelector("audio")!.dispatchEvent(escape);
    assert.equal(escape.defaultPrevented, false);
    await act(async () => {
      inner.dispatchEvent(
        new window.Event("cancel", { bubbles: true, cancelable: true }),
      );
      await settle();
    });
    assert.equal(document.querySelectorAll("dialog").length, 1);
    assert.equal(document.querySelector("dialog")!.open, true);
    assert.equal(document.activeElement?.textContent, "Open inner");
  } finally {
    await app.close();
  }
});

test("malformed fragments keep the shell usable and non-Stack section anchors stay on their view", async () => {
  assert.equal(sectionForHash("#%"), null);
  assert.equal(sectionForHash("#%E0%A4%A"), null);
  const app = await mount(
    <App />,
    (url) =>
      url.includes("/station")
        ? json({ detail: "Sharing unavailable" }, 503)
        : json(
            url === "/runtime.json"
              ? {
                  dashboard: true,
                  owner_controls: false,
                  intake: false,
                  ingress: "public",
                  workspace_mode: "legacy",
                  workspace: null,
                }
              : {},
          ),
    "/settings#%E0%A4%A",
  );
  try {
    assert.match(document.body.textContent!, /Settings need Khipu/);
    await act(async () => {
      location.hash = "memory";
      window.dispatchEvent(new window.HashChangeEvent("hashchange"));
      await settle();
    });
    assert.equal(location.pathname, "/settings");
    assert.equal(location.hash, "#memory");
    await act(async () => {
      history.pushState(null, "", "/stack#%E0%A4%A");
      window.dispatchEvent(new window.PopStateEvent("popstate"));
      window.dispatchEvent(new window.HashChangeEvent("hashchange"));
      await settle();
    });
    assert.equal(location.pathname, "/stack");
    assert.ok(document.querySelector(".shell"));
    await act(async () => {
      location.hash = "memory";
      window.dispatchEvent(new window.HashChangeEvent("hashchange"));
      await settle();
    });
    assert.equal(location.pathname, "/stack/memory");
    assert.ok(app.calls.every((call) => call.options.method === "GET"));
  } finally {
    await app.close();
  }
});

test("view errors recover explicitly and failed lazy imports offer reload without dispatch", async () => {
  let broken = true;
  function Child() {
    if (broken) throw new Error("Render failure");
    return <p>Recovered view</p>;
  }
  const original = console.error;
  console.error = () => {};
  const app = await mount(
    <ViewErrorBoundary view="Eval" resetKey="runs">
      <Child />
    </ViewErrorBoundary>,
  );
  try {
    assert.match(document.body.textContent!, /Eval could not open/);
    broken = false;
    await click("Retry view");
    assert.match(document.body.textContent!, /Recovered view/);
    const Failed = lazy(() =>
      Promise.reject(new Error("Missing downloaded module")),
    );
    await act(async () => {
      app.root.render(
        <ViewErrorBoundary view="Eval" resetKey="studies">
          <Suspense fallback="Loading">
            <Failed />
          </Suspense>
        </ViewErrorBoundary>,
      );
      await settle();
    });
    assert.match(document.body.textContent!, /Eval could not open/);
    assert.ok(button("Reload page"));
    assert.equal(app.calls.length, 0);
  } finally {
    await app.close();
    console.error = original;
  }
});
