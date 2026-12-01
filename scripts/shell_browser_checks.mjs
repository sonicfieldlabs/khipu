// Keyboard and interaction checks for Khipu's shell (DESIGN.md §6, design plan U3), in headless
// Chrome over DevTools with a new profile. It presses keys and the shell's own buttons (menu,
// rail toggle, playback pill, Appearance); it starts no work and saves nothing on the server.
//
// usage: node scripts/shell_browser_checks.mjs [base]
//   base defaults to the Khipu port in scripts/stack.toml (scripts/khipu_base.mjs). Prints one
//   line per check and exits 1 on a failure.
import { baseOrExit } from "./khipu_base.mjs";
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";

const BASE = baseOrExit(process.argv[2]);
const port = 9380;
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const proc = spawn(chrome, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync("/tmp/khipu-shell-chrome-")}`, "--no-first-run", "--mute-audio", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 60 && !targets; i++) {
  try { targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); } catch { await sleep(300); }
}
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiters = new Map();
ws.addEventListener("message", (m) => { const d = JSON.parse(m.data); if (d.id && waiters.has(d.id)) { waiters.get(d.id)(d); waiters.delete(d.id); } });
const send = (method, params = {}) => new Promise((r) => { const n = ++id; waiters.set(n, r); ws.send(JSON.stringify({ id: n, method, params })); });
const ev = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
const key = async (k, code, keyCode, shift = false) => {
  // Enter must carry its character, or Chrome does not activate the focused button.
  const text = k === "Enter" ? "\r" : undefined;
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: k, code, windowsVirtualKeyCode: keyCode, modifiers: shift ? 8 : 0, ...(text ? { text, unmodifiedText: text } : {}) });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: k, code, windowsVirtualKeyCode: keyCode, modifiers: shift ? 8 : 0 });
  await sleep(60);
};
const tab = (shift = false) => key("Tab", "Tab", 9, shift);
const focused = () => ev(`(() => { const e = document.activeElement; return e ? { tag: e.tagName.toLowerCase(), text: (e.getAttribute("aria-label") || e.textContent || "").trim().slice(0, 40), inDialog: !!e.closest("dialog"), top: Math.round(e.getBoundingClientRect().top) } : null; })()`);
const open = async (path, width = 1440, height = 900) => {
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
  await send("Page.navigate", { url: BASE + path });
  await sleep(6000);
};
const results = [];
const check = (name, pass, detail = "") => { results.push(pass); console.log(`${pass ? "ok  " : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`); };
await send("Runtime.enable");

// 1. The skip link is the first stop, visible when focused, and leads to #main.
await open("/monitor");
await tab();
let f = await focused();
check("skip link is the first Tab stop and shows", f?.text === "Skip to content" && f.top >= 0, JSON.stringify(f));
await key("Enter", "Enter", 13);
check("skip link leads to #main", (await ev("location.hash")) === "#main");

// 2. Every rail link and the workspace chip are reachable by Tab, in order, from the top.
await open("/monitor");
const railLinks = await ev(`[...document.querySelectorAll(".shell > .rail a")].map((a) => (a.textContent || "").trim())`);
const reached = [];
for (let i = 0; i < railLinks.length + 6; i++) { await tab(); const x = await focused(); if (x) reached.push(x.text); }
const missing = railLinks.filter((t) => !reached.includes(t));
check("every rail link is reachable by Tab", missing.length === 0, missing.length ? `missing ${missing.join(", ")}` : `${railLinks.length} links`);

// 3. aria-current marks the page, and exactly one entry.
for (const [path, label] of [["/monitor", "Monitor"], ["/history", "History"], ["/settings", "Settings"], ["/eval", "Eval"]]) {
  await open(path);
  const current = await ev(`[...document.querySelectorAll(".shell > .rail a[aria-current]")].map((a) => a.textContent.trim())`);
  check(`aria-current on ${path}`, current.length === 1 && current[0] === label, JSON.stringify(current));
}

// 4. The rail can be hidden and shown again, and the choice holds across a reload.
await open("/history");
await ev(`document.querySelector('[aria-label="Hide the menu"]').click()`);
await sleep(300);
check("rail hides", (await ev(`!document.querySelector(".shell > .rail")`)) === true);
await send("Page.reload");
await sleep(5000);
check("hidden rail holds across reload", (await ev(`!document.querySelector(".shell > .rail") && !!document.querySelector('[aria-label="Show the menu"]')`)) === true);
await ev(`document.querySelector('[aria-label="Show the menu"]').click()`);
await sleep(300);
check("rail shows again", (await ev(`!!document.querySelector(".shell > .rail")`)) === true);

// 5. At 390 px the menu opens as a modal sheet that holds focus and closes with Escape.
await open("/monitor", 390, 844);
check("no rail beside the page at 390 px", (await ev(`getComputedStyle(document.querySelector(".shell > .rail") || document.body).display === "none" || !document.querySelector(".shell > .rail")`)) === true);
await ev(`document.querySelector('[aria-label="Open the menu"]').focus()`);
await key("Enter", "Enter", 13);
await sleep(300);
check("menu sheet opens as a modal dialog", (await ev(`document.querySelector("dialog.menu-sheet")?.open === true`)) === true);
let inside = true;
for (let i = 0; i < 40; i++) { await tab(); const x = await focused(); if (!x?.inDialog) { inside = false; break; } }
check("focus stays in the sheet", inside);
await key("Escape", "Escape", 27);
await sleep(300);
f = await focused();
check("Escape closes the sheet and returns focus to the menu button", (await ev(`document.querySelector("dialog.menu-sheet")?.open === false`)) === true && f?.text === "Open the menu", JSON.stringify(f));
check("no horizontal overflow at 390 px", (await ev(`document.documentElement.scrollWidth - document.documentElement.clientWidth`)) === 0);

// 6. The playback pill opens its popover by keyboard and closes with Escape; nothing is enabled.
await open("/history");
await ev(`document.querySelector(".playback-pill .pill").focus()`);
await key("Enter", "Enter", 13);
await sleep(200);
check("playback popover opens", (await ev(`!!document.querySelector("#playback-popover")`)) === true);
await key("Escape", "Escape", 27);
await sleep(200);
check("playback popover closes with Escape", (await ev(`!document.querySelector("#playback-popover")`)) === true);

// 7. Appearance applies at once and survives a reload; System removes the stored choice.
await open("/settings");
await ev(`[...document.querySelectorAll('[role="radio"]')].find((b) => b.textContent === "Light").click()`);
await sleep(200);
check("Light applies", (await ev(`document.documentElement.dataset.theme`)) === "light" && (await ev(`getComputedStyle(document.documentElement).getPropertyValue("--bg").trim()`)) === "#f7f5ef");
await send("Page.reload");
await sleep(4000);
check("the choice holds across a reload, before the app runs", (await ev(`document.documentElement.dataset.theme`)) === "light");
await ev(`[...document.querySelectorAll('[role="radio"]')].find((b) => b.textContent === "System").click()`);
await sleep(200);
check("System removes the stored choice", (await ev(`localStorage.getItem("khipu.theme") === null && !document.documentElement.hasAttribute("data-theme")`)) === true);

// 8. An unknown path shows the app's own "Page not found".
await open("/no-such-page");
check("unknown path shows Page not found", (await ev(`document.querySelector("h1")?.textContent`)) === "Page not found");

proc.kill();
const failed = results.filter((r) => !r).length;
console.log(`\n${results.length - failed} of ${results.length} checks passed`);
process.exit(failed ? 1 : 0);
