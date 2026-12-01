import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { JSDOM } from "jsdom";

const dom = new JSDOM(
  '<!doctype html><html><head><meta name="theme-color" content=""></head><body></body></html>',
  { url: "http://localhost/stack" },
);
let dark = false;
const listeners = new Set<() => void>();
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  localStorage: dom.window.localStorage,
  getComputedStyle: dom.window.getComputedStyle,
  Event: dom.window.Event,
  matchMedia: () => ({
    get matches() {
      return dark;
    },
    addEventListener: (_: string, f: () => void) => listeners.add(f),
    removeEventListener: (_: string, f: () => void) => listeners.delete(f),
  }),
});
const { applyTheme, effectiveTheme, readTheme, storeTheme, subscribeTheme } =
  await import("../web/src/theme.ts");

test("a stored choice sets data-theme; System stores nothing and follows the OS", () => {
  const root = document.documentElement;
  assert.equal(readTheme(), "system");
  storeTheme("dark");
  assert.equal(localStorage.getItem("khipu.theme"), "dark");
  assert.equal(root.getAttribute("data-theme"), "dark");
  assert.equal(effectiveTheme(), "dark");
  storeTheme("system");
  assert.equal(localStorage.getItem("khipu.theme"), null);
  assert.equal(root.hasAttribute("data-theme"), false);
  assert.equal(effectiveTheme(), "light");
  dark = true;
  assert.equal(effectiveTheme(), "dark");
  dark = false;
});

test("subscribers hear a choice and an OS change, and stop when unsubscribed", () => {
  let calls = 0;
  const stop = subscribeTheme(() => calls++);
  applyTheme("light");
  for (const f of listeners) f();
  assert.equal(calls, 2);
  stop();
  applyTheme("dark");
  assert.equal(calls, 2);
  storeTheme("system");
});

test("the boot script applies a stored choice before the app loads, and ignores others", () => {
  const source = readFileSync(
    new URL("../web/public/theme-boot.js", import.meta.url),
    "utf8",
  );
  for (const [stored, expected] of [
    ["dark", "dark"],
    ["light", "light"],
    ["purple", null],
  ] as const) {
    const page = new JSDOM("<!doctype html><html></html>", {
      url: "http://localhost/",
    });
    page.window.localStorage.setItem("khipu.theme", stored);
    runInNewContext(source, {
      localStorage: page.window.localStorage,
      document: page.window.document,
    });
    assert.equal(
      page.window.document.documentElement.getAttribute("data-theme"),
      expected,
    );
  }
});
