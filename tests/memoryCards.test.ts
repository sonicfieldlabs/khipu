import test from "node:test";
import assert from "node:assert/strict";
import { memoryCards } from "../web/src/memoryCards.ts";
const card = {
  akousma_id: "akm_record",
  created_at: "2026-09-10T00:00:00Z",
  summary: "Test",
  duration_seconds: null,
  listening_count: 1,
  distinct_listener_count: 1,
  auditum_contract: "auditum/v1",
  listener_types: ["dsp"],
  source_type: "file",
  origin: "owner",
};
test("memory accepts complete metadata without rewriting provenance", () => {
  assert.deepEqual(memoryCards([card]), [card]);
  assert.deepEqual(memoryCards([]), []);
});
test("invalid owner memory responses fail before table rendering", () => {
  for (const value of [
    null,
    {},
    [null],
    [{ ...card, listener_types: undefined }],
    [{ ...card, summary: {} }],
    [{ ...card, duration_seconds: NaN }],
    [{ ...card, listening_count: -1 }],
  ])
    assert.throws(() => memoryCards(value), /invalid record metadata/);
});
