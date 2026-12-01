import test from "node:test";
import assert from "node:assert/strict";
import { publicSnapshot } from "../web/src/publicHistoryData.ts";
import { visibleRoute } from "../web/src/visibility.ts";

const page = () => ({
  contract: "listeningstackweb/public-journal/v1",
  audience: "public",
  kind: "snapshot",
  epoch: "one",
  offset: 1,
  high_water_offset: 1,
  has_more: false,
  entries: [
    {
      record: {
        projection_contract: "akousmata/public-record/v1",
        akousma_id: "akm_one",
        created_at: "2026-09-19T00:00:00Z",
        source_schema_version: "1.8",
        summary: "Approved summary",
      },
    },
  ],
});

test("public History validates approved projections and refuses private fields", () => {
  assert.equal(publicSnapshot(page()).records[0].summary, "Approved summary");
  const privatePage = page();
  Object.assign(privatePage.entries[0].record, {
    local_path: "/private/audio.wav",
  });
  assert.throws(() => publicSnapshot(privatePage), /Unsupported public record/);
  assert.throws(() => publicSnapshot({ ...page(), audience: "private" }));
  assert.throws(() =>
    publicSnapshot({ ...page(), entries: Array(26).fill(page().entries[0]) }),
  );
});

test("hidden Stack panels stop polling without stopping global monitoring", () => {
  for (const path of ["/history", "/monitor", "/observatory", "/workspaces"]) {
    assert.equal(visibleRoute(path, "visible", "stack"), false);
    assert.equal(visibleRoute(path, "visible", "feed"), true);
  }
  assert.equal(visibleRoute("/stack/", "visible", "stack"), true);
  // Stack's section views are Stack (U5): the catalogue and the feed keep running there.
  assert.equal(visibleRoute("/stack/memory", "visible", "stack"), true);
  assert.equal(visibleRoute("/stack/quick-setup/", "visible", "feed"), true);
  assert.equal(visibleRoute("/stacked", "visible", "stack"), false);
  assert.equal(visibleRoute("/stack", "hidden", "stack"), false);
  assert.equal(visibleRoute("/history", "hidden", "feed"), false);
});
