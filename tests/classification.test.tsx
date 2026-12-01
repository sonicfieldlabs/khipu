import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Classification, {
  type ClassificationCoverage,
} from "../web/src/benchmark/Classification";

test("classification panel distinguishes missing judging and failed execution from observed abstention", () => {
  const value: ClassificationCoverage = {
    contract: "khipu/classification-coverage/v2",
    policy_sha256: "a".repeat(64),
    source_plan_sha256: "b".repeat(64),
    gold_assurance: "User-declared labels only",
    arms: [
      {
        arm: "a",
        total: 3,
        reviewed: 1,
        assessable: 1,
        excluded: 2,
        missing_gold: 0,
        states: {
          missing_review: 1,
          execution_failed: 1,
          execution_cancelled: 0,
          execution_unknown: 0,
          execution_incomplete: 0,
          undetermined: 1,
          refused: 0,
        },
        macro_f1: null,
        outcomes: [{ prediction: null, outcome: "missing_review" }],
      },
    ],
  };
  const html = renderToStaticMarkup(<Classification value={value} />);
  for (const text of [
    "Missing review",
    "Failed execution",
    "Observed undetermined",
    "Refusal",
    "Unassessable",
    "Scientific ranking remains disabled",
    "missing judging is not an observed abstention",
  ])
    assert.ok(html.includes(text), text);
  assert.match(html, /completed execution with a resolved selected review/);
});

test("classification panel does not infer coverage from a legacy frozen estimate", () => {
  const html = renderToStaticMarkup(<Classification />);
  assert.match(html, /coverage is unavailable/);
  assert.doesNotMatch(html, /Diagnostic macro F1/);
});
