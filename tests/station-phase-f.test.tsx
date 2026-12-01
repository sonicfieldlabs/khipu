import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "node:fs";
import {
  validateHello,
  validateFeed,
  loadHello,
} from "../web/src/station/sources/khipu.ts";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import {
  audioAllowed,
  retentionLabel,
} from "../web/src/station/audio/policy.ts";
import { validatePeaks } from "../web/src/station/audio/playback.ts";
import { Waveform } from "../web/src/station/audio/Waveform.tsx";
Object.assign(globalThis, { React });
const hello = {
  contract: "telar/station-hello/v1",
  server_time: "2026-09-24T00:00:00Z",
  epoch: "e",
  events: 0,
  high_water_offset: 0,
  workspace: null,
  producer: { system: "Khipu", version: "1" },
  sharing: { audience: "local", streams: {}, content: {}, audio: {} },
  projector: { state: "running" },
};

test("network envelopes reject malformed rendering and cursor fields at the source", async () => {
  assert.deepEqual(validateHello(hello), hello);
  for (const bad of [
    { ...hello, workspace: {} },
    { ...hello, producer: null },
    { ...hello, sharing: { ...hello.sharing, audio: { generated: "yes" } } },
    { ...hello, high_water_offset: -1 },
    { ...hello, projector: { state: {} } },
  ])
    assert.throws(() => validateHello(bad));
  await assert.rejects(
    loadHello(
      async () => new Response(JSON.stringify({ ...hello, producer: null })),
    ),
    /malformed envelope/,
  );
  const page = {
    epoch: "e",
    after: 0,
    offset: 1,
    high_water_offset: 1,
    has_more: false,
    events: [],
  };
  assert.doesNotThrow(() => validateFeed(page));
  for (const bad of [
    { ...page, offset: -1 },
    { ...page, offset: 0, has_more: true },
    { ...page, events: {} },
    { ...page, has_more: "yes" },
  ])
    assert.throws(() => validateFeed(bad));
  const timeline = JSON.parse(
    readFileSync(
      "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
      "utf8",
    ),
  );
  for (const fields of [
    { lanes: [null] },
    { boundaries: [{ kind: "a", id: "b", reason: {} }] },
    { counts: { x: "many" } },
    { cannot_establish: [{}] },
    { problems: [{ locator: "x", reason: [] }] },
  ])
    assert.throws(() => validateTimeline({ ...timeline, ...fields }));
});

test("research-only playback policy and expiry are shared by cards and player", () => {
  const sound = {
    role: "input",
    kind: "research_sample",
    expiresAt: "2026-09-25T00:00:00Z",
  };
  const sharing = {
    generated: false,
    input_excerpts: false,
    research_samples: true,
  };
  assert.equal(
    audioAllowed(sound, sharing, Date.parse("2026-09-24T00:00:00Z")),
    true,
  );
  assert.equal(
    audioAllowed(sound, sharing, Date.parse(sound.expiresAt)),
    false,
  );
  assert.equal(
    audioAllowed({ ...sound, expiresAt: undefined }, sharing),
    false,
  );
  assert.equal(audioAllowed({ role: "input" }, sharing), false);
  assert.match(retentionLabel(sound), /expires.*never packaged/);
});

test("silent bins stay zero and partial waveform extent is disclosed", () => {
  const markup = renderToStaticMarkup(
    <Waveform
      peaks={{
        state: "derived",
        bins: [[0, 0]],
        partial: true,
        analyzed_end_seconds: 900,
        duration_seconds: 1000,
      }}
      reason=""
    />,
  );
  assert.match(markup, /y1="17" y2="17"/);
  assert.match(markup, /first 900 seconds of 1000 seconds/);
});

test("waveform envelopes preserve extent and reject malformed bins", () => {
  const peaks = {
    state: "derived",
    bins: [[0, 0]],
    partial: true,
    analyzed_start_seconds: 0,
    analyzed_end_seconds: 900,
    duration_seconds: 1000,
  };
  assert.deepEqual(validatePeaks(peaks), peaks);
  for (const bad of [
    { ...peaks, bins: [[-2, 2]] },
    { ...peaks, bins: [[1, -1]] },
    { ...peaks, analyzed_end_seconds: undefined },
    { ...peaks, partial: "yes" },
  ])
    assert.throws(() => validatePeaks(bad));
});
