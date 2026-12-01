// 200 % zoom, reduced motion and print on every view (DESIGN.md §9–10, design plan U8), in headless
// Chrome with a new profile. Read-only: it loads pages under emulated media and prints to PDF in
// memory; nothing is saved but the report.
//
// usage: node scripts/media_browser_checks.mjs [base] [out dir] [--only name,name]
import { baseOrExit } from "./khipu_base.mjs";
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { VIEWS, only } from "./ui_views.mjs";

const args = process.argv.slice(2);
const flag = (name, fallback) => {
  const at = args.indexOf(name);
  return at >= 0 ? args.splice(at, 2)[1] : fallback;
};
const ONLY = flag("--only", "");
const BASE = baseOrExit(args[0]);
const OUT = args[1] ?? "/tmp/khipu-media-checks";
mkdirSync(OUT, { recursive: true });
// One visit per page: Observatory's lenses share a path.
const seen = new Set();
const PAGES = only(VIEWS, ONLY).filter(([, path]) => !seen.has(path) && seen.add(path));

const proc = spawn(
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ["--headless=new", "--remote-debugging-port=9385", `--user-data-dir=${mkdtempSync("/tmp/khipu-media-")}`, "--no-first-run", "--mute-audio", "--hide-scrollbars", "about:blank"],
  { stdio: "ignore" },
);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 60 && !targets; i++) {
  try {
    targets = await (await fetch("http://127.0.0.1:9385/json")).json();
  } catch {
    await sleep(300);
  }
}
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiters = new Map();
const errors = [];
ws.addEventListener("message", (m) => {
  const d = JSON.parse(m.data);
  if (d.id && waiters.has(d.id)) {
    waiters.get(d.id)(d);
    waiters.delete(d.id);
  }
  if (d.method === "Runtime.exceptionThrown") errors.push(d.params.exceptionDetails.text);
});
const send = (method, params = {}) =>
  new Promise((r) => {
    const n = ++id;
    waiters.set(n, r);
    ws.send(JSON.stringify({ id: n, method, params }));
  });
const ev = async (expression) =>
  (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
const load = async (path, { width = 1440, height = 900, scale = 1, media = "", features = [] } = {}) => {
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: scale, mobile: false });
  await send("Emulation.setEmulatedMedia", { media, features });
  await send("Page.navigate", { url: BASE + path });
  await sleep(7000);
};
await send("Runtime.enable");
await send("Page.enable");

const results = [];
const check = (name, pass, detail = "") => {
  results.push({ name, pass, detail });
  if (!pass) console.log(`FAIL ${name}${detail ? ` — ${detail}` : ""}`);
};
const overflow = `document.documentElement.scrollWidth - document.documentElement.clientWidth`;

for (const [name, path] of PAGES) {
  // 200 %: a 1440 px window at 200 % lays out 720 CSS pixels at twice the density.
  await load(path, { width: 720, height: 450, scale: 2 });
  const zoom = await ev(overflow);
  check(`${name}: no horizontal scroll at 200 %`, zoom === 0, `${zoom} px`);

  // Reduced motion: nothing loops, and nothing but an instant remains of any transition.
  await load(path, { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  const motion = await ev(`(() => {
    const running = document.getAnimations().filter((a) => a.playState === "running").map((a) => {
      const t = a.effect?.getComputedTiming?.() ?? {};
      return { name: a.animationName || a.transitionProperty || a.constructor.name, duration: t.duration, iterations: t.iterations };
    }).filter((a) => a.iterations === Infinity || (typeof a.duration === "number" && a.duration > 1));
    return running;
  })()`);
  check(`${name}: no motion under reduced motion`, motion.length === 0, JSON.stringify(motion.slice(0, 3)));

  // Print, in the dark theme, so that the light tokens are what prints.
  const dark = await send("Page.addScriptToEvaluateOnNewDocument", { source: `try { localStorage.setItem("khipu.theme", "dark"); } catch {}` });
  await load(path, { media: "print" });
  const print = await ev(`(() => {
    const shown = (sel) => [...document.querySelectorAll(sel)].filter((e) => getComputedStyle(e).display !== "none").length;
    const link = [...document.querySelectorAll('main a[href]:not([href^="#"])')][0];
    return {
      chrome: shown(".rail, .topbar, .run-bar, .inspector, .playback-pill, button"),
      bg: getComputedStyle(document.documentElement).getPropertyValue("--bg").trim(),
      body: getComputedStyle(document.body).backgroundColor,
      link: link ? getComputedStyle(link, "::after").content : "none",
    };
  })()`);
  const pdf = await send("Page.printToPDF", { printBackground: false, preferCSSPageSize: false });
  const pages = pdf.result?.data ? (Buffer.from(pdf.result.data, "base64").toString("latin1").match(/\/Type\s*\/Page[^s]/g) ?? []).length : 0;
  check(`${name}: print hides the rail, bars, inspector and controls`, print.chrome === 0, `${print.chrome} shown`);
  check(`${name}: print uses the light tokens in the dark theme`, print.bg === "#f7f5ef" && print.body === "rgb(255, 255, 255)", `${print.bg} ${print.body}`);
  check(`${name}: printed links carry their target`, print.link === "none" || /\(/.test(print.link), print.link);
  check(`${name}: prints to PDF`, pages > 0, `${pages} pages`);
  await send("Page.removeScriptToEvaluateOnNewDocument", { identifier: dark.result.identifier });
  await ev(`localStorage.removeItem("khipu.theme")`);
  results.at(-1).pages = pages;
  process.stderr.write(`${name}: zoom ${zoom} · motion ${motion.length} · print ${pages} pages\n`);
}

const failed = results.filter((r) => !r.pass);
writeFileSync(`${OUT}/report.json`, JSON.stringify({ base: BASE, checked_at: new Date().toISOString(), pages: PAGES.length, results, errors }, null, 2));
console.log(`\n${results.length - failed.length} of ${results.length} checks passed over ${PAGES.length} pages; ${errors.length} page exceptions`);
proc.kill();
process.exit(failed.length ? 1 : 0);
