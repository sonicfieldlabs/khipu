import { test } from "node:test";
import assert from "node:assert/strict";
import {
  isStackPath,
  sectionForHash,
  sectionFromPath,
  stackPath,
  stackSections,
} from "../web/src/stackSections.ts";

test("each Stack section has one path, and each path shows its section", () => {
  const slugs = stackSections.map((s) => s.slug);
  assert.equal(new Set(slugs).size, slugs.length);
  for (const { id } of stackSections)
    assert.equal(sectionFromPath(stackPath(id)), id);
  assert.equal(stackPath("listening.md"), "/stack/listening-md");
  assert.equal(stackPath("listening-run"), "/stack/quick-setup");
});

test("/stack and unknown sections show Quick Setup", () => {
  assert.equal(sectionFromPath("/stack"), "listening-run");
  assert.equal(sectionFromPath("/stack/"), "listening-run");
  assert.equal(sectionFromPath("/stack/no-such-section"), "listening-run");
  // Khipu opens at Now; Stack keeps its own paths.
  assert.ok(
    isStackPath("/stack/memory") &&
      isStackPath("/stack") &&
      !isStackPath("/") &&
      !isStackPath("/history"),
  );
});

test("an old anchor names its section's path; other anchors are left alone", () => {
  assert.equal(sectionForHash("#memory"), "/stack/memory");
  assert.equal(sectionForHash("#listening.md"), "/stack/listening-md");
  assert.equal(sectionForHash("#listening-run"), "/stack/quick-setup");
  for (const other of ["#main", "#agenda", "#observatory-field", "", "#"])
    assert.equal(sectionForHash(other), null);
});
