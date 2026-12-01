import assert from "node:assert/strict";
import test from "node:test";

import { canPreviewPlan, initial } from "../web/src/khipuSettings.ts";

test("plan preview waits for a concrete source", () => {
  assert.equal(canPreviewPlan(initial), false);
  assert.equal(
    canPreviewPlan({
      ...initial,
      source: { ...initial.source, ref: "  library-item  " },
    }),
    true,
  );
});
