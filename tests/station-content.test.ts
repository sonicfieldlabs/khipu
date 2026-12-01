import assert from "node:assert/strict";
import { test } from "node:test";
import { absence, ContentStore } from "../web/src/station/content/content.ts";

test("content is requested in batches of fifty, once per ref", async () => {
  const requests: number[] = [];
  const fetchImpl = async (url: string) => {
    const refs = new URL(url, "http://station").searchParams.getAll("ref");
    requests.push(refs.length);
    return new Response(
      JSON.stringify({
        contract: "telar/station-content/v1",
        audience: "local",
        items: refs.map((raw) => ({
          ref: JSON.parse(raw),
          state: "shared",
          text: "t",
        })),
      }),
      { status: 200 },
    );
  };
  const store = new ContentStore(fetchImpl as typeof fetch);
  const refs = Array.from({ length: 120 }, (_, i) => ({
    kind: "record_summary",
    id: `akm_${i}`,
  }));
  store.want(refs);
  store.want(refs);
  await store.flush();
  await store.flush();
  await store.flush();
  assert.deepEqual(requests, [50, 50, 20]);
  assert.equal(store.get(refs[119])?.state, "shared");
});

test("a failed request is unavailable, and absences are worded by state", async () => {
  const store = new ContentStore(
    (async () =>
      new Response("{}", { status: 502 })) as unknown as typeof fetch,
  );
  store.want([{ kind: "record_summary", id: "a" }]);
  await store.flush();
  assert.equal(
    store.get({ kind: "record_summary", id: "a" })?.state,
    "unavailable",
  );
  assert.equal(
    absence({ state: "withheld" }, "Summary"),
    "Summary withheld under current policy",
  );
  assert.equal(
    absence({ state: "not_shared" }, "Summary"),
    "Summary not shared by Khipu",
  );
  assert.equal(absence(undefined, "Summary"), "Summary loading…");
});
