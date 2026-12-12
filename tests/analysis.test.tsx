import "./station-dom-first.ts";
import test from "node:test";
import assert from "node:assert/strict";
import React, { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { SpecialistControls } from "../web/src/SpecialistControls";
import { SpecialistEvidence } from "../web/src/SpecialistEvidence";
import { sectionFromPath } from "../web/src/stackSections";
import type { Source } from "../web/src/khipuSettings";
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
