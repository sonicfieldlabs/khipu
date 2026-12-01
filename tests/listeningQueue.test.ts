import { test } from "node:test";
import assert from "node:assert/strict";
import {
  describeItem,
  describePreview,
  type QueueItem,
  type QueuePreview,
} from "../web/src/listeningQueue";

const item = (changes: Partial<QueueItem> = {}): QueueItem => ({
  id: "lq_0123456789abcdef01234567",
  request_id: "lq_0123456789abcdef01234567",
  status: "queued",
  kind: "run",
  preset: "quiet",
  queued_at: "2026-11-22T14:03:11Z",
  expires_at: "2026-11-23T14:03:11Z",
  summary: {
    preset_name: "Quiet room",
    label: "field take.wav",
    window: "first",
    start_seconds: 0,
    seconds: 20,
    passes: 1,
    outside: [],
  },
  origin: { ingress: "loopback" },
  ...changes,
});

const preview = (changes: Partial<QueuePreview> = {}): QueuePreview => ({
  status: "prepared_not_queued",
  kind: "run",
  label: "field take.wav",
  preset_name: "Quiet room",
  passes: 1,
  seconds: 20,
  outside: [],
  ...changes,
});

test("an item says what it will hear, with which preset, and its state", () => {
  assert.equal(
    describeItem(item()),
    "field take.wav · Quiet room · 20 s from 0 s · Queued",
  );
  assert.equal(
    describeItem(
      item({
        kind: "program",
        status: "needs_review",
        summary: { ...item().summary, passes: 4, seconds: 60, window: "whole" },
        origin: { ingress: "tailnet", device_label: "pocket" },
      }),
    ),
    "field take.wav · Quiet room · 4 windows of 60 s · Needs review · ordered through the tailnet · from pocket",
  );
});

test("the line before an order says its passes and what leaves the local envelope", () => {
  assert.equal(
    describePreview(preview()),
    "one listening, inside the local envelope.",
  );
  assert.equal(
    describePreview(
      preview({
        kind: "program",
        passes: 4,
        seconds: 60,
        outside: ["external audio is allowed", "generation is on"],
      }),
    ),
    "4 listenings, one per window of 60 s. Outside the local envelope: external audio is allowed; generation is on.",
  );
});
