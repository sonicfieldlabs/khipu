import { test } from "node:test";
import assert from "node:assert/strict";
import {
  digest,
  parseManifest,
  parseSnapshot,
  projection,
  readBounded,
} from "../web/src/bundle.ts";
const record = {
  projection_contract: "akousmata/public-record/v1",
  akousma_id: "akm_fixture",
  created_at: "2026-09-06T00:00:00Z",
  source_schema_version: "1.6.0",
  summary: "A synthetic fixture",
};
const snapshot = {
  contract: "listeningstackweb/snapshot/v1",
  snapshot_id: "fixture",
  source_time: record.created_at,
  records: [record],
  run: {
    ref: "run_fixture",
    record_ref: record.akousma_id,
    engine: "stub",
    gateway_contract: "oida/gateway/v0.6",
  },
  stages: {
    reception: "cached",
    listening: "cached",
    voicing: "unavailable",
    composing: "unavailable",
    condensing: "cached",
  },
};
const manifest = {
  contract: "listeningstackweb/cache-manifest/v1",
  snapshot: "snapshot.json",
  sha256: "a".repeat(64),
  created_at: record.created_at,
  expires_at: "2026-10-06T00:00:00Z",
  policy_revision: "fixture",
  audio: {
    file: "pulse.wav",
    sha256: "b".repeat(64),
    permission: "synthetic-demonstration",
    description: "Synthetic",
  },
};
const now = Date.parse("2026-09-07T00:00:00Z");
test("supported projections and cached run references retain identity", () => {
  assert.equal(
    parseSnapshot(snapshot).run.record_ref,
    projection(record).akousma_id,
  );
  assert.equal(parseManifest(manifest, now).audio.file, "pulse.wav");
});
test("private and unknown fields cannot enter downloadable records or manifests", () => {
  for (const key of [
    "extensions",
    "annotations",
    "listening",
    "location",
    "schema_version",
  ])
    assert.throws(() =>
      projection({ ...record, [key]: { private: "canary" } }),
    );
  assert.throws(() =>
    parseManifest({ ...manifest, private_notes: "canary" }, now),
  );
  assert.throws(() => parseSnapshot({ ...snapshot, private_notes: "canary" }));
  assert.throws(() =>
    projection({ ...record, audio: { uri: "file:///private/record.wav" } }),
  );
});
test("unavailable stages cannot claim live or generated evidence", () => {
  assert.throws(() =>
    parseSnapshot({
      ...snapshot,
      stages: { ...snapshot.stages, voicing: "live" },
    }),
  );
  assert.throws(() =>
    parseSnapshot({ ...snapshot, run: { ...snapshot.run, engine: "model" } }),
  );
});
test("unresolved runs and borrowed record identities are refused", () => {
  assert.throws(() =>
    parseSnapshot({
      ...snapshot,
      run: { ...snapshot.run, record_ref: "private" },
    }),
  );
  assert.throws(() => parseSnapshot({ ...snapshot, records: [] }));
});
test("expiry, unsupported paths and invalid digests fail closed", () => {
  assert.throws(() => parseManifest(manifest, Date.parse("2026-10-07")));
  assert.throws(() =>
    parseManifest(
      { ...manifest, audio: { ...manifest.audio, file: "../private.wav" } },
      now,
    ),
  );
  assert.throws(() => parseManifest({ ...manifest, sha256: "bad" }, now));
});
test("actual SHA-256 changes with bytes", async () => {
  const bytes = new TextEncoder().encode("abc");
  assert.equal(
    await digest(bytes),
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
  assert.notEqual(
    await digest(bytes),
    await digest(new TextEncoder().encode("abd")),
  );
});
test("response reader caps streamed data and rejects unavailable requests", async () => {
  await assert.rejects(readBounded(new Response("abcd"), 3));
  await assert.rejects(readBounded(new Response("no", { status: 503 }), 10));
  assert.equal(
    new TextDecoder().decode(await readBounded(new Response("abc"), 3)),
    "abc",
  );
});
