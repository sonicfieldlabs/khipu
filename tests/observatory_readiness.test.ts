import test from "node:test";
import assert from "node:assert/strict";
import type { ReadinessReport } from "../web/src/PublicationReadiness.ts";

/**
 * The readiness report says what a case would support publishing.
 *
 * These checks are on the shape the interface consumes. The behaviour, that an
 * absent grant blocks and that nothing is published, is covered by the Python
 * tests against the audit itself.
 */
test("a readiness report carries the paper's four reproducibility levels", () => {
  const report: ReadinessReport = {
    contract: "centaur/readiness-report/v1",
    run_id: "run-1",
    run_status: "complete",
    readiness: "not_ready",
    blocking_checks: ["grant"],
    reproducibility_level: "inspectable",
    reproducibility_levels: [
      "inspectable",
      "replayable",
      "rerunnable",
      "reproducible_result",
    ],
    reproducibility_reason:
      "A retained, granted media object can be played again.",
    checks: {
      retention_integrity: { passed: false, reason: "no receipt" },
      aperture_registers: {
        passed: true,
        registers: {},
        unrecorded: [],
        reason: "",
      },
      disclosure: {
        passed: true,
        leaked_fields: [],
        omitted_fields: [],
        reason: "",
      },
      grant: {
        passed: false,
        checked: false,
        state: "unchecked",
        fields: [],
        reason: "",
      },
    },
    publishes_nothing: true,
    timestamp: "2026-09-14T00:00:00Z",
  };

  assert.deepEqual(report.reproducibility_levels, [
    "inspectable",
    "replayable",
    "rerunnable",
    "reproducible_result",
  ]);
  assert.equal(report.publishes_nothing, true);
  assert.ok(report.blocking_checks.includes("grant"));
  assert.equal(report.checks.grant.checked, false);
});
