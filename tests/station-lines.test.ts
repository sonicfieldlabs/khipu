import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import { reduceEvents } from "../web/src/station/store/reduce.ts";
import { logLines } from "../web/src/station/text/lines.ts";

for (const name of [
  "timeline.swarm.synthetic.json",
  "timeline.run.synthetic.json",
]) {
  test(`every event kind in ${name} has its own wording`, () => {
    const lines = logLines(
      reduceEvents(
        validateTimeline(
          JSON.parse(
            readFileSync(`docs/contracts/station/fixtures/${name}`, "utf-8"),
          ),
        ).events,
      ),
    );
    assert.ok(lines.length > 0);
    for (const line of lines) {
      assert.notEqual(
        line.text,
        line.event.kind,
        `no template for ${line.event.kind}`,
      );
      assert.ok(!/undefined|NaN|\[object/.test(line.text), line.text);
    }
  });
}

test("failures are marked, and a line placed by a related clock says so", () => {
  const lines = logLines(
    reduceEvents(
      validateTimeline(
        JSON.parse(
          readFileSync(
            "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
            "utf-8",
          ),
        ),
      ).events,
    ),
  );
  assert.ok(
    lines.some(
      (line) => line.tone === "failure" && line.text.startsWith("Run failed"),
    ),
  );
  assert.ok(lines.some((line) => !line.placedByOwnClock));
  const reused = lines.find(
    (line) => line.event.kind === "listening.analysis_reused",
  );
  assert.match(reused!.text, /not independent corroboration/);
});
