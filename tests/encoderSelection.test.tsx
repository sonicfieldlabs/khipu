import "./station-dom-first.ts";
import test from "node:test";
import assert from "node:assert/strict";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { AcousticSearch } from "../web/src/AcousticSearch";

Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
test("Opening and changing encoder does not inspect jobs or enable unavailable alternatives", async () => {
  const calls: string[] = [];
  const previous = globalThis.fetch;
  const target = document.createElement("div");
  document.body.appendChild(target);
  const root = createRoot(target);
  const entry = (id: string, available: boolean) => ({
    identity: {
      deployment: id,
      family: "mert-95m",
      space_id: id + "-hash",
      space: { dimensions: 768, preprocessing_sha256: "prep-" + id },
    },
    usage: { license: "fixture", restrictions: "Research only" },
    controls: { modalities: ["audio"] },
    resources: { backend: "cpu", residency: "fits" },
    state: { available, reason: available ? null : "Unsupported host" },
  });
  const choices = [
    entry("first", true),
    entry("second", true),
    entry("invalid", false),
  ];
  globalThis.fetch = async (input) => {
    calls.push(String(input));
    return Response.json({
      available: true,
      encoder_deployments: choices,
      selected: choices[String(input).includes("second") ? 1 : 0],
    });
  };
  try {
    await act(async () => root.render(<AcousticSearch analysis />));
    await act(async () => {
      target.querySelector("summary")!.click();
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
    const picker = target.querySelector("select")!;
    assert.equal(picker.options[3].disabled, true);
    await act(async () => {
      picker.value = "second";
      picker.dispatchEvent(new window.Event("change", { bubbles: true }));
    });
    assert.deepEqual(calls, [
      "/api/owner/analysis/embeddings/status?catalog_only=true",
      "/api/owner/analysis/embeddings/status?catalog_only=true&model_id=second",
    ]);
    assert.match(target.textContent!, /prep-second/);
    assert.match(target.textContent!, /Research only/);
    assert.ok(
      target.querySelector<HTMLOptionElement>('option[value="text"]')!.disabled,
    );
  } finally {
    await act(async () => root.unmount());
    target.remove();
    globalThis.fetch = previous;
  }
});
