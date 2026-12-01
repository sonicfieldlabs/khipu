// Checks for Stack's section views and the run bar (DESIGN.md §6–7, design plan U5), in headless
// Chrome over DevTools with a new profile. Without --run it starts nothing: it navigates, types
// into one draft field and opens disclosures. With --run it also presses the run bar's Run on the
// default Quick Setup, which runs one listening in the active workspace, and waits for it, then
// stops a second with Stop all and resumes. With --programs it runs a one-step Chain to its end,
// and stops a Loop and a one-loop Swarm with Stop all. Both flags run work in the active workspace.
//
// --swarm runs the Swarm part alone.
//
// usage: node scripts/stack_browser_checks.mjs [base] [--run] [--programs | --swarm]
import { baseOrExit } from "./khipu_base.mjs";
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";

const args = process.argv.slice(2);
const RUN = args.includes("--run");
const PROGRAMS = args.includes("--programs");
const SWARM = PROGRAMS || args.includes("--swarm");
const BASE = baseOrExit(args.find((a) => !a.startsWith("--")));
const port = 9381;
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const proc = spawn(
  chrome,
  [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${mkdtempSync("/tmp/khipu-stack-chrome-")}`,
    "--no-first-run",
    "--mute-audio",
    "about:blank",
  ],
  { stdio: "ignore" },
);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 60 && !targets; i++) {
  try {
    targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
  } catch {
    await sleep(300);
  }
}
const ws = new WebSocket(
  targets.find((t) => t.type === "page").webSocketDebuggerUrl,
);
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
  (
    await send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    })
  ).result?.result?.value;
const until = async (expression, ms = 20000) => {
  for (let t = 0; t < ms; t += 250) {
    if (await ev(expression)) return true;
    await sleep(250);
  }
  return false;
};
const open = async (path, width = 1440, height = 900) => {
  await send("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile: width < 500,
  });
  await send("Page.navigate", { url: BASE + path });
  await until(`!!document.querySelector(".run-bar")`, 30000);
  await sleep(2500);
};
const click = (selector) =>
  ev(
    `(() => { const e = document.querySelector(${JSON.stringify(selector)}); if (!e) return false; e.click(); return true; })()`,
  );
const visible = `[...document.querySelectorAll(".control-sections > section, .control-sections > .dashboard-section, section.dashboard-section, section.control-run")].filter((s) => !s.hidden && s.offsetParent !== null).map((s) => s.id)`;
const results = [];
const check = (name, pass, detail = "") => {
  results.push(pass);
  console.log(
    `${pass ? "ok  " : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`,
  );
};
await send("Runtime.enable");

// 1. A section path shows that section alone, and the rail marks it.
await open("/stack/memory");
let shown = await ev(visible);
check(
  "/stack/memory shows Memory alone",
  shown.length === 1 && shown[0] === "memory",
  JSON.stringify(shown),
);
check(
  "the rail marks Memory",
  (await ev(
    `[...document.querySelectorAll(".shell > .rail a[aria-current]")].map((a) => a.textContent.trim()).join()`,
  )) === "Memory",
);
const height = await ev("document.documentElement.scrollHeight");
check("the page is one section long", height < 12000, `${height} px`);

// 2. The run bar is at the bottom of the view, and Snapshots and Agenda open above it.
check(
  "the run bar sits at the bottom of the window",
  (await ev(
    `Math.abs(document.querySelector(".run-bar").getBoundingClientRect().bottom - innerHeight) <= 1`,
  )) === true,
);
await click(".run-bar-more > summary");
await sleep(300);
check(
  "Snapshots and agenda open within the window",
  (await ev(
    `(() => { const r = document.querySelector(".run-bar-more > .transport-configurations").getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight && r.width > 0; })()`,
  )) === true,
);

// 3. An old anchor, loaded directly or clicked, opens the section's own path.
await open("/stack#reasoning");
check(
  "/stack#reasoning becomes /stack/reasoning",
  (await ev("location.pathname + location.hash")) === "/stack/reasoning" &&
    (await ev(visible)).join() === "reasoning",
);
await open("/stack/listening");
await ev(
  `[...document.querySelectorAll('a[href="#signals"]')].find((a) => a.offsetParent)?.click()`,
);
await sleep(600);
check(
  "Listening's in-page #signals link opens /stack/signals",
  (await ev("location.pathname")) === "/stack/signals" &&
    (await ev(visible)).join() === "signals",
);

// 4. A hidden section keeps its state: a typed draft survives a visit to another section.
await open("/stack/quick-setup");
await ev(
  `(() => { const input = document.querySelector('input[placeholder="Name this configuration"]'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set; set.call(input, "U5 kept draft"); input.dispatchEvent(new Event("input", { bubbles: true })); })()`,
);
await ev(
  `[...document.querySelectorAll(".shell > .rail a")].find((a) => a.textContent.trim() === "Memory").click()`,
);
await sleep(600);
check(
  "the rail opens Memory without a reload",
  (await ev(`location.pathname`)) === "/stack/memory" &&
    (await ev(`performance.getEntriesByType("navigation").length`)) === 1,
);
await ev(
  `[...document.querySelectorAll(".shell > .rail a")].find((a) => a.textContent.trim() === "Quick Setup").click()`,
);
await sleep(600);
check(
  "the draft is still there on returning",
  (await ev(
    `document.querySelector('input[placeholder="Name this configuration"]').value`,
  )) === "U5 kept draft",
);

// 5. Swarm from the rail opens Quick Setup with Swarm chosen.
await open("/stack/quick-setup?target=swarm");
check(
  "?target=swarm chooses Swarm in the run bar",
  (await ev(
    `document.querySelector('.run-target [aria-checked="true"]')?.textContent.trim()`,
  )) === "Swarm",
);

// 5b. An empty Chain or Swarm is not offered: Run is disabled, and the bar says what to add.
const reason = `document.querySelector(".run-bar .transport-actions")?.innerText.split("\\n").find((l) => l.startsWith("Add ")) ?? ""`;
const bar = (label) =>
  `[...document.querySelectorAll(".run-bar button")].find((b) => b.textContent.trim() === ${JSON.stringify(label)})`;
await ev(`${bar("Chain")}.click()`);
await sleep(500);
check(
  "an empty Chain disables Run and names the step",
  (await ev(`document.querySelector(".control-run-button").disabled`)) ===
    true &&
    (await ev(reason)) === "Add a step with Send to chain in Quick Setup",
  await ev(reason),
);
await ev(`${bar("Swarm")}.click()`);
await sleep(500);
check(
  "an empty Swarm disables Run and names the step",
  (await ev(`document.querySelector(".control-run-button").disabled`)) ===
    true && (await ev(reason)) === "Add at least one loop in Signals → Swarm",
  await ev(reason),
);

// 6. Station sharing is in Settings, not in Stack.
await open("/stack/signals");
check(
  "Stack has no Station section",
  (await ev(`!document.getElementById("station")`)) === true,
);
await send("Page.navigate", { url: BASE + "/settings" });
await until(`!!document.getElementById("station-title")`, 15000);
check(
  "Settings has Station sharing",
  (await ev(`document.getElementById("station-title")?.textContent`)) ===
    "Station sharing",
);

// 7. At 390 px the bar stays at the bottom and nothing overflows.
await open("/stack/generation", 390, 844);
check(
  "no horizontal overflow at 390 px",
  (await ev(
    `document.documentElement.scrollWidth - document.documentElement.clientWidth`,
  )) === 0,
);
check(
  "the run bar sits at the bottom at 390 px",
  (await ev(
    `Math.abs(document.querySelector(".run-bar").getBoundingClientRect().bottom - innerHeight) <= 1`,
  )) === true,
);

// 8. With --run: the bar's Run starts the default Quick Setup, and the run completes; a second run
// is stopped with Stop all, and Resume opens transport again. Both are runs in the active workspace.
if (RUN) {
  const startRun = async () => {
    await open("/stack/quick-setup");
    await until(
      `!document.querySelector(".control-run-button").disabled`,
      30000,
    );
    await ev(
      `(() => { window.__runs = []; const f = window.fetch; window.fetch = async (...a) => { const r = await f(...a); if (String(a[0]).endsWith("/api/owner/control/run") && r.ok) r.clone().json().then((v) => window.__runs.push(v.id)); return r; }; })()`,
    );
    await click(".control-run-button");
    await until(`window.__runs.length > 0`, 60000);
    return ev(`window.__runs[0]`);
  };
  const status = (id) =>
    ev(
      `fetch("/api/owner/control/runs/${id}").then((r) => r.ok ? r.json() : { status: "http " + r.status }).then((v) => ({ status: v.status, stage: v.stage, record: v.results?.record_id ?? null }))`,
    );
  const settle = async (id, seconds) => {
    let last;
    for (let t = 0; t < seconds; t++) {
      last = await status(id);
      if (!["running", "queued", "stopping"].includes(last?.status))
        return last;
      await sleep(1000);
    }
    return last;
  };
  const first = await startRun();
  const done = await settle(first, 600);
  check(
    "Run in the bar starts a run that completes",
    done?.status === "complete",
    `${first} ${JSON.stringify(done)}`,
  );

  const second = await startRun();
  await until(
    `fetch("/api/owner/transport/state").then((r) => r.json()).then((v) => v.active > 0)`,
    30000,
  );
  await ev(
    `[...document.querySelectorAll(".run-bar button")].find((b) => b.textContent.trim() === "Stop all").click()`,
  );
  const stopped = await settle(second, 180);
  check(
    "Stop all in the bar stops a running run",
    stopped?.status === "stopped",
    `${second} ${JSON.stringify(stopped)}`,
  );
  await until(
    `![...document.querySelectorAll(".run-bar button")].find((b) => b.textContent.trim() === "Resume").disabled`,
    10000,
  );
  await ev(
    `[...document.querySelectorAll(".run-bar button")].find((b) => b.textContent.trim() === "Resume").click()`,
  );
  await sleep(1500);
  const admission = await ev(
    `fetch("/api/owner/transport/state").then((r) => r.json()).then((v) => v.admission)`,
  );
  check(
    "Resume in the bar opens transport again",
    admission === "running",
    admission,
  );
}

// 9. With --programs: Chain, Loop and Swarm from the bar (--swarm: Swarm alone).
if (SWARM) {
  const record = `(() => { window.__programs = []; const f = window.fetch; window.fetch = async (...a) => { const r = await f(...a); const u = String(a[0]); if (r.ok && (u.endsWith("/api/owner/programs/start") || u.endsWith("/api/owner/programs/swarm"))) r.clone().json().then((v) => window.__programs.push(...(v.agents ?? [v]).map((p) => p.id))); return r; }; })()`;
  const program = (id) =>
    ev(
      `fetch("/api/owner/programs/${id}").then((r) => r.ok ? r.json() : { status: "http " + r.status }).then((v) => ({ status: v.status, reason: v.stopping_reason ?? null, runs: (v.runs ?? v.run_ids ?? []).length }))`,
    );
  const settle = async (id, seconds) => {
    let last;
    for (let t = 0; t < seconds; t++) {
      last = await program(id);
      if (
        !["running", "queued", "stopping", "provisional_admission"].includes(
          last?.status,
        )
      )
        return last;
      await sleep(1000);
    }
    return last;
  };
  const railTo = async (label) => {
    await ev(
      `[...document.querySelectorAll(".shell > .rail a")].find((a) => a.textContent.trim() === ${JSON.stringify(label)}).click()`,
    );
    await sleep(800);
  };
  const press = async () => {
    await until(
      `!document.querySelector(".control-run-button").disabled`,
      30000,
    );
    await click(".control-run-button");
    return until(`window.__programs.length > 0`, 60000);
  };
  const stopAll = async (ids) => {
    await until(
      `fetch("/api/owner/transport/state").then((r) => r.json()).then((v) => v.active > 0)`,
      60000,
    );
    await ev(`${bar("Stop all")}.click()`);
    const out = [];
    for (const id of ids) out.push(await settle(id, 240));
    await until(`!${bar("Resume")}.disabled`, 10000);
    await ev(`${bar("Resume")}.click()`);
    await sleep(1500);
    return out;
  };

  // A one-step Chain: Send to chain in Quick Setup, then Chain in the bar, then Run.
  if (PROGRAMS) {
    await open("/stack/quick-setup");
    await ev(record);
    await until(
      `![...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Send to chain").disabled`,
      30000,
    );
    await ev(
      `[...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Send to chain").click()`,
    );
    await sleep(500);
    await ev(`${bar("Chain")}.click()`);
    await press();
    const chainId = await ev(`window.__programs[0]`);
    const chain = await settle(chainId, 900);
    check(
      "Run in the bar runs a one-step Chain to its end",
      chain?.status === "complete",
      `${chainId} ${JSON.stringify(chain)}`,
    );

    // A Loop of the current Quick Setup, stopped with Stop all.
    await open("/stack/loop");
    await ev(record);
    await ev(`${bar("Loop")}.click()`);
    await press();
    const loopId = await ev(`window.__programs[0]`);
    const [loop] = await stopAll([loopId]);
    check(
      "Stop all in the bar stops a Loop",
      loop?.status === "stopped",
      `${loopId} ${JSON.stringify(loop)}`,
    );
  }

  // A one-loop Swarm: Signals → Swarm → Add Quick Setup loop, then Run, then Stop all.
  await open("/stack/quick-setup?target=swarm");
  await ev(record);
  await railTo("Signals");
  const addLoop = `[...document.querySelectorAll(".swarm-setup button")].find((b) => b.textContent.trim() === "Add Quick Setup loop")`;
  await until(`!!${addLoop} && !${addLoop}.disabled`, 30000);
  await ev(`${addLoop}.click()`);
  await sleep(500);
  const started = await press();
  const agents = await ev(`window.__programs`);
  if (!started)
    console.log(
      `     the bar reads: ${JSON.stringify(await ev(`document.querySelector(".run-bar").innerText`))}`,
    );
  const swarm = await stopAll(agents);
  check(
    "Stop all in the bar stops a one-loop Swarm",
    agents.length === 1 && swarm.every((p) => p?.status === "stopped"),
    `${agents.join()} ${JSON.stringify(swarm)}`,
  );
  const admission = await ev(
    `fetch("/api/owner/transport/state").then((r) => r.json()).then((v) => v.admission)`,
  );
  check(
    "transport is running again at the end",
    admission === "running",
    admission,
  );
}

proc.kill();
const failed = results.filter((r) => !r).length;
console.log(`\n${results.length - failed} of ${results.length} checks passed`);
process.exit(failed ? 1 : 0);
