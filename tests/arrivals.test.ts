import { test } from "node:test";
import assert from "node:assert/strict";
import {
  type Arrival,
  arrivalListenable,
  arrivalNote,
  arrivalSource,
  arrivalStateLine,
  declaredHeader,
  deliveryKey,
  describeArrival,
  queuedHere,
} from "../web/src/arrivals";

const arrival = (changes: Partial<Arrival> = {}): Arrival => ({
  id: "arr_0123456789abcdef01234567",
  state: "received",
  name: "field take.wav",
  sha256: "a".repeat(64),
  size_bytes: 96044,
  received_at: "2026-11-22T14:03:11Z",
  bytes: "present",
  measured: {
    duration_seconds: 3,
    sample_rate: 48000,
    channels: 1,
    container: "wav",
    codec: "pcm_s16le",
  },
  declared: {},
  listenings: [],
  ...changes,
});

test("the declared sheet travels as base64url of UTF-8 JSON", () => {
  const sheet = { name: "río ñandú 🎙.wav", note: "al borde del agua" };
  const header = declaredHeader(sheet);
  assert.match(header, /^[A-Za-z0-9_-]+$/);
  const decoded = JSON.parse(Buffer.from(header, "base64url").toString("utf8"));
  assert.deepEqual(decoded, sheet);
});

test("a delivery key fits what Khipu accepts and is not repeated", () => {
  const keys = new Set(Array.from({ length: 50 }, deliveryKey));
  assert.equal(keys.size, 50);
  for (const key of keys) assert.match(key, /^[A-Za-z0-9_-]{16,128}$/);
});

test("an arrival is listened to as a file source Khipu resolves itself", () => {
  assert.deepEqual(arrivalSource(arrival()), {
    kind: "file",
    ref: "arrival:arr_0123456789abcdef01234567",
    label: "field take.wav",
    start_seconds: 0,
  });
});

test("only an arrival that still holds its bytes can be selected", () => {
  assert.equal(arrivalListenable(arrival()), true);
  assert.equal(arrivalListenable(arrival({ state: "heard" })), true);
  assert.equal(arrivalListenable(arrival({ state: "failed" })), true);
  assert.equal(arrivalListenable(arrival({ state: "dismissed" })), false);
  assert.equal(
    arrivalListenable(arrival({ state: "expired", bytes: "removed" })),
    false,
  );
});

test("the description says what was measured and names the device as declared", () => {
  assert.equal(
    describeArrival(arrival()),
    "3.0 s · 48000 Hz · mono · Received, not listened to",
  );
  assert.equal(
    describeArrival(
      arrival({
        state: "heard",
        measured: { ...arrival().measured, channels: 2 },
        declared: { device_label: "pocket recorder" },
      }),
    ),
    "3.0 s · 48000 Hz · 2 channels · Heard · declared device: pocket recorder",
  );
});

test("a queued arrival says in which other workspace it waits", () => {
  const hold = (workspace_id: string | null, workspace_name?: string) => ({
    item: "lq_0123456789abcdef01234567",
    workspace_id,
    ...(workspace_name ? { workspace_name } : {}),
    until: "2026-12-01T14:03:11Z",
  });
  const here = arrival({
    state: "queued",
    queued: [hold("ws_here", "Testing")],
  });
  assert.equal(arrivalStateLine(here, "ws_here"), "Queued");
  assert.equal(queuedHere(here, "ws_here"), true);
  const there = arrival({
    state: "queued",
    queued: [hold("ws_there", "Field notes")],
  });
  assert.equal(arrivalStateLine(there, "ws_here"), "Queued in Field notes");
  assert.equal(queuedHere(there, "ws_here"), false);
  const both = arrival({
    state: "queued",
    queued: [hold("ws_here"), hold("ws_there"), hold("ws_there")],
  });
  assert.equal(
    arrivalStateLine(both, "ws_here"),
    "Queued here and in ws_there",
  );
  assert.equal(queuedHere(both, "ws_here"), true);
  // A hold from before holds said whose they were counts as this workspace's.
  const old = arrival({ state: "queued", queued: [hold(null)] });
  assert.equal(arrivalStateLine(old, "ws_here"), "Queued");
  assert.equal(queuedHere(old, "ws_here"), true);
  assert.equal(queuedHere(arrival({ state: "queued" }), "ws_here"), true);
  assert.equal(queuedHere(arrival({ state: "heard" }), "ws_here"), false);
});

test("a listening that was cut or never settled is not called a failure", () => {
  const after = (...statuses: string[]) =>
    arrival({
      state: "failed",
      listenings: statuses.map((status) => ({ status })),
    });
  assert.equal(arrivalStateLine(after("failed")), "Last listening failed");
  assert.equal(
    arrivalStateLine(after("failed", "interrupted")),
    "Last listening was interrupted",
  );
  assert.equal(
    arrivalStateLine(after("interrupted", "unsettled")),
    "Last listening did not settle",
  );
  assert.equal(
    arrivalStateLine(after("unsettled", "failed")),
    "Last listening failed",
  );
});

test("the listener's note is what they wrote last, and never what an agent sent", () => {
  const written = (text: string | null) => ({
    text,
    written_at: "2026-11-30T14:00:00Z",
    by: "operator",
  });
  assert.equal(arrivalNote(arrival()), "");
  assert.equal(arrivalNote(arrival({ declared: { note: "rain" } })), "rain");
  assert.equal(
    arrivalNote(
      arrival({ declared: { note: "rain" }, note: written("rain, then wind") }),
    ),
    "rain, then wind",
  );
  // Withdrawn stays withdrawn, though the delivery carried one.
  assert.equal(
    arrivalNote(arrival({ declared: { note: "rain" }, note: written(null) })),
    "",
  );
  const delivered = {
    delivered_by: "agent:arpa",
    declared: { note: "a model's words" },
  };
  assert.equal(arrivalNote(arrival(delivered)), "");
  assert.equal(
    arrivalNote(arrival({ ...delivered, note: written("what I heard") })),
    "what I heard",
  );
});
