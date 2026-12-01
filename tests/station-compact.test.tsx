import React from "react";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { renderToString } from "react-dom/server";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import { ListeningLog } from "../web/src/station/panels/ListeningLog.tsx";
import { MemoryBrowser } from "../web/src/station/panels/MemoryBrowser.tsx";
import { MemoryMap } from "../web/src/station/panels/MemoryMap.tsx";
import { SignalsPanel } from "../web/src/station/panels/SignalsPanel.tsx";
import { SoundPlayer } from "../web/src/station/panels/SoundPlayer.tsx";
import { CompositionPanel } from "../web/src/station/replay/Composition.tsx";
import { reduceEvents } from "../web/src/station/store/reduce.ts";
import { logLines } from "../web/src/station/text/lines.ts";

Object.assign(globalThis, { React });

// The compact mode an embedding may ask for (the reader's reading room). Khipu's own
// Station page passes nothing, so the defaults must render exactly as before.
const timeline = validateTimeline(
  JSON.parse(
    readFileSync(
      "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
      "utf-8",
    ),
  ),
);
const state = reduceEvents(timeline.events);
const lines = logLines(state);
const sharing = { generated: true, inputs: true } as never;

const COMPACT_NAMES = {
  log: "Agent Listening",
  signals: "Signals",
  map: "Akousmata Map",
  player: "Agent Audio",
  browser: "Auditum Browser",
};

const panels = (compact?: boolean) => ({
  log: (
    <ListeningLog lines={lines} live={false} content={null} compact={compact} />
  ),
  signals: (
    <SignalsPanel
      state={state}
      muted={new Set()}
      onToggle={() => {}}
      compact={compact}
    />
  ),
  map: <MemoryMap state={state} modeLabel="Replay" compact={compact} />,
  player: (
    <SoundPlayer
      state={state}
      sharing={sharing}
      content={null}
      compact={compact}
    />
  ),
  browser: (
    <MemoryBrowser
      state={state}
      content={null}
      sharing={sharing}
      compact={compact}
    />
  ),
});

// React separates adjacent text nodes with empty comments; the assertions read the text.
const html = (node: React.ReactElement) =>
  renderToString(node).replaceAll("<!-- -->", "");

test("without compact, every panel keeps its Station name", () => {
  const plain = panels();
  const names = Object.fromEntries(
    Object.entries(plain).map(([key, node]) => [
      key,
      /<h2[^>]*>.*?<\/h2>/
        .exec(html(node))![0]
        .replace(/<[^>]+>/g, "")
        .replace(/^\d+\.\s*/, ""),
    ]),
  );
  assert.deepEqual(names, {
    log: "Agent listening",
    signals: "Signals",
    map: "Memory map",
    player: "Sound player",
    browser: "Listening memory browser",
  });
});

test("without compact, every panel renders as it did before the prop existed", () => {
  const plain = panels();
  const unset = panels(false);
  for (const key of Object.keys(plain) as (keyof typeof plain)[]) {
    assert.equal(html(plain[key]), html(unset[key]), key);
    assert.ok(!html(plain[key]).includes("data-density"), key);
  }
  assert.ok(html(plain.log).includes("Lines are the Station&#x27;s wording"));
  assert.ok(html(plain.signals).includes("Switches filter the log"));
  assert.ok(html(plain.player).includes("is a new subject"));
  assert.ok(html(plain.map).includes("Nodes: "));
  assert.ok(html(plain.map).includes(">Expand<"));
  assert.ok(html(plain.map).includes("<span>Replay</span>"));
});

test("compact drops the footnotes and keeps each panel's content", () => {
  const compact = panels(true);
  const plain = panels();
  for (const key of Object.keys(compact) as (keyof typeof compact)[]) {
    const out = html(compact[key]);
    assert.ok(out.includes('data-density="compact"'), key);
    // Each panel keeps a heading; in compact mode four take the reader's names (29 Sept, U7).
    const name = /<h2[^>]*>.*?<\/h2>/.exec(out)![0].replace(/<[^>]+>/g, "");
    assert.equal(name.replace(/^\d+\.\s*/, ""), COMPACT_NAMES[key], key);
    assert.ok(!out.includes('class="note"') || key === "browser", key);
  }
  const log = html(compact.log);
  assert.ok(!log.includes("Lines are the Station"));
  for (const line of lines.slice(-5))
    assert.ok(log.includes(`[${line.tag}]`), line.tag);
  assert.ok(!html(compact.signals).includes("Switches filter the log"));
  assert.ok(!html(compact.player).includes("is a new subject"));
});

test("compact gives the memory map a short count and labelled icon buttons", () => {
  const map = html(panels(true).map);
  assert.ok(/\d+ of \d+ nodes/.test(map));
  assert.ok(!map.includes("Nodes: "));
  assert.ok(map.includes('aria-label="Expand the Akousmata Map"'));
  assert.ok(map.includes("⤢") && !map.includes(">Expand<"));
  assert.ok(map.includes('role="img" aria-label="Replay"'));
  assert.ok(map.includes("▷") && !map.includes("●"));
  const live = html(<MemoryMap state={state} modeLabel="Live" compact />);
  assert.ok(live.includes("●") && live.includes('aria-label="Live"'));
});

test("the composition drawer starts open unless an embedding closes it", () => {
  assert.ok(
    /<details class="composition" open="">/.test(
      html(<CompositionPanel timeline={timeline} />),
    ),
  );
  const closed = html(<CompositionPanel timeline={timeline} open={false} />);
  assert.ok(closed.includes('<details class="composition">'));
  assert.ok(closed.includes("What this trace was made of"));
});
