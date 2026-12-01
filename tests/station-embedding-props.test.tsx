import React from "react";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { renderToString } from "react-dom/server";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import { ListeningLog } from "../web/src/station/panels/ListeningLog.tsx";
import { MemoryMap } from "../web/src/station/panels/MemoryMap.tsx";
import { SignalsPanel } from "../web/src/station/panels/SignalsPanel.tsx";
import { SoundPlayer } from "../web/src/station/panels/SoundPlayer.tsx";
import { CompositionPanel } from "../web/src/station/replay/Composition.tsx";
import { reduceEvents } from "../web/src/station/store/reduce.ts";
import { logLines } from "../web/src/station/text/lines.ts";

Object.assign(globalThis, { React });

// Opt-in props taken back from the reader's copy (ship E4). Without them, each panel renders as the
// Station page has it; the reader's replay hero passes them.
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
const html = (node: React.ReactElement) =>
  renderToString(node).replaceAll("<!-- -->", "");

test("lineAction renders an embedding's control on each line, and nothing by default", () => {
  const plain = html(
    <ListeningLog lines={lines} live={false} content={null} />,
  );
  assert.ok(!plain.includes("data-line-action"));
  const marked = html(
    <ListeningLog
      lines={lines}
      live={false}
      content={null}
      lineAction={() => <i data-line-action="" />}
    />,
  );
  assert.equal(marked.split("data-line-action").length - 1, lines.length);
});

test("heard lists kept input excerpts beside the generated sounds; the default lists outputs only", () => {
  const output = [...state.sounds.values()].find((s) => s.role === "output")!;
  const record = [...state.records.values()][0];
  const withInput = {
    ...state,
    sounds: new Map([
      ...state.sounds,
      [
        "input_fixture",
        {
          ...output,
          alias: "input_fixture",
          role: "input" as const,
          records: [record.id],
        },
      ],
    ]),
  };
  const plain = html(
    <SoundPlayer state={withInput} sharing={sharing} content={null} />,
  );
  assert.ok(plain.includes("Sounds the stack generated"));
  assert.ok(plain.includes("Generated sound #1"));
  assert.ok(!plain.includes("Input of memory") && !plain.includes("data-role"));
  const heard = html(
    <SoundPlayer state={withInput} sharing={sharing} content={null} heard />,
  );
  assert.ok(
    heard.includes("What the listeners heard, and what the stack made"),
  );
  assert.ok(heard.includes(`Input of memory #${record.ordinal}`));
  assert.ok(
    heard.includes('data-role="input"') && heard.includes('data-role="output"'),
  );
  assert.ok(heard.includes("Generated sound #1"));
});

test("the composition drawer keeps its title unless an embedding names it", () => {
  assert.ok(
    html(<CompositionPanel timeline={timeline} />).includes(
      "<summary>What this trace was made of</summary>",
    ),
  );
  assert.ok(
    html(
      <CompositionPanel
        timeline={timeline}
        summary="Composition and event counts"
      />,
    ).includes("<summary>Composition and event counts</summary>"),
  );
});

test("compact Signals keeps the source controls only; the default keeps Now listening", () => {
  const props = { state, muted: new Set<string>(), onToggle: () => {} };
  assert.ok(html(<SignalsPanel {...props} />).includes("Now listening"));
  assert.ok(
    !html(<SignalsPanel {...props} compact />).includes("Now listening"),
  );
});

test("memory map nodes are named images", () => {
  const map = html(<MemoryMap state={state} modeLabel="Replay" />);
  const nodes = map.match(/<[a-z]+ class="node [^>]*>/g) ?? [];
  assert.ok(nodes.length > 0);
  for (const node of nodes)
    assert.ok(/role="img" aria-label="/.test(node), node);
});
