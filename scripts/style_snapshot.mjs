// Computed-style snapshots of every view, to compare two builds (design plan U8: the cascade
// layers change which rule wins where two rules meet, so they are checked by what renders).
// Read-only: it loads each view in headless Chrome with a new profile and reads computed styles.
//
// usage: node scripts/style_snapshot.mjs <out.json> [base] [--theme light|dark] [--widths 1440,390]
//        node scripts/style_snapshot.mjs --diff <before.json> <after.json>
import { baseOrExit } from "./khipu_base.mjs";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { VIEWS, pressExpression } from "./ui_views.mjs";

const args = process.argv.slice(2);

if (args[0] === "--diff") {
  const [before, after] = [args[1], args[2]].map((f) => JSON.parse(readFileSync(f, "utf8")));
  let compared = 0;
  let changed = 0;
  const lines = [];
  for (const [page, data] of Object.entries(before.pages)) {
    const next = after.pages[page];
    if (!next) {
      lines.push(`${page}: missing after`);
      continue;
    }
    const at = new Map(next.elements.map(([path, style]) => [path, style]));
    for (const [path, style] of data.elements) {
      if (!at.has(path)) continue;
      compared++;
      const a = data.styles[style];
      const b = next.styles[at.get(path)];
      const props = before.properties.filter((_, i) => a[i] !== b[i]);
      if (props.length) {
        changed++;
        if (lines.length < 400)
          lines.push(`${page} ${path}\n    ${props.map((p) => `${p}: ${a[before.properties.indexOf(p)]} → ${b[before.properties.indexOf(p)]}`).join("\n    ")}`);
      }
    }
  }
  console.log(lines.join("\n"));
  console.log(`\n${compared} elements compared, ${changed} with a different computed style`);
  process.exit(changed ? 1 : 0);
}

const flag = (name, fallback) => {
  const at = args.indexOf(name);
  return at >= 0 ? args.splice(at, 2)[1] : fallback;
};
const THEME = flag("--theme", "light");
const WIDTHS = flag("--widths", "1440,390").split(",").map(Number);
const OUT = args[0];
const BASE = baseOrExit(args[1]);
const PROPERTIES = [
  "display", "position", "top", "right", "bottom", "left", "z-index", "float",
  "width", "height", "min-width", "max-width", "min-height", "max-height",
  "margin-top", "margin-right", "margin-bottom", "margin-left",
  "padding-top", "padding-right", "padding-bottom", "padding-left",
  "border-top-width", "border-right-width", "border-bottom-width", "border-left-width",
  "border-top-style", "border-left-style", "border-top-color", "border-left-color",
  "border-bottom-color", "border-top-left-radius",
  "color", "background-color", "background-image", "opacity", "visibility", "box-shadow",
  "outline-style", "outline-width", "outline-color",
  "font-family", "font-size", "font-weight", "line-height", "letter-spacing",
  "text-transform", "text-align", "text-decoration-line", "white-space", "overflow-wrap",
  "flex-direction", "flex-wrap", "justify-content", "align-items", "gap",
  "grid-template-columns", "overflow-x", "overflow-y", "fill", "stroke", "cursor",
];

const proc = spawn(
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ["--headless=new", "--remote-debugging-port=9384", `--user-data-dir=${mkdtempSync("/tmp/khipu-style-")}`, "--no-first-run", "--mute-audio", "--hide-scrollbars", "about:blank"],
  { stdio: "ignore" },
);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 60 && !targets; i++) {
  try {
    targets = await (await fetch("http://127.0.0.1:9384/json")).json();
  } catch {
    await sleep(300);
  }
}
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiters = new Map();
ws.addEventListener("message", (m) => {
  const d = JSON.parse(m.data);
  if (d.id && waiters.has(d.id)) {
    waiters.get(d.id)(d);
    waiters.delete(d.id);
  }
});
const send = (method, params = {}) =>
  new Promise((r) => {
    const n = ++id;
    waiters.set(n, r);
    ws.send(JSON.stringify({ id: n, method, params }));
  });
const ev = async (expression) =>
  (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;
await send("Runtime.enable");
await send("Page.enable");
if (THEME !== "system")
  await send("Page.addScriptToEvaluateOnNewDocument", { source: `try { localStorage.setItem("khipu.theme", ${JSON.stringify(THEME)}); } catch {}` });
// Motion is stilled, so a snapshot never catches an element mid-transition.
await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });

const READ = `(() => {
  const props = ${JSON.stringify(PROPERTIES)};
  const styles = [], index = new Map(), elements = [];
  const pathOf = (e) => { const parts = []; for (let n = e; n && n !== document.body; n = n.parentElement) { const i = n.parentElement ? [...n.parentElement.children].indexOf(n) : 0; parts.unshift(n.tagName.toLowerCase() + (n.id ? "#" + n.id : "") + ":" + i); } return parts.join(">"); };
  for (const e of document.body.querySelectorAll("*")) {
    const s = getComputedStyle(e);
    const values = props.map((p) => s.getPropertyValue(p));
    const key = values.join("\\u0001");
    if (!index.has(key)) { index.set(key, styles.length); styles.push(values); }
    elements.push([pathOf(e), index.get(key)]);
  }
  return { styles, elements };
})()`;

const pages = {};
for (const width of WIDTHS)
  for (const [name, path, action] of VIEWS) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: width < 500 ? 844 : 900, deviceScaleFactor: 1, mobile: width < 500 });
    await send("Page.navigate", { url: BASE + path });
    await sleep(8000);
    if (action?.press) {
      await ev(pressExpression(action.press));
      await sleep(1500);
    }
    pages[`${name}@${width}`] = await ev(READ);
    process.stderr.write(`${name}@${width}: ${pages[`${name}@${width}`]?.elements.length ?? 0} elements\n`);
  }
writeFileSync(OUT, JSON.stringify({ base: BASE, theme: THEME, properties: PROPERTIES, pages }));
proc.kill();
process.exit(0);
