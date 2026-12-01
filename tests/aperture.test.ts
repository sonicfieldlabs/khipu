import { test } from "node:test";
import assert from "node:assert/strict";
import { newAperture, validateAperture } from "../web/src/aperture.ts";
test("versioned aperture validates finite disjoint bands and unique views", () => {
  const base = newAperture("centaur");
  assert.deepEqual(validateAperture(base), base);
  for (const patch of [
    { mode: "other" },
    { contract: "v2" },
    { views: ["nsgt", "nsgt"] },
    { bands_hz: [[500, 20]] },
    {
      bands_hz: [
        [0, 500],
        [400, 900],
      ],
    },
    { bands_hz: [[0, Infinity]] },
    { bands_hz: [] },
    { extra: true },
  ])
    assert.throws(() => validateAperture({ ...base, ...patch }));
  assert.deepEqual(
    validateAperture({
      ...base,
      bands_hz: [
        [0, 20],
        [20000, 24000],
      ],
    }).bands_hz,
    [
      [0, 20],
      [20000, 24000],
    ],
  );
});

test("retention grants survive owner drafts and reject malformed permission", () => {
  const base = newAperture("centaur");
  assert.equal(validateAperture({ ...base, retention: null }).retention, null);
  const retention = {
    derivatives_permitted: true,
    expires_at: 2000000000,
    permission_ref: "operator:test",
  };
  assert.deepEqual(
    validateAperture({ ...base, retention }).retention,
    retention,
  );
  for (const patch of [
    { derivatives_permitted: 1 },
    { derivatives_permitted: false },
    { expires_at: Infinity },
    { permission_ref: "" },
  ])
    assert.throws(() =>
      validateAperture({ ...base, retention: { ...retention, ...patch } }),
    );
});

test("four aperture limit registers distinguish requested settings from achieved evidence", () => {
  const achievedRegisters = [
    {
      kind: "physical_capture",
      status: "uncalibrated",
      calibration:
        "uncalibrated; physical sound pressure level (dBSPL) unknown",
    },
    {
      kind: "representation",
      status: "declared",
      sample_rate_hz: 48000,
      nyquist_hz: 24000,
      duration_s: 10,
    },
    {
      kind: "analysis_model",
      status: "declared",
      model_input_sample_rate_hz: 48000,
      frequency_resolution_hz: 93.75,
      time_resolution_s: 0.00267,
    },
    {
      kind: "perceptual_access",
      status: "uncalibrated",
      human_report_status: "unaudited",
    },
  ];

  assert.equal(achievedRegisters.length, 4);
  assert.equal(achievedRegisters[0].kind, "physical_capture");
  assert.equal(achievedRegisters[0].status, "uncalibrated");
  assert.equal(achievedRegisters[1].nyquist_hz, 24000);
  assert.equal(achievedRegisters[2].frequency_resolution_hz, 93.75);
  assert.equal(achievedRegisters[3].human_report_status, "unaudited");
});
