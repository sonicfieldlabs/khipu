// Browser checks for the Station page (/station), in a headed Chrome over DevTools, muted.
// The stack must be running with sharing on. Nothing here changes Khipu's settings or starts work;
// it toggles the page's playback session, which the page does itself.
//
// usage: node scripts/station_page_browser_checks.mjs [base] [output dir] [--session <kind:id>] [--package <name>]
//          [--theme light|dark|system]  (sets khipu.theme before every load, since U7)
//   base defaults to the Khipu port in scripts/stack.toml (scripts/khipu_base.mjs); a Serve
//   origin may be given instead.
import { baseOrExit } from "./khipu_base.mjs";
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";

const args = process.argv.slice(2);
const flag = (name) => {
  const at = args.indexOf(name);
  return at >= 0 ? args.splice(at, 2)[1] : undefined;
};
const SESSION = flag("--session") ?? "loop:q1-station-loop-211432";
const PACKAGE = flag("--package");
const THEME = flag("--theme") ?? "system";
const BASE = baseOrExit(args[0]);
const OUT = args[1] ?? "/tmp/station-page-checks";
mkdirSync(OUT, { recursive: true });

const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const port = 9361;
const proc = spawn(chrome, [`--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync("/tmp/station-chrome-")}`, "--no-first-run", "--no-default-browser-check", "--mute-audio", "--window-size=1500,1000", "about:blank"], { stdio: "ignore" });
// Close the browser however the script ends, so a failed run never holds the port for the next.
process.on("exit", () => proc.kill());
for (const event of ["uncaughtException", "unhandledRejection"])
  process.on(event, (error) => {
    console.error(error);
    process.exit(1);
  });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const step = (label) => process.stderr.write(`[${new Date().toISOString().slice(11, 19)}] ${label}\n`);
let targets;
for (let i = 0; i < 60 && !targets; i++) {
  try { targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); } catch { await sleep(500); }
}
const page = targets.find((t) => t.type === "page");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiters = new Map();
const errors = [];
const requests = [];
ws.addEventListener("message", (m) => {
  const d = JSON.parse(m.data);
  if (d.id && waiters.has(d.id)) { waiters.get(d.id)(d); waiters.delete(d.id); }
  if (d.method === "Runtime.exceptionThrown") errors.push((d.params.exceptionDetails.exception?.description ?? d.params.exceptionDetails.text).slice(0, 300));
  if (d.method === "Runtime.consoleAPICalled" && d.params.type === "error") errors.push("console: " + JSON.stringify(d.params.args.map((a) => a.value ?? a.description)).slice(0, 300));
  if (d.method === "Network.responseReceived") {
    const url = new URL(d.params.response.url);
    if (url.pathname.startsWith("/api/")) requests.push({ at: Date.now(), path: url.pathname, status: d.params.response.status });
  }
});
const send = (method, params = {}, ms = 30000) => new Promise((r, reject) => {
  const n = ++id;
  waiters.set(n, r);
  ws.send(JSON.stringify({ id: n, method, params }));
  setTimeout(() => { if (waiters.has(n)) { waiters.delete(n); reject(new Error(`${method} did not answer in ${ms} ms`)); } }, ms);
});
const ev = async (expr) => {
  const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description ?? "evaluate failed");
  return r.result.result?.value;
};
const until = async (expr, ms = 20000) => {
  for (let t = 0; t < ms; t += 250) { if (await ev(expr)) return true; await sleep(250); }
  return false;
};
/** A trusted click at the centre of the first element matching `selector` (scrolled into view). */
const click = async (selector) => {
  const at = await ev(`(() => { const e = document.querySelector(${JSON.stringify(selector)}); if (!e) return null; e.scrollIntoView({ block: 'center', behavior: 'instant' }); const r = e.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
  if (!at) throw new Error(`nothing to click at ${selector}`);
  for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: at.x, y: at.y, button: "left", clickCount: 1 });
  await sleep(300);
};
const key = async (k, code, keyCode, modifiers = 0) => {
  const text = k === "Enter" ? "\r" : k === " " ? " " : undefined;
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: k, code, windowsVirtualKeyCode: keyCode, modifiers, ...(text ? { text, unmodifiedText: text } : {}) });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: k, code, windowsVirtualKeyCode: keyCode, modifiers });
  await sleep(40);
};
const status = `document.querySelector('.station-header [role=status]')?.textContent ?? ''`;
const overflow = `document.documentElement.scrollWidth - document.documentElement.clientWidth`;
const open = async (path, width = 1440, height = 900) => {
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
  await send("Page.navigate", { url: BASE + path });
  await until(`!!document.querySelector('.station') && !/^(…|CONNECTING)/.test(${status})`, 30000);
  await sleep(800);
};
await send("Runtime.enable");
await send("Page.enable");
if (THEME !== "system")
  await send("Page.addScriptToEvaluateOnNewDocument", { source: `try { localStorage.setItem("khipu.theme", ${JSON.stringify(THEME)}); } catch {}` });
await send("Network.enable");
await send("Page.bringToFront");
const report = { base: BASE.replace(/\/\/[^/]*ts\.net/, "//[serve host]"), session: SESSION, package: PACKAGE ?? null, theme: THEME };

step("Live");
await open("/station");
report.live = await ev(`({ status: ${status}, lit: document.querySelector('.status-dot')?.className, provenance: document.querySelector('.provenance')?.textContent, ingress: document.querySelector('.workspace-context')?.textContent, overflow: ${overflow} })`);

step("a Live sound under Khipu's playback session");
report.liveSound = {};
if (await ev(`!!document.querySelector('.playback-gate button')`)) {
  await click(".playback-gate button");
  // Since U3 the session is the shell's playback pill, not a banner above the page.
  report.liveSound.sessionOpened = await until(`document.querySelector('.playback-pill .pill')?.dataset.enabled === 'true'`, 10000);
  const before = requests.length;
  await click(".panel.player button.play:not([disabled])");
  report.liveSound.played = await until(`(() => { const s = document.querySelector('.now-playing-row span')?.textContent ?? ''; return /^0:0[1-9]/.test(s); })()`, 20000);
  report.liveSound.audio = requests.slice(before).filter((r) => r.path.includes("/api/station/v1/audio/")).map((r) => ({ path: r.path.replace(/snd_[0-9a-f]+/, "snd_…"), status: r.status }));
  await click(".playback-pill .pill");
  await until(`!!document.querySelector('#playback-popover button')`, 5000);
  await click("#playback-popover button");
  report.liveSound.stoppedOnLock = await until(`!document.querySelector('.now-playing') && [...document.querySelectorAll('.panel.player button.play')].every((b) => b.disabled)`, 5000);
  report.liveSound.stationControl = await ev(`document.querySelector('.playback-gate button')?.textContent`);
}

step("a hidden page pauses Live");
{
  const hide = await send("Target.createTarget", { url: "about:blank" });
  await send("Target.activateTarget", { targetId: hide.result.targetId });
  await sleep(1500);
  const hiddenState = await ev(`document.visibilityState`);
  const from = Date.now();
  await sleep(8000);
  const whileHidden = requests.filter((r) => r.at > from && r.path.startsWith("/api/station/v1/")).length;
  await send("Target.activateTarget", { targetId: page.id });
  await send("Target.closeTarget", { targetId: hide.result.targetId });
  const back = Date.now();
  await sleep(6000);
  const afterReturn = requests.filter((r) => r.at > back && r.path.startsWith("/api/station/v1/")).length;
  const statusAt6s = await ev(status);
  await until(`/^CONNECTED|^LIVE/.test(${status})`, 60000);
  report.hidden = { hiddenState, requestsWhileHidden: whileHidden, requestsAfterReturn: afterReturn, statusAt6s, backAfterSeconds: Math.round((Date.now() - back) / 1000), statusAfterReturn: await ev(status) };
}

step(`Replay ${SESSION}`);
await open(`/station?mode=replay&session=${encodeURIComponent(SESSION)}`);
report.replay = await ev(`(() => { const r = document.querySelector('.transport input[type=range]'); return { status: ${status}, checked: document.querySelector('[role=radio][aria-checked=true]')?.textContent, scrub: r ? [r.min, r.max, r.value] : null, composition: !!document.querySelector('.composition'), quoted: document.querySelectorAll('q, blockquote, .quote').length, overflow: ${overflow} }; })()`);

step("the disclosure lease clears content while the page is hidden");
{
  const shared = `document.querySelectorAll('q, blockquote, .quote').length`;
  const before = await ev(shared);
  const hide = await send("Target.createTarget", { url: "about:blank" });
  await send("Target.activateTarget", { targetId: hide.result.targetId });
  await sleep(9000);
  const hiddenView = await ev(`({ quoted: ${shared}, empty: document.querySelector('.station .empty')?.textContent ?? null, status: ${status} })`);
  await send("Target.activateTarget", { targetId: page.id });
  await send("Target.closeTarget", { targetId: hide.result.targetId });
  await until(`${shared} > 0 || !!document.querySelector('.composition')`, 20000);
  await sleep(2000);
  report.lease = { quotedBefore: before, hidden: hiddenView, quotedAfterReturn: await ev(shared) };
}

if (PACKAGE) {
  step(`Packages ${PACKAGE}`);
  await open(`/station?mode=package&package=${encodeURIComponent(PACKAGE)}`);
  report.packages = await ev(`({ status: ${status}, picker: document.querySelector('select[aria-label=Package] option:checked')?.textContent, provenance: document.querySelector('.provenance')?.textContent.slice(0, 160), overflow: ${overflow} })`);
}

step("widths");
report.widths = {};
for (const [mode, path] of [["live", "/station"], ["replay", `/station?mode=replay&session=${encodeURIComponent(SESSION)}`], ...(PACKAGE ? [["package", `/station?mode=package&package=${encodeURIComponent(PACKAGE)}`]] : [])])
  for (const width of [1440, 390, 320]) {
    await open(path, width, width < 500 ? 844 : 900);
    report.widths[`${mode}@${width}`] = await ev(`({ overflow: ${overflow}, widest: Math.max(...[...document.querySelectorAll('.station *')].map((e) => e.getBoundingClientRect().right)) - innerWidth })`);
  }

step("keyboard");
await open(`/station?mode=replay&session=${encodeURIComponent(SESSION)}`);
await send("Emulation.setFocusEmulationEnabled", { enabled: true });
const stops = [];
// Khipu scrolls smoothly, so each focus is measured after its scroll has settled.
for (let i = 0; i < 160; i++) {
  await key("Tab", "Tab", 9);
  await sleep(400);
  const f = await ev(`(() => { const e = document.activeElement; if (!e || e === document.body) return null; const s = getComputedStyle(e); const r = e.getBoundingClientRect();
    return { where: e.closest('.station-header') ? 'header' : e.closest('.transport') ? 'transport' : e.closest('.panel') ? 'panel' : e.closest('.station') ? 'station' : 'shell',
      label: (e.getAttribute('aria-label') || e.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 40), ring: (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || s.boxShadow !== 'none', inView: r.bottom > 0 && r.top < innerHeight }; })()`);
  if (f) stops.push(f);
}
report.keyboard = {
  stops: stops.length,
  reached: [...new Set(stops.map((s) => s.where))],
  modes: stops.filter((s) => ["Live", "Replay", "Packages"].includes(s.label)).map((s) => s.label),
  noRing: stops.filter((s) => !s.ring).map((s) => `${s.where}:${s.label}`).slice(0, 10),
  notInView: stops.filter((s) => !s.inView).map((s) => `${s.where}:${s.label}`).slice(0, 10),
};

report.consoleErrors = errors;
report.apiErrors = requests.filter((r) => r.status >= 500).slice(0, 10);
writeFileSync(`${OUT}/report.json`, JSON.stringify(report, null, 2));
console.log(JSON.stringify(report, null, 2));
ws.close();
proc.kill();
process.exit(0);
