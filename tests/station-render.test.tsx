import React from "react";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { renderToString } from "react-dom/server";
import {
  syntheticStatus,
  StationView,
  viewOfTimeline,
} from "../web/src/StationPage.tsx";
import { ContentStore } from "../web/src/station/content/content.ts";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";

Object.assign(globalThis, { React });

const timeline = validateTimeline(
  JSON.parse(
    readFileSync(
      "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
      "utf-8",
    ),
  ),
);
const view = viewOfTimeline(
  timeline,
  "replay",
  "Synthetic fixture for a render check.",
  true,
);

test("every panel renders at the start and the end of a replay", () => {
  for (const cursor of [0, view.events.length - 1]) {
    const html = renderToString(
      <StationView view={view} cursor={cursor} status={syntheticStatus()} />,
    );
    // The page reads as the reader's Station (U7): four compact panels in two rows, and the
    // sources as switches in the Agent Listening header.
    for (const heading of [
      "Agent Listening",
      "Akousmata Map",
      "Agent Audio",
      "Auditum Browser",
    ])
      assert.ok(html.includes(heading), heading);
    assert.ok(
      html.includes('aria-label="Signals: the sources this session admitted"'),
    );
    // No source is admitted at the first event; by the last, each is a switch.
    assert.ok(
      cursor === 0
        ? html.includes("none yet") || html.includes('role="switch"')
        : html.includes('role="switch"'),
    );
    assert.equal((html.match(/data-density="compact"/g) ?? []).length, 4);
    assert.ok(html.includes("<h1>Station</h1>") && html.includes("synthetic"));
    assert.ok(!html.includes("CANARY"));
  }
});

test("a fixture is never shown as live, and no framing appears unless configured", () => {
  const html = renderToString(
    <StationView view={view} cursor={10} status={syntheticStatus()} />,
  );
  assert.ok(!html.includes(">LIVE<") && !html.includes("(live)"));
  // The default framing is none: no eyebrow, tagline or credit of any presentation.
  assert.ok(!/station-(?:eyebrow|tagline|credit)/.test(html));
});

test("shared text is quoted, and withheld text says so instead of appearing", () => {
  const content = new ContentStore();
  const account = view.events.find(
    (e) => e.kind === "listening.account_retained",
  )!;
  content.prime(account.content_ref!, {
    state: "shared",
    text: "Rain on a metal roof",
  });
  const record = view.events.find(
    (e) =>
      e.kind === "memory.record_retained" &&
      e.refs?.record !== account.refs?.record,
  )!;
  content.prime(record.content_ref!, { state: "withheld" });
  const html = renderToString(
    <StationView
      view={view}
      cursor={view.events.length - 1}
      status={syntheticStatus()}
      content={content}
    />,
  );
  assert.ok(html.includes("<q") && html.includes("Rain on a metal roof"));
  assert.ok(
    html.includes("Withheld under current policy") &&
      html.includes("withheld-card"),
  );
});

test("in a package, a sound the package does not hold says so instead of offering to play", async () => {
  const { AudioBackendContext } =
    await import("../web/src/station/audio/playback.ts");
  const backend = {
    id: "package:test",
    has: () => false,
    audio: async () => new Blob(),
    peaks: async () => ({ state: "unavailable" as const }),
  };
  const html = renderToString(
    <AudioBackendContext.Provider value={backend}>
      <StationView
        view={view}
        cursor={view.events.length - 1}
        status={syntheticStatus()}
        sharing={{ generated: true, input_excerpts: true }}
      />
    </AudioBackendContext.Provider>,
  );
  assert.ok(html.includes("unavailable: not in this package"));
});

test("a research sample is labelled local only and needs its own sharing switch", () => {
  const record = view.events.find((e) => e.kind === "memory.record_retained")!;
  const sample = {
    ...record,
    id: "ev_" + "a".repeat(24),
    family: "sounding",
    kind: "sounding.available",
    subject: { owner: "oida", kind: "sound", id: "snd_" + "b".repeat(20) },
    refs: { sound: "snd_" + "b".repeat(20), records: [record.subject.id] },
    facts: {
      sound_kind: "research_sample",
      sound_role: "input",
      audience: "local",
      // A sample lives at most 30 days; date it from now so the fixture never expires on its own.
      expires_at: new Date(Date.now() + 29 * 86_400_000).toISOString(),
    },
    content_ref: undefined,
  } as typeof record;
  const withSample = { ...view, events: [...view.events, sample] };
  const html = (sharing: {
    generated: boolean;
    input_excerpts: boolean;
    research_samples?: boolean;
  }) =>
    renderToString(
      <StationView
        view={withSample}
        cursor={withSample.events.length - 1}
        status={syntheticStatus()}
        sharing={sharing}
      />,
    );
  const off = html({ generated: true, input_excerpts: true });
  assert.ok(off.includes("research sample · local only"));
  assert.ok(
    off.includes("Play the research sample of memory") &&
      off.includes("unavailable: not shared by Khipu"),
  );
  const on = html({
    generated: true,
    input_excerpts: true,
    research_samples: true,
  });
  assert.ok(
    /Play the research sample of memory #\d+ \(unavailable: enable playback first\)/.test(
      on,
    ),
  );
});
