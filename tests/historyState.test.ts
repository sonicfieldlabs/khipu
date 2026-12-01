import test from "node:test";
import assert from "node:assert/strict";
import {
  apertureLabels,
  evidenceAccessState,
  executionStatus,
  historyUrl,
  readHistoryRoute,
  shouldPollExecution,
  validExecutionDetail,
} from "../web/src/historyState.ts";

test("History route precedence is record, execution, view, then default", () => {
  assert.equal(
    readHistoryRoute("?view=snapshots&execution=run:r1&record=akm_1").view,
    "records",
  );
  assert.equal(
    readHistoryRoute("?view=records&execution=loop:l1").view,
    "executions",
  );
  assert.equal(readHistoryRoute("?view=snapshots").view, "snapshots");
  assert.equal(readHistoryRoute("").view, "executions");
  assert.match(
    readHistoryRoute("?record=../../private").problem,
    /invalid identifier/,
  );
  assert.match(
    readHistoryRoute("?execution=unknown:x").problem,
    /invalid identifier/,
  );
});

test("History URLs retain only the active selection", () => {
  assert.equal(historyUrl("executions"), "/history");
  assert.equal(
    historyUrl("records", { record: "akm:one" }),
    "/history?record=akm%3Aone",
  );
  assert.equal(
    historyUrl("executions", { execution: "run:r1" }),
    "/history?execution=run%3Ar1",
  );
});

test("execution liveness comes from validated detail, including occurrences", () => {
  assert.equal(
    executionStatus({ runs: [{ status: "complete" }] }, "running"),
    "complete",
  );
  assert.equal(
    shouldPollExecution({ occurrence: { status: "dispatching" } }),
    true,
  );
  assert.equal(
    shouldPollExecution({ path: { status: "needs_review" } }),
    false,
  );
  assert.equal(validExecutionDetail("run", { runs: [{}] }), true);
  assert.equal(validExecutionDetail("run", { runs: [] }), false);
  assert.equal(validExecutionDetail("schedule", { occurrence: {} }), true);
});

test("record evidence keeps access, permission, and claim states separate", () => {
  assert.deepEqual(
    apertureLabels({
      extensions: {
        "oida.aperture": {
          decision: { outcome: "permitted", claim_status: "inferred" },
        },
      },
    }),
    { permission: "permitted", claim: "inferred" },
  );
  assert.deepEqual(apertureLabels({}), {
    permission: "unknown",
    claim: "undetermined",
  });
  assert.equal(evidenceAccessState(403), "withheld");
  assert.equal(evidenceAccessState(410), "expired or revoked");
  assert.equal(evidenceAccessState(500), "unknown");
});
