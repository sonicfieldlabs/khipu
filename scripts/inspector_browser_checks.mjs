// Checks for U6 (design plan of 29 September 2026): Monitor as open bands with a caution band,
// History and Workspaces with the inspector, lineage in a dialog, and a confirmed danger action.
// Headless Chrome over DevTools with a new profile. It starts nothing and changes nothing: it
// selects rows, opens and closes the inspector and dialogs, and cancels the one confirmation,
// with fetch wrapped to prove that no workspace request was sent.
//
// usage: node scripts/inspector_browser_checks.mjs [base]
import { baseOrExit } from "./khipu_base.mjs";
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";

const BASE = baseOrExit(process.argv[2]);
const port = 9383;
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const proc = spawn(
  chrome,
  [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${mkdtempSync("/tmp/khipu-inspector-chrome-")}`,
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
const open = async (path, ready, width = 1440, height = 900) => {
  await send("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile: width < 500,
  });
  await send("Page.navigate", { url: BASE + path });
  await until(ready, 30000);
  await sleep(1200);
};
const key = async (name) => {
  const codes = { Enter: [13, "\r"], Escape: [27, ""] };
  const [code, text] = codes[name];
  for (const type of ["keyDown", "keyUp"])
    await send("Input.dispatchKeyEvent", {
      type,
      key: name,
      code: name,
      windowsVirtualKeyCode: code,
      ...(type === "keyDown" && text ? { text } : {}),
    });
  await sleep(500);
};
const results = [];
const check = (name, pass, detail = "") => {
  results.push(pass);
  console.log(
    `${pass ? "ok  " : "FAIL"} ${name}${detail ? ` — ${detail}` : ""}`,
  );
};
const overflow = `document.documentElement.scrollWidth - document.documentElement.clientWidth`;
await send("Runtime.enable");

// 1. Monitor: open bands, the caution band, and a run opened from the keyboard.
await open("/monitor", `!!document.querySelector(".row-select")`);
const band = await ev(
  `(() => { const b = getComputedStyle(document.querySelector(".monitor-block")); return [b.borderLeftWidth, b.borderTopWidth, b.backgroundColor]; })()`,
);
check(
  "Monitor's sections are open bands",
  band[0] === "0px" && band[1] === "1px",
  JSON.stringify(band),
);
const partial = await ev(
  `(() => { const p = [...document.querySelectorAll('.monitoring-panel [role="status"]')].find((e) => e.textContent.startsWith("Partial Monitor")); return p ? p.className : "complete"; })()`,
);
check(
  "a partial Monitor is a caution band",
  partial === "caution-band" || partial === "complete",
  partial,
);
await ev(`document.querySelector(".row-select").focus()`);
await key("Enter");
check(
  "Enter on a run opens the inspector and moves focus to its title",
  (await ev(
    `!!document.querySelector("aside.inspector") && document.activeElement?.matches("aside.inspector h2")`,
  )) === true,
);
check(
  "the run's inspector lists its recorded stages",
  (await ev(
    `!!document.querySelector('aside.inspector [aria-label="Recorded stages"]')`,
  )) === true,
);
await key("Escape");
check(
  "Esc closes the inspector and gives focus back to the run",
  (await ev(
    `!document.querySelector("aside.inspector") && document.activeElement?.classList.contains("row-select")`,
  )) === true,
);

// 2. History → Executions: one index (K-12), the selection in the URL, lineage in a dialog.
await open(
  "/history",
  `!!document.querySelector(".execution-history .row-select")`,
);
check(
  "Executions has no duplicate Saved execution select",
  (await ev(
    `[...document.querySelectorAll(".execution-history label")].every((l) => !l.textContent.startsWith("Saved execution"))`,
  )) === true,
);
check(
  "nothing is selected until a row is chosen",
  (await ev(`!document.querySelector("aside.inspector")`)) === true,
);
await ev(`document.querySelector(".execution-history .row-select").click()`);
await until(`!!document.querySelector("aside.inspector")`);
check(
  "choosing an execution puts it in the URL and the inspector",
  (await ev(`location.search.startsWith("?execution=")`)) === true,
  await ev(`location.search`),
);
await until(
  `![...document.querySelectorAll("aside.inspector button")].find((b) => b.textContent.includes("Read the whole"))?.disabled`,
  20000,
);
await ev(
  `(() => { const b = [...document.querySelectorAll("aside.inspector button")].find((b) => b.textContent.includes("Read the whole")); b.focus(); b.click(); })()`,
);
await sleep(800);
check(
  "Read the whole execution opens a modal dialog",
  (await ev(
    `document.querySelector("dialog.detail-dialog")?.open === true && document.querySelector("dialog.detail-dialog").contains(document.activeElement)`,
  )) === true,
);
await key("Escape");
check(
  "Esc closes the dialog and gives focus back to its button",
  (await ev(
    `!document.querySelector("dialog.detail-dialog") && document.activeElement?.textContent.includes("Read the whole")`,
  )) === true,
);
await ev(
  `document.querySelector('aside.inspector [aria-label="Close the inspector"]').click()`,
);
await sleep(500);
check(
  "closing the inspector clears the selection from the URL",
  (await ev(`location.pathname + location.search`)) === "/history",
);

// 3. History → Records: the record's evidence in the inspector.
await open("/history?view=records", `!!document.querySelector(".row-select")`);
await ev(`document.querySelector(".row-select").click()`);
await until(
  `!!document.querySelector('aside.inspector [aria-label="Record evidence"]')`,
);
check(
  "a record opens in the inspector with its evidence",
  (await ev(
    `location.search.startsWith("?record=") && !!document.querySelector('aside.inspector [aria-label="Record evidence"]')`,
  )) === true,
);

// 4. Workspaces: a table, the manifest in the inspector, and a restart that asks first.
await open(
  "/workspaces",
  `!!document.querySelector(".workspace-table .row-select")`,
);
check(
  "Workspaces is a table",
  (await ev(`document.querySelectorAll(".workspace-table tbody tr").length`)) >
    0,
);
await ev(
  `[...document.querySelectorAll(".workspace-table .row-select")].find((b) => b.textContent.trim() === "Testing")?.click()`,
);
await sleep(500);
check(
  "the inspector holds the adoption receipt and the template binding",
  (await ev(
    `["Adoption receipt", "Template binding"].every((t) => [...document.querySelectorAll("aside.inspector h3")].some((h) => h.textContent === t))`,
  )) === true,
);
const restart = await ev(
  `!![...document.querySelectorAll(".page-head button.danger")].find((b) => b.textContent.includes("Restart"))`,
);
if (restart) {
  await ev(
    `(() => { window.__sent = []; const f = window.fetch; window.fetch = (...a) => { if (String(a[0]).includes("/api/owner/workspaces") && (a[1]?.method ?? "GET") !== "GET") window.__sent.push(String(a[0])); return f(...a); }; })()`,
  );
  await ev(
    `(() => { const b = [...document.querySelectorAll(".page-head button.danger")].find((b) => b.textContent.includes("Restart")); b.focus(); b.click(); })()`,
  );
  await until(`!!document.querySelector("dialog.confirm-dialog")`, 10000);
  check(
    "Restart Khipu asks first, with Cancel focused, and names what stops",
    (await ev(
      `document.activeElement?.textContent === "Cancel" && /active|No run is active/.test(document.querySelector("dialog.confirm-dialog").textContent)`,
    )) === true,
  );
  await ev(
    `[...document.querySelectorAll("dialog.confirm-dialog button")].find((b) => b.textContent === "Cancel").click()`,
  );
  await sleep(500);
  check(
    "Cancel closes it and sends nothing",
    (await ev(
      `!document.querySelector("dialog.confirm-dialog") && window.__sent.length === 0`,
    )) === true,
  );
} else
  console.log(
    "     (no supervised restart here; the confirmation was not reached)",
  );

// 5. At 1000 px the inspector is a modal sheet; at 390 px a bottom sheet of at most 80 %.
await open("/monitor", `!!document.querySelector(".row-select")`, 1000, 800);
await ev(`document.querySelector(".row-select").click()`);
await sleep(700);
check(
  "at 1000 px the inspector is a modal sheet from the right",
  (await ev(
    `(() => { const d = document.querySelector("dialog.inspector-sheet"); if (!d?.open) return false; const r = d.getBoundingClientRect(); return Math.abs(r.right - innerWidth) <= 1 && r.width <= 400; })()`,
  )) === true,
);
await key("Escape");
check(
  "Esc closes the sheet",
  (await ev(`!document.querySelector("dialog.inspector-sheet")`)) === true,
);
for (const path of ["/monitor", "/history", "/workspaces"]) {
  await open(path, `!!document.querySelector(".row-select")`, 390, 844);
  check(
    `no horizontal overflow on ${path} at 390 px`,
    (await ev(overflow)) === 0,
    String(await ev(overflow)),
  );
}
await ev(`document.querySelector(".row-select").click()`);
await sleep(700);
check(
  "at 390 px the inspector is a bottom sheet of at most 80 % height",
  (await ev(
    `(() => { const d = document.querySelector("dialog.inspector-sheet"); if (!d?.open) return false; const r = d.getBoundingClientRect(); return Math.abs(r.bottom - innerHeight) <= 1 && r.height <= innerHeight * 0.8 + 1; })()`,
  )) === true,
);

proc.kill();
const failed = results.filter((r) => !r).length;
console.log(`\n${results.length - failed} of ${results.length} checks passed`);
process.exit(failed ? 1 : 0);
