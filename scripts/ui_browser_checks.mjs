// Interface checks for every Khipu view, in headless Chrome over DevTools, muted.
// Read-only: it loads pages, scrolls, presses Tab and, for Observatory, a lens button, which only
// changes what the page shows. It never starts work, saves settings or opens playback.
// It records, per view and width: a screenshot, page height, horizontal overflow, text contrast
// sampled from computed styles, the first Tab stops and whether each shows a focus indicator,
// page exceptions and failing /api/ responses.
//
// usage: node scripts/ui_browser_checks.mjs [base] [output dir] [--theme light|dark|system]
//          [--widths 1440,390] [--wait ms] [--only name,name]
//   base defaults to the Khipu port in scripts/stack.toml (scripts/khipu_base.mjs). Output
//   holds PNGs, report.json and report.md, and shows the workspace's own content: keep it
//   outside the repository.
import { baseOrExit } from "./khipu_base.mjs";
import { VIEWS as ALL_VIEWS, only } from "./ui_views.mjs";
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";

const args = process.argv.slice(2);
const flag = (name, fallback) => {
  const at = args.indexOf(name);
  return at >= 0 ? args.splice(at, 2)[1] : fallback;
};
const THEME = flag("--theme", "system");
const WIDTHS = flag("--widths", "1440,390").split(",").map(Number);
const WAIT = Number(flag("--wait", "8000"));
const ONLY = flag("--only", "");
// --reduced-motion emulates prefers-reduced-motion: reduce and counts animations still running.
const REDUCED = args.includes("--reduced-motion") ? (args.splice(args.indexOf("--reduced-motion"), 1), true) : false;
const BASE = baseOrExit(args[0]);
const OUT = args[1] ?? "/tmp/khipu-ui-checks";
mkdirSync(OUT, { recursive: true });

const VIEWS = only(ALL_VIEWS, ONLY);

const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const port = 9378;
const proc = spawn(chrome, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync("/tmp/khipu-ui-chrome-")}`, "--no-first-run", "--mute-audio", "--hide-scrollbars", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 60 && !targets; i++) {
  try { targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); } catch { await sleep(300); }
}
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiters = new Map();
let events = [];
const pending = new Map();
ws.addEventListener("message", (m) => {
  const d = JSON.parse(m.data);
  if (d.id && waiters.has(d.id)) { waiters.get(d.id)(d); waiters.delete(d.id); }
  if (d.method === "Network.requestWillBeSent") pending.set(d.params.requestId, new URL(d.params.request.url).pathname);
  if (d.method === "Network.responseReceived") {
    const path = pending.get(d.params.requestId);
    if (path?.startsWith("/api/") && d.params.response.status >= 400) events.push({ api: path, status: d.params.response.status });
  }
  if (d.method === "Runtime.exceptionThrown") events.push({ exception: (d.params.exceptionDetails.exception?.description ?? d.params.exceptionDetails.text).slice(0, 200) });
});
const send = (method, params = {}, ms = 30000) => new Promise((r, reject) => {
  const n = ++id;
  waiters.set(n, r);
  ws.send(JSON.stringify({ id: n, method, params }));
  setTimeout(() => { if (waiters.has(n)) { waiters.delete(n); reject(new Error(`${method} timeout`)); } }, ms);
});
const ev = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
await send("Network.enable");
await send("Runtime.enable");
await send("Page.enable");
const media = [
  ...(THEME !== "system" ? [{ name: "prefers-color-scheme", value: THEME }] : []),
  ...(REDUCED ? [{ name: "prefers-reduced-motion", value: "reduce" }] : []),
];
if (media.length) await send("Emulation.setEmulatedMedia", { features: media });

// WCAG contrast of each visible text run against the first opaque background behind it.
const CONTRAST = `(() => {
  const parse = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null; const [r, g, b, a = 1] = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return { r, g, b, a }; };
  const lum = ({ r, g, b }) => [r, g, b].map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const background = (el) => { for (let e = el; e; e = e.parentElement) { const s = getComputedStyle(e); if (s.backgroundImage !== "none") return null; const c = parse(s.backgroundColor); if (c && c.a >= 0.99) return c; } return { r: 255, g: 255, b: 255, a: 1 }; };
  const rows = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement;
    if (!el || seen.has(el) || !n.textContent.trim()) continue;
    seen.add(el);
    const s = getComputedStyle(el); const box = el.getBoundingClientRect();
    if (s.visibility === "hidden" || s.display === "none" || !box.width || !box.height || box.bottom < 0 || box.top > innerHeight) continue;
    const fg = parse(el instanceof SVGElement ? s.fill : s.color); const bg = background(el);
    if (!fg || !bg) continue;
    const size = parseFloat(s.fontSize); const bold = Number(s.fontWeight) >= 700;
    const large = size >= 24 || (bold && size >= 18.66);
    const value = ratio(fg, bg);
    rows.push({ value: Math.round(value * 100) / 100, need: large ? 3 : 4.5, tag: el.tagName.toLowerCase(), cls: String(el.className).slice(0, 60), text: n.textContent.trim().slice(0, 40), size });
  }
  const failing = rows.filter((r) => r.value < r.need);
  return { sampled: rows.length, failing: failing.length, min: rows.length ? Math.min(...rows.map((r) => r.value)) : null, examples: failing.sort((a, b) => a.value - b.value).slice(0, 5) };
})()`;
const FOCUS = `(() => { const e = document.activeElement; if (!e || e === document.body) return null; const s = getComputedStyle(e); const label = e.id && document.querySelector('label[for="' + CSS.escape(e.id) + '"]'); const wrap = e.closest("label");
  // Observatory's nodes draw their focus as a selection ring, a child circle, not an outline.
  const ring = [...e.querySelectorAll(":scope > .obs-selection")].some((c) => { const r = getComputedStyle(c); return parseFloat(r.opacity) > 0 && r.stroke !== "none" && parseFloat(r.strokeWidth) > 0; });
  const visible = (s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0) || s.boxShadow !== "none" || ring;
  return { tag: e.tagName.toLowerCase(), role: e.getAttribute("role"), name: (e.getAttribute("aria-label") || (label || wrap)?.textContent || e.textContent || e.getAttribute("href") || "").trim().replace(/\\s+/g, " ").slice(0, 40), visible }; })()`;

const report = { base: BASE, theme: THEME, widths: WIDTHS, checked_at: new Date().toISOString(), views: [] };
for (const width of WIDTHS) {
  await send("Emulation.setDeviceMetricsOverride", { width, height: width < 500 ? 844 : 900, deviceScaleFactor: 1, mobile: width < 500 });
  for (const [name, path, action] of VIEWS) {
    events = [];
    if (THEME !== "system") {
      await send("Page.navigate", { url: BASE + "/history" });
      await sleep(500);
      await ev(`localStorage.setItem("khipu.theme", ${JSON.stringify(THEME)})`);
    }
    await send("Page.navigate", { url: BASE + path });
    await sleep(WAIT);
    let acted = true;
    if (action?.scroll) acted = await ev(`(() => { const e = document.getElementById(${JSON.stringify(action.scroll)}); if (!e) return false; e.scrollIntoView({ block: "start", behavior: "instant" }); return true; })()`);
    if (action?.press) acted = await ev(`(() => { const b = [...document.querySelectorAll("button")].find((x) => x.firstChild?.textContent?.trim() === ${JSON.stringify(action.press)} || x.textContent.trim() === ${JSON.stringify(action.press)}); if (!b) return false; b.click(); return true; })()`);
    if (action) await sleep(1200);
    const shot = await send("Page.captureScreenshot", { format: "png" });
    const file = `${name}-${width}.png`;
    writeFileSync(`${OUT}/${file}`, Buffer.from(shot.result.data, "base64"));
    const metrics = await ev(`({ height: document.documentElement.scrollHeight, overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth, title: document.querySelector("h1, h2")?.textContent?.trim().slice(0, 60) ?? null, animations: document.getAnimations().filter((a) => a.playState === "running" && (a.effect?.getComputedTiming?.().duration ?? 0) > 1).length, fonts: [...document.fonts].filter((f) => f.status === "loaded").map((f) => f.family.replace(/"/g, "")).filter((v, i, all) => all.indexOf(v) === i) })`);
    const contrast = await ev(CONTRAST);
    await ev(`document.activeElement?.blur(); window.scrollTo(0, 0)`);
    const focus = [];
    // Focus emulation makes the headless page count as focused, as a window with the keyboard is (U8).
    await send("Emulation.setFocusEmulationEnabled", { enabled: true });
    for (let i = 0; i < 25; i++) {
      await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
      await sleep(60);
      focus.push(await ev(FOCUS));
    }
    const stops = focus.filter(Boolean);
    report.views.push({
      name, path, width, file, acted, ...metrics, contrast,
      focus: { stops: stops.length, without_indicator: stops.filter((f) => !f.visible).length, first: stops.slice(0, 8), unmarked: stops.filter((f) => !f.visible) },
      events: events.slice(0, 10),
    });
    process.stderr.write(`${width} ${name}: h=${metrics.height} overflow=${metrics.overflow} contrast<need=${contrast.failing}/${contrast.sampled} focus-no-indicator=${stops.filter((f) => !f.visible).length}/${stops.length} errors=${events.length}\n`);
  }
}
writeFileSync(`${OUT}/report.json`, JSON.stringify(report, null, 1) + "\n");
const lines = [
  `# Khipu interface checks`,
  ``,
  `${report.checked_at} · ${BASE} · theme ${THEME}${REDUCED ? " · reduced motion" : ""} · widths ${WIDTHS.join(", ")} · ${report.views.length} captures`,
  ``,
  `| View | Width | Height | Overflow | Text below need / sampled | Min ratio | Tab stops without indicator | Errors | Running animations |`,
  `| --- | --- | --- | --- | --- | --- | --- | --- | --- |`,
  ...report.views.map((v) => `| ${v.name}${v.acted ? "" : " (action missing)"} | ${v.width} | ${v.height} | ${v.overflow} | ${v.contrast.failing} / ${v.contrast.sampled} | ${v.contrast.min ?? "–"} | ${v.focus.without_indicator} / ${v.focus.stops} | ${v.events.length} | ${v.animations} |`),
];
writeFileSync(`${OUT}/report.md`, lines.join("\n") + "\n");
proc.kill();
process.exit(0);
