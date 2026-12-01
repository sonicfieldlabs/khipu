/**
 * V02: live content answers used to be cast, not checked, and copied onto the requested
 * references by position, so an answer for another record could appear as this record's summary
 * and a string in `tags` crashed the memory browser. Answers are now checked and bound to the
 * reference they name.
 */
import React from "react";
import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import {
  ContentStore,
  contentAnswers,
  refKey,
  type ContentRef,
} from "../web/src/station/content/content.ts";
import { MemoryBrowser } from "../web/src/station/panels/MemoryBrowser.tsx";
import { createState } from "../web/src/station/store/reduce.ts";

Object.assign(globalThis, { React });

const one = { kind: "record_summary", id: "akm_one" };
const two = { kind: "record_summary", id: "akm_two" };
const envelope = (items: unknown[]) => ({
  contract: "telar/station-content/v1",
  audience: "local",
  items,
});
const respond = (body: unknown) =>
  (async () => new Response(JSON.stringify(body))) as unknown as typeof fetch;

async function ask(body: unknown, refs: ContentRef[] = [one, two]) {
  const store = new ContentStore(respond(body));
  store.want(refs);
  await store.flush();
  return store;
}

test("answers are bound to the reference they name, whatever their order", async () => {
  const store = await ask(
    envelope([
      { ref: two, state: "shared", text: "second" },
      { ref: one, state: "shared", text: "first" },
    ]),
  );
  assert.equal(store.get(one)?.text, "first");
  assert.equal(store.get(two)?.text, "second");
});

test("an answer for a record that was not asked for refuses the whole response", async () => {
  const store = await ask(
    envelope([
      {
        ref: { kind: "record_summary", id: "akm_other" },
        state: "shared",
        text: "CANARY",
      },
    ]),
    [one],
  );
  assert.equal(store.get(one)?.state, "unavailable");
  assert.equal(store.get(one)?.text, undefined);
});

test("malformed answers, duplicates and bad envelopes become unavailable, never text", async () => {
  for (const body of [
    envelope([{ ref: one, state: "shared", text: "a", tags: "not-a-list" }]),
    envelope([{ ref: one, state: "shared", text: 5 }]),
    envelope([{ ref: one, state: "invented", text: "a" }]),
    envelope([
      { ref: one, state: "shared", text: "a" },
      { ref: one, state: "shared", text: "b" },
    ]),
    { items: [{ ref: one, state: "shared", text: "a" }] },
    { contract: "telar/station-content/v1", audience: "public", items: [] },
    [],
  ]) {
    const store = await ask(body, [one]);
    assert.equal(store.get(one)?.state, "unavailable", JSON.stringify(body));
    assert.equal(store.get(one)?.text, undefined);
  }
});

test("a reference Khipu did not answer is unavailable, and asked again", async () => {
  let calls = 0;
  const fetchImpl = (async () => {
    calls++;
    return new Response(
      JSON.stringify(
        envelope(
          calls === 1
            ? [{ ref: one, state: "shared", text: "only one" }]
            : [{ ref: two, state: "shared", text: "now" }],
        ),
      ),
    );
  }) as unknown as typeof fetch;
  const store = new ContentStore(fetchImpl);
  store.want([one, two]);
  await store.flush();
  assert.equal(store.get(one)?.text, "only one");
  assert.equal(store.get(two)?.state, "unavailable");
  store.want([two]);
  await store.flush();
  assert.equal(store.get(two)?.text, "now");
});

test("text and tags on an answer that is not shared are dropped", () => {
  const answers = contentAnswers(
    envelope([
      { ref: one, state: "withheld", text: "CANARY", tags: ["CANARY"] },
    ]),
    [refKey(one)],
  );
  assert.deepEqual(answers.get(refKey(one)), { state: "withheld" });
});

test("a mounted memory browser survives a malformed tags answer", async () => {
  const window = new JSDOM('<div id="root"></div>', { url: "http://station" })
    .window;
  Object.assign(globalThis, {
    window,
    document: window.document,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const state = createState();
  state.records.set("akm_one", {
    id: "akm_one",
    ordinal: 1,
    ordinalScope: "workspace",
    basis: "observed_live",
    summaryRef: one,
    visibility: "available",
  });
  const store = new ContentStore(
    respond(
      envelope([{ ref: one, state: "shared", text: "CANARY", tags: "CANARY" }]),
    ),
  );
  const root = createRoot(window.document.getElementById("root")!);
  try {
    await act(async () =>
      root.render(
        <MemoryBrowser state={state} content={store} sharing={null} />,
      ),
    );
    await act(async () => {
      await store.flush();
    });
    const text = window.document.body.textContent ?? "";
    assert.match(text, /#1/);
    assert.doesNotMatch(text, /CANARY/);
  } finally {
    await act(async () => root.unmount());
    store.invalidate(true);
    window.close();
  }
});
