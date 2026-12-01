// Checks for a circuit in Khipu's own pages (N6), in headless Chrome over DevTools with a new
// profile. Without --run it starts nothing: it opens /stack/routing, loads a circuit score into
// the Circuit group through its file input (which sets the draft run in this browser only),
// reads what the circuit will do there and in /stack/loop. With --run it then presses the run
// bar's Run, which starts the circuit in the active workspace on its real owners, follows it to
// its end, and reads it back in History, the Station's timeline and the Observatory.
//
// usage: node scripts/circuit_browser_checks.mjs [base] --score <LISTENING.md> [--run]
//        node scripts/circuit_browser_checks.mjs [base] --read <run id>
//          [--seconds 1800]
import { baseOrExit } from "./khipu_base.mjs";
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { resolve } from "node:path";

const args = process.argv.slice(2);
const flag = (name, fallback) => {
  const at = args.indexOf(name);
  return at >= 0 ? args.splice(at, 2)[1] : fallback;
};
const SCORE = flag("--score", "");
const SECONDS = Number(flag("--seconds", "1800"));
const RUN = args.includes("--run");
// --read <run id>: only the read-back of a circuit that already ran (History, Station, Observatory).
const READ = flag("--read", "");
const BASE = baseOrExit(args.find((a) => !a.startsWith("--")));
if (!SCORE && !READ) {
  console.error("--score <LISTENING.md> is required");
  process.exit(2);
}
const port = 9383;
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const proc = spawn(
  chrome,
  [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${mkdtempSync("/tmp/khipu-circuit-chrome-")}`,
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
await new Promise((r, reject) => {
  ws.addEventListener("open", r);
  setTimeout(
    () => reject(new Error("the headless browser's page did not open")),
    30000,
  );
});
let id = 0;
const waiters = new Map();
const failures = [];
ws.addEventListener("message", (m) => {
  const d = JSON.parse(m.data);
  if (d.id && waiters.has(d.id)) {
    waiters.get(d.id)(d);
    waiters.delete(d.id);
  }
  if (d.method === "Runtime.exceptionThrown")
    failures.push(
      (
        d.params.exceptionDetails.exception?.description ??
        d.params.exceptionDetails.text
      ).slice(0, 200),
    );
});
const send = (method, params = {}, ms = 60000) =>
  new Promise((r, reject) => {
    const n = ++id;
    waiters.set(n, r);
    ws.send(JSON.stringify({ id: n, method, params }));
    // A browser that stops answering ends the check with a reason, never a silent hang.
    setTimeout(() => {
      if (waiters.has(n)) {
        waiters.delete(n);
        reject(
          new Error(`${method}: no answer from the browser in ${ms / 1000} s`),
        );
      }
    }, ms);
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
  await until(`!!document.querySelector(".run-bar, main")`, 30000);
  await sleep(2500);
};
const results = [];
const check = (name, pass, detail = "") => {
  results.push(pass);
  console.log(
    `${pass ? "ok  " : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`,
  );
};
await send("Runtime.enable");
await send("DOM.enable");

if (!READ) {
  // 1. Routing's Circuit group lists the stations with their terms, capture and held windows.
  await open("/stack/routing");
  check(
    "Routing has a Circuit group",
    await until(`!!document.querySelector(".circuit-group")`, 20000),
  );
  await until(
    `document.querySelectorAll(".circuit-stations tbody tr").length > 0`,
    20000,
  );
  const rows = await ev(
    `[...document.querySelectorAll(".circuit-stations tbody tr")].map((r) => r.innerText.replace(/\\s+/g, " ").trim())`,
  );
  check(
    "the station table lists the stations with tier, capture and window",
    rows?.length > 0 &&
      rows.some((r) => /R1 · admitted/i.test(r) && /held up to/i.test(r)),
    `${rows?.length} rows; first: ${JSON.stringify(rows?.[0])}`,
  );

  // 2. A circuit score loaded through the group's file input sets the source, router and circuit.
  const doc = await send("DOM.getDocument", { depth: -1 });
  const input = await send("DOM.querySelector", {
    nodeId: doc.result.root.nodeId,
    selector: ".circuit-group input[type=file]",
  });
  await send("DOM.setFileInputFiles", {
    nodeId: input.result.nodeId,
    files: [resolve(SCORE)],
  });
  const loaded = await until(
    `[...document.querySelectorAll(".circuit-group [role=status]")].some((p) => p.textContent.startsWith("Loaded"))`,
    20000,
  );
  check(
    "a circuit score loads in the page and starts nothing",
    loaded,
    await ev(
      `[...document.querySelectorAll(".circuit-group [role=status], .circuit-group [role=alert]")].map((p) => p.textContent).join(" | ")`,
    ),
  );
  const chosen = await ev(
    `[...document.querySelectorAll(".circuit-stations input[type=checkbox]")].filter((c) => c.checked).length`,
  );
  check("the score's stations are chosen", chosen > 0, `${chosen} chosen`);
  await until(
    `["ready", "limited", "refused"].includes(document.querySelector(".circuit-group .circuit-readiness")?.dataset.status)`,
    20000,
  );
  const readiness = await ev(
    `(() => { const r = document.querySelector(".circuit-group .circuit-readiness"); return { status: r?.dataset.status, text: r?.innerText.replace(/\\s+/g, " ").trim() }; })()`,
  );
  check(
    "the group says what the circuit will do",
    ["ready", "limited"].includes(readiness?.status),
    JSON.stringify(readiness),
  );

  // 3. Loop shows the circuit its runs carry (the draft lives in this page, so it is read in place).
  await ev(
    `(() => { history.pushState(null, "", "/stack/loop"); dispatchEvent(new PopStateEvent("popstate")); })()`,
  );
  // The loop's material defaults to the current chain; a circuit is carried by Quick Setup's run.
  await ev(
    `(() => { const s = [...document.querySelectorAll("label")].find((l) => l.textContent.trim().startsWith("Loop material"))?.querySelector("select"); if (!s) return false; s.value = "current_preset"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`,
  );
  await until(
    `["ready", "limited", "refused"].includes(document.querySelector(".loop-circuit .circuit-readiness")?.dataset.status)`,
    15000,
  );
  const loop = await ev(
    `document.querySelector(".loop-circuit .circuit-readiness")?.dataset.status`,
  );
  check(
    "Loop shows the circuit its runs carry",
    ["ready", "limited", "refused"].includes(loop),
    loop,
  );
}

// 4. With --run: the run bar starts the circuit, and Khipu's pages read it back.
if (RUN || READ) {
  // Station sharing's projector reads the owners every few seconds; on 13 November 2026 a circuit
  // run beside it failed its owner identity checks. Sharing is off while the circuit runs and on
  // again for the read-back, as an operator switches it in Settings.
  const sharing = (enabled) =>
    ev(
      `fetch("/runtime.json").then((r) => r.json()).then(async (rt) => { const h = { "content-type": "application/json", "X-Khipu-Workspace": rt.workspace.id, "X-Khipu-Generation": rt.workspace.generation }; const s = await (await fetch("/api/owner/station/settings")).json(); if (s.enabled === ${enabled}) return s.enabled; const r = await fetch("/api/owner/station/settings", { method: "PUT", headers: h, body: JSON.stringify({ changes: { enabled: ${enabled} }, expected_revision: s.revision }) }); return (await r.json()).enabled; })`,
    );
  // A read-back alone starts on about:blank; the owner's fetches need one of Khipu's pages.
  if (READ) await open("/settings");
  const wasSharing = await ev(
    `fetch("/api/owner/station/settings").then((r) => r.json()).then((v) => v.enabled)`,
  );
  if (wasSharing && RUN)
    check(
      "Station sharing is off while the circuit runs",
      (await sharing(false)) === false,
    );
  let run = READ;
  if (RUN) {
    // After a restart transport is stopped; the run bar's Resume opens it, as an operator would.
    const admission = await ev(
      `fetch("/api/owner/transport/state").then((r) => r.json()).then((v) => v.admission)`,
    );
    if (admission !== "running") {
      await ev(
        `[...document.querySelectorAll(".run-bar button")].find((b) => b.textContent.trim() === "Resume")?.click()`,
      );
      await until(
        `fetch("/api/owner/transport/state").then((r) => r.json()).then((v) => v.admission === "running")`,
        20000,
      );
    }
    await ev(
      `(() => { history.pushState(null, "", "/stack/quick-setup"); dispatchEvent(new PopStateEvent("popstate")); })()`,
    );
    await until(
      `!!document.querySelector(".control-run-button") && !document.querySelector(".control-run-button").disabled`,
      30000,
    );
    await ev(
      `(() => { window.__runs = []; const f = window.fetch; window.fetch = async (...a) => { const r = await f(...a); if (String(a[0]).endsWith("/api/owner/control/run") && r.ok) r.clone().json().then((v) => window.__runs.push(v.id)); return r; }; })()`,
    );
    await ev(`document.querySelector(".control-run-button").click()`);
    const started = await until(`window.__runs.length > 0`, 60000);
    run = await ev(`window.__runs[0]`);
    check("Run in the bar starts the circuit", started, run);
    let state;
    for (let t = 0; t < SECONDS; t += 5) {
      state = await ev(
        `fetch("/api/owner/control/runs/${run}").then((r) => r.json()).then((v) => ({ status: v.status, stage: v.stage, chain: v.results?.reasoning_chain?.id ?? null, error: v.error ?? null }))`,
      );
      if (!["running", "queued", "stopping"].includes(state?.status)) break;
      await sleep(5000);
    }
    check(
      "the circuit runs to its end",
      state?.status === "complete",
      JSON.stringify(state),
    );
  }
  check(
    "Station sharing is on for the read-back",
    (await sharing(true)) === true,
  );
  await sleep(4000);
  // History's inspector names the run; "Read the whole execution" opens its reader, whose
  // attention path carries the circuit's path.
  await open(`/history?execution=run:${run}`);
  const reader = await ev(
    `(() => { const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "Read the whole execution"); b?.click(); return !!b; })()`,
  );
  check("History's inspector opens the whole execution", reader);
  const followed = await until(
    `document.querySelectorAll(".circuit-path .circuit-moves tbody tr").length > 0`,
    30000,
  );
  const moves = await ev(
    `[...document.querySelectorAll(".circuit-path .circuit-moves tbody tr")].map((r) => [...r.cells].slice(1, 7).map((c) => c.innerText.split("\\n")[0]).join(" | "))`,
  );
  check(
    "History shows each move's layer, ear, confidence and decider",
    followed,
    `${moves?.length} moves; ${JSON.stringify(moves?.slice(0, 3))}`,
  );
  const memory = await until(
    `/Run memory in Akousmata/.test(document.querySelector(".circuit-path")?.innerText ?? "")`,
    20000,
  );
  const link = await ev(
    `document.querySelector(".circuit-memory a")?.href ?? null`,
  );
  check(
    "History reads the run memory, with a link to Akousmata's Runs",
    memory,
    link ?? "no link (not loopback)",
  );
  const kinds = await ev(
    `fetch("/api/station/v1/sessions/run/${run}/timeline").then((r) => r.json()).then((v) => [...new Set(v.events.map((e) => e.kind))].filter((k) => /circuit|cooled|released/.test(k)))`,
  );
  check(
    "the Station timeline carries the circuit's moves",
    Array.isArray(kinds) && kinds.includes("listening.circuit_move"),
    JSON.stringify(kinds),
  );
  await open("/station?mode=replay");
  const marks = await ev(
    `fetch("/api/owner/observatory").then((r) => r.ok ? r.json() : null).then((v) => v ? v.nodes.filter((n) => n.circuit_station || n.circuit_move).length : null)`,
  );
  check(
    "the Observatory marks the circuit's stations and moves",
    typeof marks === "number" && marks > 0,
    `${marks} marks`,
  );
  if (link) {
    // The navigator opens on that run (Akousmata's `/?tab=runs&run=<session>`).
    await send("Page.navigate", { url: link });
    const shown = await until(
      `!document.getElementById("tab-runs")?.hidden && document.getElementById("runs-select")?.value === new URLSearchParams(location.search).get("run")`,
      20000,
    );
    check("the link opens Akousmata's Runs on this run", shown, link);
  }
}

check("no page exception", failures.length === 0, failures.join(" | "));
proc.kill();
const failed = results.filter((r) => !r).length;
console.log(`\n${results.length - failed} of ${results.length} checks passed`);
process.exit(failed ? 1 : 0);
