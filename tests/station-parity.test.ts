import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { validateTimeline } from "../web/src/station/contracts/validate.ts";
import { LiveFeed } from "../web/src/station/sources/live.ts";
import { loadTimeline } from "../web/src/station/sources/khipu.ts";
import { reduceEvents } from "../web/src/station/store/reduce.ts";

for (const name of ["swarm.synthetic", "retained.sanitized"]) {
  test(`${name}: paged Live, History and frozen package event reductions agree`, async () => {
    const raw = JSON.parse(
      readFileSync(
        `${name === "retained.sanitized" ? "tests/fixtures/station" : "docs/contracts/station/fixtures"}/timeline.${name}.json`,
        "utf8",
      ),
    );
    const timeline = validateTimeline(raw);
    const fetchImpl = async (url: string) => {
      const query = new URL(url, "http://station").searchParams;
      const after = Number(query.get("after") ?? 0);
      const page = timeline.events.slice(after, after + 7);
      const body = url.includes("/hello")
        ? {
            contract: "telar/station-hello/v1",
            server_time: "2026-09-24T00:00:00Z",
            producer: { system: "Khipu", version: "0.4.0" },
            events: timeline.events.length,
            high_water_offset: timeline.events.length,
            workspace: null,
            projector: { state: "running" },
            epoch: "one",
            settings_revision: 1,
            sharing: { audience: "local", streams: {}, content: {}, audio: {} },
          }
        : url.includes("/feed")
          ? {
              epoch: "one",
              settings_revision: 1,
              after,
              offset: after + page.length,
              high_water_offset: timeline.events.length,
              has_more: after + page.length < timeline.events.length,
              events: page,
            }
          : raw;
      return new Response(JSON.stringify(body));
    };
    const feed = new LiveFeed({
      fetchImpl,
      schedule: () => 0,
      cancel: () => {},
    });
    await feed.poll();
    assert.equal(feed.state.connection, "following");
    const history = await loadTimeline(timeline.session.key, fetchImpl);
    const frozen = validateTimeline(JSON.parse(JSON.stringify(history)));
    assert.deepEqual(
      reduceEvents(feed.state.events),
      reduceEvents(history.events),
    );
    assert.deepEqual(reduceEvents(frozen.events), reduceEvents(history.events));
  });
}
