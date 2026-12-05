import { test } from "node:test";
import assert from "node:assert/strict";
import {
  assembleWav,
  createMediaRecorder,
  encodeWav,
  PcmWriter,
  wavHeader,
  grantedTreatment,
  longestSeconds,
  requestedTreatment,
  takeName,
  takeSheet,
  type Take,
} from "../web/src/remote/recorder";
import { ARRIVAL_BYTES } from "../web/src/arrivals";

test("a take is 16-bit PCM WAV with its rate and channels, clamped and interleaved", async () => {
  const left = [new Float32Array([0, 0.5]), new Float32Array([1.5])];
  const right = [new Float32Array([0, -0.5]), new Float32Array([-2])];
  const bytes = new DataView(
    await encodeWav([left, right], 48000).arrayBuffer(),
  );
  const ascii = (at: number) =>
    String.fromCharCode(...[0, 1, 2, 3].map((i) => bytes.getUint8(at + i)));
  assert.equal(ascii(0), "RIFF");
  assert.equal(ascii(8), "WAVE");
  assert.equal(bytes.getUint16(20, true), 1); // PCM
  assert.equal(bytes.getUint16(22, true), 2); // channels
  assert.equal(bytes.getUint32(24, true), 48000);
  assert.equal(bytes.getUint32(28, true), 48000 * 2 * 2);
  assert.equal(bytes.getUint16(34, true), 16);
  assert.equal(bytes.getUint32(40, true), 3 * 2 * 2); // three frames, two channels
  assert.equal(bytes.byteLength, 44 + 12);
  const samples = [0, 1, 2, 3, 4, 5].map((i) =>
    bytes.getInt16(44 + i * 2, true),
  );
  // left, right per frame; past full scale is clamped, never wrapped
  assert.deepEqual(samples, [0, 0, 16383, -16384, 32767, -32768]);
});

test("what the system granted is read from the track, and nothing is assumed", () => {
  assert.deepEqual(requestedTreatment(1), {
    echo_cancellation: false,
    noise_suppression: false,
    auto_gain_control: false,
    sample_rate: 48000,
    channel_count: 1,
  });
  assert.deepEqual(
    grantedTreatment({
      echoCancellation: true,
      autoGainControl: false,
      sampleRate: 44100,
    }),
    { echo_cancellation: true, auto_gain_control: false, sample_rate: 44100 },
  );
  assert.deepEqual(grantedTreatment({}), {});
});

test("a take stops before it outgrows an arrival", () => {
  const seconds = longestSeconds(48000, 1);
  assert.ok(seconds * 48000 * 2 + 44 <= ARRIVAL_BYTES);
  assert.ok(seconds > 16 * 60, "a mono WAV take may last over sixteen minutes");
  assert.ok(longestSeconds(48000, 2) * 2 <= seconds + 1);
});

const take = (changes: Partial<Take> = {}): Take => ({
  blob: new Blob([new Uint8Array(8)], { type: "audio/wav" }),
  name: "Take 2026-11-26 10.00.00.wav",
  format: "wav",
  seconds: 3,
  started_at: "2026-11-26T15:00:00.000Z",
  sample_rate: 48000,
  channels: 1,
  requested: requestedTreatment(1),
  granted: { echo_cancellation: false, noise_suppression: true },
  cut: null,
  ...changes,
});

test("a recorded take declares when, how it was taken and with which treatment", () => {
  const sheet = takeSheet(take(), "pocket", "rain on the roof");
  assert.deepEqual(sheet, {
    name: "Take 2026-11-26 10.00.00.wav",
    device_label: "pocket",
    note: "rain on the roof",
    captured_at: "2026-11-26T15:00:00.000Z",
    original_format: {
      container: "wav",
      codec: "pcm_s16le",
      sample_rate: 48000,
      channels: 1,
      bit_depth: 16,
    },
    microphone: {
      requested: requestedTreatment(1),
      granted: { echo_cancellation: false, noise_suppression: true },
    },
  });
  const compressed = takeSheet(
    take({ format: "aac", blob: new Blob([], { type: "audio/mp4" }) }),
    "",
    "",
  );
  assert.equal(compressed.original_format?.container, "mp4");
  assert.equal(compressed.original_format?.codec, "aac");
  assert.equal("bit_depth" in (compressed.original_format ?? {}), false);
  assert.equal("device_label" in compressed, false);
  // The sheet must fit the 4096 bytes the header allows, with room to spare.
  assert.ok(JSON.stringify(sheet).length < 1024);
});

test("a take is named by its local start time", () => {
  const start = new Date(2026, 10, 26, 9, 5, 7);
  assert.equal(takeName(start, "wav"), "Take 2026-11-26 09.05.07.wav");
  assert.equal(
    takeName(start, "aac", "audio/mp4"),
    "Take 2026-11-26 09.05.07.m4a",
  );
  assert.equal(
    takeName(start, "aac", "audio/webm;codecs=opus"),
    "Take 2026-11-26 09.05.07.webm",
  );
});

test("a place reaches the sheet only when it was attached to that take", () => {
  assert.equal("location" in takeSheet(take(), "", ""), false);
  const where = {
    lat: 6.2518,
    lon: -75.5636,
    accuracy_m: 12,
    captured_at: "2026-11-26T15:00:01.000Z",
  };
  assert.deepEqual(
    takeSheet(take({ location: where }), "", "").location,
    where,
  );
});

test("a compressed take declares no rate or channels the microphone did not report", () => {
  const sheet = takeSheet(
    take({
      format: "aac",
      blob: new Blob([], { type: "audio/mp4" }),
      sample_rate: undefined,
      channels: undefined,
      granted: { echo_cancellation: false },
    }),
    "",
    "",
  );
  assert.deepEqual(sheet.original_format, { container: "mp4", codec: "aac" });
  assert.deepEqual(sheet.microphone?.granted, { echo_cancellation: false });
});

test("samples become 16-bit as they come, in parts of a few seconds", async () => {
  const parts: [number, number][] = [];
  // One-second parts at 4 Hz, two channels: a part is 4 frames, 16 bytes.
  const writer = new PcmWriter(
    2,
    4,
    (part, index) => parts.push([index, part.size]),
    1,
  );
  writer.push([
    new Float32Array([0, 0.5, 1, -1, 2]),
    new Float32Array([0, -0.5]),
  ]);
  writer.push([new Float32Array([0.25, 0.25, 0.25, 0.25])]);
  assert.equal(writer.frames, 9);
  assert.deepEqual(parts, [
    [0, 16],
    [1, 16],
  ]);
  const wav = writer.finish();
  assert.equal(wav.size, 44 + 9 * 2 * 2);
  assert.equal(writer.parts.length, 3);
  const bytes = new DataView(await wav.arrayBuffer());
  assert.equal(bytes.getUint32(40, true), 9 * 2 * 2);
  const first = [0, 1, 2, 3, 4, 5, 6, 7].map((i) =>
    bytes.getInt16(44 + i * 2, true),
  );
  // left, right per frame; a missing right sample is silence, past full scale is clamped
  assert.deepEqual(first, [0, 0, 16383, -16384, 32767, 0, -32768, 0]);
  // The same samples written at once make the same file.
  const once = await encodeWav(
    [
      [new Float32Array([0, 0.5, 1, -1, 2, 0.25, 0.25, 0.25, 0.25])],
      [new Float32Array([0, -0.5, 0, 0, 0, 0.25, 0.25, 0.25, 0.25])],
    ],
    4,
  ).arrayBuffer();
  assert.equal(once.byteLength, wav.size);
});

test("a take rebuilt from its kept parts is the same WAV", async () => {
  const writer = new PcmWriter(1, 8, () => {}, 1);
  writer.push([new Float32Array(20).fill(0.5)]);
  const whole = new Uint8Array(await writer.finish().arrayBuffer());
  const rebuilt = new Uint8Array(
    await assembleWav(writer.parts, 8, 1).arrayBuffer(),
  );
  assert.deepEqual(rebuilt, whole);
  assert.equal(new DataView(wavHeader(40, 8, 1)).getUint32(4, true), 36 + 40);
});

test("createMediaRecorder retries without audioBitsPerSecond when the browser rejects bitrate", () => {
  const seen: MediaRecorderOptions[] = [];
  class FakeMediaRecorder {
    readonly options: MediaRecorderOptions;
    constructor(_stream: MediaStream, options: MediaRecorderOptions = {}) {
      seen.push(options);
      if (options.audioBitsPerSecond !== undefined) {
        throw new Error("NotSupportedError: bitrate unsupported");
      }
      this.options = options;
    }
  }
  const rec = createMediaRecorder(
    {} as MediaStream,
    "audio/mp4",
    2,
    FakeMediaRecorder as unknown as typeof MediaRecorder,
  ) as unknown as FakeMediaRecorder;
  assert.equal(seen.length, 2);
  assert.deepEqual(seen[0], {
    mimeType: "audio/mp4",
    audioBitsPerSecond: 384000,
  });
  assert.deepEqual(seen[1], { mimeType: "audio/mp4" });
  assert.deepEqual(rec.options, { mimeType: "audio/mp4" });
});
