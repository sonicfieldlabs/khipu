import "./station-dom-first.ts";
import test from "node:test";
import assert from "node:assert/strict";
import React, { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { SpecialistControls } from "../web/src/SpecialistControls";
import { SpecialistEvidence } from "../web/src/SpecialistEvidence";
import { sectionFromPath } from "../web/src/stackSections";
import { initial, type Source } from "../web/src/khipuSettings";
import type { SpecialistTask } from "../web/src/catalog";

Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });

test("Stack selects up to three deployments and clears translation on a model change", () => {
  assert.equal(sectionFromPath("/stack/analysis"), "analysis");
  const tasks: SpecialistTask[] = (
    ["transcribe", "omni_3b", "omni_7b", "bioacoustics"] as const
  ).map((id) => ({
    id,
    name: id,
    available: true,
    detail: "ready",
    deployments: [
      { id: id + "-default", default: true, available: true, detail: "ready" },
      ...(id === "transcribe"
        ? [
            {
              id: "whisper",
              default: false,
              available: true,
              detail: "ready",
              tasks: ["transcribe", "translate"],
              measured_peak_memory_mib: 891,
            },
          ]
        : []),
    ],
  }));
  let selected: Source;
  function Picker() {
    const [source, update] = useState({} as Source);
    selected = source;
    return (
      <SpecialistControls
        source={source}
        onChange={(v) => update({ ...source, ...v })}
        tasks={tasks}
        limit={3}
      />
    );
  }
  const el = document.createElement("div"),
    root = createRoot(el);
  document.body.appendChild(el);
  act(() => root.render(<Picker />));
  const checks = el.querySelectorAll("input");
  for (const i of [0, 1, 2]) act(() => checks[i].click());
  assert.ok(checks[3].disabled);
  function change(index: number, value: string) {
    const field = el.querySelectorAll("select")[index];
    act(() => {
      field.value = value;
      field.dispatchEvent(new window.Event("change", { bubbles: true }));
    });
  }
  change(0, "whisper");
  assert.match(el.textContent ?? "", /891 MiB/);
  change(1, "translate");
  assert.equal(selected!.speech_task, "translate");
  change(0, "transcribe-default");
  assert.equal(selected!.speech_task, "transcribe");
  act(() => checks[0].click());
  assert.equal(selected!.specialist_deployments?.transcribe, undefined);
  assert.equal(checks[3].disabled, false);
  act(() => root.unmount());
  el.remove();
});

test("the comparison seeks in source time and labels simulations, translation, Perch and model estimates", () => {
  const el = document.createElement("div"),
    root = createRoot(el);
  const lanes = [
    {
      task: "bioacoustics",
      time_origin: { start_seconds: 3 },
      evidence: {
        result: {
          mock: true,
          windows: [
            {
              start_seconds: 1,
              end_seconds: 2,
              taxa: [{ label: "test bird", logit: 2 }],
            },
          ],
        },
      },
    },
    {
      task: "transcribe",
      evidence: {
        result: {
          task: "translate",
          target_language: "en",
          source_language: "es",
          spans: [{ start_seconds: 0, end_seconds: 0.5, text: "words" }],
        },
      },
    },
    {
      task: "speech_quality",
      evidence: {
        result: {
          hypotheses: [
            { start_seconds: 0, end_seconds: 1, sig: 2, bak: 2, ovrl: 3 },
          ],
        },
      },
    },
  ];
  act(() =>
    root.render(
      <SpecialistEvidence lanes={lanes} audioKey={"a".repeat(64)} original />,
    ),
  );
  const buttons = el.querySelectorAll("button");
  act(() => buttons[0].click());
  assert.equal(buttons[0].getAttribute("aria-pressed"), "true");
  act(() => buttons[1].click());
  assert.equal(el.querySelector("audio")?.currentTime, 4);
  for (const text of [
    "Simulated result",
    "test bird",
    "Translation hypothesis",
    "es → en",
    "OVRL 3.00",
  ])
    assert.ok(el.textContent?.includes(text), text);
  act(() => root.unmount());
});

test("description playback uses checked claims, never input windows or legacy prose", () => {
  const el = document.createElement("div"),
    root = createRoot(el);
  const result = {
    contract: "oida/interval-hypotheses/v1",
    duration_seconds: 4,
    source_offset_seconds: 11,
    described_seconds: 1,
    coverage_windows: [{ start_seconds: 0, end_seconds: 4 }],
    hypotheses: [
      {
        start_seconds: 1,
        end_seconds: 2,
        source_start_seconds: 12,
        source_end_seconds: 13,
        text: "pulse",
      },
    ],
    exclusions: [{ index: 2, reason: "outside_excerpt" }],
    text: "excluded prose",
  };
  const lane = {
    task: "omni_3b",
    time_origin: { start_seconds: 11 },
    evidence: { result },
  };
  function show() {
    act(() =>
      root.render(
        <SpecialistEvidence
          lanes={[lane]}
          audioKey={"a".repeat(64)}
          original
        />,
      ),
    );
  }
  show();
  assert.match(el.textContent!, /Model hypotheses/);
  assert.match(el.textContent!, /outside excerpt/);
  assert.doesNotMatch(el.textContent!, /excluded prose/);
  assert.equal(el.querySelectorAll("button").length, 1);
  act(() => el.querySelector("button")!.click());
  assert.equal(el.querySelector("audio")?.currentTime, 12);
  result.hypotheses[0].end_seconds = 210;
  show();
  assert.doesNotMatch(el.textContent!, /pulse|excluded prose/);
  result.contract = "legacy";
  show();
  assert.match(el.textContent!, /withheld/);
  act(() => root.unmount());
});

import { generatorControls, generatorIssue } from "../web/src/generatorChoice";

test("Saved unavailable selector is visible and can be removed without substitution", () => {
  const el = document.createElement("div"),
    root = createRoot(el);
  const source: Source = {
    ...initial.source,
    specialist_tasks: ["audio_flamingo"],
    specialist_deployments: {
      audio_flamingo: {
        provider_id: "oida_specialists",
        model_id: "audio_flamingo",
        deployment_id: "missing-think",
      },
    },
  };
  let changed: Partial<Source> = {};
  const task: SpecialistTask = {
    id: "audio_flamingo",
    name: "Audio",
    available: true,
    detail: "",
    deployments: [
      { id: "standard", default: true, available: true, detail: "" },
    ],
  };
  act(() =>
    root.render(
      <SpecialistControls
        tasks={[task]}
        source={source}
        onChange={(p) => (changed = p)}
        limit={9}
      />,
    ),
  );
  assert.match(el.textContent!, /missing-think/);
  assert.match(el.textContent!, /1 of 3/);
  assert.equal(el.querySelector("select")?.value, "");
  act(() => el.querySelector("input")!.click());
  assert.deepEqual(changed.specialist_tasks, []);
  assert.deepEqual(changed.specialist_deployments, {});
  act(() => root.unmount());
});

test("Effective generator controls intersect workspace operations and exact readiness", () => {
  const entry = {
    provider: "ace_step",
    model: "turbo",
    id: "ace-turbo",
    name: "ACE",
    min_duration: 1,
    max_duration: 120,
    available: true,
    operations: ["generate", "continue"],
    capability: {
      state: { available: true },
      controls: {
        min_duration: 10,
        max_duration: 30,
        operations: ["generate"],
        fixed: { steps: 8, cfg_scale: 1 },
        adjustable: ["prompt"],
      },
    },
  };
  const spec = generatorControls(entry);
  assert.deepEqual(spec.operations, ["generate"]);
  assert.equal(spec.fixed?.steps, 8);
  assert.equal(spec.min, 10);
  assert.equal(spec.max, 30);
  assert.equal(spec.can("negative_prompt"), false);
  assert.match(
    generatorIssue(entry, [
      { id: "ace_step", available: true, ready_models: ["other"] },
    ]),
    /checkpoint/,
  );
  assert.equal(
    generatorIssue(entry, [{ id: "ace_step", available: true }]),
    "",
  );
  assert.match(
    generatorIssue({ ...entry, provider: "elevenlabs" }),
    /human review/,
  );
});

test("Evidence distinguishes abstention, repetition, invalid timing and attributed disagreement", () => {
  const el = document.createElement("div"),
    root = createRoot(el);
  const result = {
    contract: "oida/interval-hypotheses/v1",
    status: "undetermined",
    duration_seconds: 10,
    source_offset_seconds: 4,
    described_seconds: 0,
    hypotheses: [],
    text: "unsafe original",
    exclusions: [
      { reason: "abstained" },
      { reason: "phrase_loop" },
      { reason: "outside_excerpt" },
    ],
  };
  act(() =>
    root.render(
      <SpecialistEvidence
        disagreements={[
          {
            summary: "Onset differs",
            positions: [{ participant_id: "first", claim: "near the end" }],
          },
        ]}
        lanes={[
          {
            task: "audio_flamingo",
            time_origin: { start_seconds: 4 },
            evidence: { result, limitations: ["No inference of silence"] },
          },
        ]}
      />,
    ),
  );
  for (const part of [
    "Onset differs",
    "near the end",
    "Source offset 4.00",
    "Model abstained",
    "Invalid timing",
    "Repetitive output",
    "No inference of silence",
  ])
    assert.ok(el.textContent!.includes(part), part);
  assert.doesNotMatch(el.textContent!, /unsafe original/);
  act(() => root.unmount());
});
