// Every view the browser checks visit (ui_browser_checks.mjs, media_browser_checks.mjs,
// style_snapshot.mjs): [name, path, action]; an action is {press: button text}.
// Stack's sections are views at /stack/<slug> since U5; Khipu opens at Now; agents, the relay and
// Station sharing are on Connections.
const stack = [
  "quick-setup", "models", "discovery", "chain", "loop", "modulation",
  "signals", "inscriptions", "listening", "listening-md", "acoustics", "memory", "routing",
  "reasoning", "generation",
];
const evalViews = [
  "overview", "exercises", "runs", "datasets", "studies",
  "review", "compare", "activity", "data", "manage",
];
export const lenses = ["Whole field", "Signals & listening", "Memory", "Attention", "Sound", "Evidence"];
export const VIEWS = [
  ["now", "/"],
  ["sessions", "/sessions"],
  ["sessions-words", "/sessions", { press: "In words" }],
  ["line", "/line"],
  ["connections", "/connections"],
  ["sources-pools", "/stack/signals", { press: "Pools" }],
  ["sources-inputs", "/stack/signals", { press: "Inputs" }],
  ["stack", "/stack"],
  ...stack.filter((slug) => slug !== "quick-setup").map((slug) => [`stack-${slug}`, `/stack/${slug}`]),
  ["monitor", "/monitor"],
  ["station-live", "/station?mode=live"],
  ["station-replay", "/station?mode=replay"],
  ["station-packages", "/station?mode=package"],
  ...evalViews.map((v) => [`eval-${v}`, `/eval?view=${v}`]),
  ["history-executions", "/history?view=executions"],
  ["history-records", "/history?view=records"],
  ["history-inscriptions", "/history?view=inscriptions"],
  ["history-snapshots", "/history?view=snapshots"],
  ...lenses.map((l, i) => [`observatory-${i}`, "/observatory", { press: l }]),
  ["remote-now", "/remote#now"],
  ["remote-send", "/remote#send"],
  ["remote-line", "/remote#line"],
  ["remote-session", "/remote#session"],
  ["remote-runs", "/remote#runs"],
  ["workspaces", "/workspaces"],
  ["settings", "/settings"],
  ["not-found", "/no-such-page"],
];
/** A view's action: press the button whose first text is the label (the lens buttons). */
export const pressExpression = (label) =>
  `(() => { const b = [...document.querySelectorAll("button")].find((x) => x.firstChild?.textContent?.trim() === ${JSON.stringify(label)} || x.textContent.trim() === ${JSON.stringify(label)}); if (!b) return false; b.click(); return true; })()`;
export const only = (views, filter) =>
  views.filter(([name]) => !filter || filter.split(",").some((o) => name.startsWith(o)));
