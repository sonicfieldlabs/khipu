import assert from "node:assert/strict";
import { test } from "node:test";
import { settledJob } from "../web/src/ownerContracts.ts";
import { ApiError } from "../web/src/api.ts";
import { readError } from "../web/src/readLifecycle.ts";

test("cancel acknowledgement stays active until the owner proves worker settlement", () => {
  const job = { job_id: "fixture_job", status: "cancelled" };
  assert.equal(
    settledJob({
      ...job,
      metrics: { execution_state: "cancellation_requested" },
    }),
    false,
  );
  assert.equal(
    settledJob({
      ...job,
      metrics: { execution_state: "settled", receipt_ready: false },
    }),
    false,
  );
  assert.equal(
    settledJob({
      ...job,
      metrics: { execution_state: "settled", receipt_ready: true },
    }),
    true,
  );
  assert.equal(
    settledJob({ ...job, metrics: { receipt_ready: false } }),
    false,
  );
  for (const execution_state of ["interrupted", "unknown", "future"]) {
    assert.equal(
      settledJob({ ...job, metrics: { execution_state, receipt_ready: true } }),
      false,
    );
  }
  assert.equal(settledJob({ ...job, status: "needs_review" }), false);
  assert.equal(settledJob({ ...job, status: "unknown" }), false);
});

test("shared error normalization preserves authority status and error identity", () => {
  const denied = new ApiError("Evidence revoked", 423);
  assert.equal(readError(denied, "fallback"), denied);
  assert.equal((readError(denied, "fallback") as ApiError).status, 423);
  assert.equal(
    readError(null, "Khipu unavailable").message,
    "Khipu unavailable",
  );
});
