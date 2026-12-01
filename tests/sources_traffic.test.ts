import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {
  resolveSourceMetadata,
  type ListeningSource,
} from "../web/src/listeningSource.ts";

test("resolveSourceMetadata sets traffic_type, source_type, and lifecycle_phase", () => {
  // 1. Radio (temporary stream, audio traffic)
  const radio: ListeningSource = {
    kind: "radio",
    ref: "radio_bogota_un",
    label: "Radio UN Bogota",
  };
  const resolvedRadio = resolveSourceMetadata(radio)!;
  assert.equal(resolvedRadio.source_type, "temporary_stream");
  assert.equal(resolvedRadio.traffic_type, "audio");
  assert.equal(resolvedRadio.capture_bound_s, 30);
  assert.equal(resolvedRadio.effective_retention, "temp_buffer");
  assert.equal(resolvedRadio.lifecycle_phase, "stream_opened");
  assert.match(resolvedRadio.reacquisition_notice!, /not a capture receipt/i);

  // 2. Microphone (live input, audio traffic)
  const mic: ListeningSource = {
    kind: "microphone",
    ref: "device-0",
    label: "Mac Studio Mic",
  };
  const resolvedMic = resolveSourceMetadata(mic)!;
  assert.equal(resolvedMic.source_type, "live_input");
  assert.equal(resolvedMic.traffic_type, "audio");
  assert.equal(resolvedMic.capture_bound_s, 20);
  assert.equal(resolvedMic.lifecycle_phase, "stream_opened");

  // 3. Cosmic (nonacoustic series, context traffic)
  const cosmic: ListeningSource = {
    kind: "cosmic",
    ref: "noaa_swpc_solar_wind_speed",
    label: "Solar Wind Speed",
  };
  const resolvedCosmic = resolveSourceMetadata(cosmic)!;
  assert.equal(resolvedCosmic.source_type, "nonacoustic_series");
  assert.equal(resolvedCosmic.traffic_type, "context");
  assert.equal(resolvedCosmic.effective_retention, "do_not_preserve");
  assert.equal(resolvedCosmic.lifecycle_phase, "window_captured");
  assert.match(resolvedCosmic.reacquisition_notice!, /nonacoustic/i);

  // 4. Library asset (persistent asset, audio traffic)
  const lib: ListeningSource = {
    kind: "library",
    ref: "a".repeat(64),
    label: "Dawn Chorus",
  };
  const resolvedLib = resolveSourceMetadata(lib)!;
  assert.equal(resolvedLib.source_type, "library_asset");
  assert.equal(resolvedLib.traffic_type, "audio");
  assert.equal(resolvedLib.effective_retention, "preserve");
  assert.equal(resolvedLib.lifecycle_phase, "bytes_retained");

  // 5. File / Digital fixture
  const file: ListeningSource = {
    kind: "file",
    ref: "/path/to/test.wav",
    label: "test.wav",
  };
  const resolvedFile = resolveSourceMetadata(file)!;
  assert.equal(resolvedFile.source_type, "digital_fixture");
  assert.equal(resolvedFile.traffic_type, "audio");
  assert.equal(resolvedFile.lifecycle_phase, "window_captured");
});

test("multi_traffic_trace fixture validates strict epistemic boundaries", () => {
  const fixtureUrl = new URL(
    "./fixtures/traffic/multi_traffic_trace.json",
    import.meta.url,
  );
  assert.ok(fs.existsSync(fixtureUrl), "Fixture must exist");

  const data = JSON.parse(fs.readFileSync(fixtureUrl, "utf-8"));
  assert.equal(data.contract, "centaur/traffic-trace/v1");

  const streams = data.streams;
  assert.equal(streams.length, 3);

  const audioStream = streams.find((s: any) => s.traffic_type === "audio");
  assert.ok(audioStream);
  assert.equal(audioStream.source_type, "temporary_stream");
  assert.equal(audioStream.lifecycle_phase, "window_captured");

  const contextStream = streams.find((s: any) => s.traffic_type === "context");
  assert.ok(contextStream);
  assert.equal(contextStream.source_type, "nonacoustic_series");

  const controlStream = streams.find((s: any) => s.traffic_type === "control");
  assert.ok(controlStream);
  assert.equal(controlStream.source_type, "control_directive");

  // Verify verification_assertions
  const assertions = data.verification_assertions;
  assert.equal(assertions.model_reading_report_receives_audio_bytes, false);
  assert.equal(assertions.control_receipt_proves_sound_heard, false);
  assert.equal(assertions.nonacoustic_account_is_acoustic_measurement, false);
  assert.equal(assertions.public_url_is_capture_receipt, false);
  assert.equal(assertions.reacquiring_stream_is_same_byte_relistening, false);
});
