import assert from "node:assert/strict";
import { test } from "node:test";
import {
  CHANGE_CONTRACT,
  monitoringEvents,
  parseChangeHint,
} from "../web/src/monitoringEvents.ts";

const hint = (kind = "snapshot", cursor: string | null = "opaque_cursor") => ({
  contract: CHANGE_CONTRACT,
  kind,
  cursor,
  replay: false,
});
const wire = (value: unknown) => "data: " + JSON.stringify(value) + "\n\n";

test("change hints accept opaque invalidations and refuse extra private fields", () => {
  for (const kind of ["snapshot", "change", "gap", "heartbeat"])
    assert.equal(parseChangeHint(JSON.stringify(hint(kind))).kind, kind);
  assert.equal(
    parseChangeHint(JSON.stringify(hint("fallback", null))).cursor,
    null,
  );
  for (const value of [
    { ...hint(), payload: "PRIVATE_CANARY" },
    { ...hint(), contract: "wrong" },
    { ...hint(), cursor: "x".repeat(257) },
    { ...hint(), replay: "yes" },
    hint("unknown"),
    hint("change", null),
  ])
    assert.throws(() => parseChangeHint(JSON.stringify(value)));
});

async function consume(
  parts: string[],
  onHint: (value: any) => void = () => {},
) {
  const previous = globalThis.fetch;
  let cancelled = false;
  let options: RequestInit | undefined;
  globalThis.fetch = (async (_url, init) => {
    options = init;
    return new Response(
      new ReadableStream({
        start(controller) {
          for (const part of parts)
            controller.enqueue(new TextEncoder().encode(part));
          controller.close();
        },
        cancel() {
          cancelled = true;
        },
      }),
      { headers: { "Content-Type": "text/event-stream; charset=utf-8" } },
    );
  }) as typeof fetch;
  try {
    await monitoringEvents(null, new AbortController().signal, onHint);
  } finally {
    globalThis.fetch = previous;
  }
  return { cancelled, options };
}

test("fragmented stream parses replay and gaps without passing raw bodies", async () => {
  const frames =
    wire(hint()) +
    wire({ ...hint("change", "next_cursor"), replay: true }) +
    wire(hint("gap", "gap_cursor"));
  const received: any[] = [];
  const result = await consume(
    [frames.slice(0, 8), frames.slice(8, 47), frames.slice(47)],
    (value) => received.push(value),
  );
  assert.deepEqual(
    received.map((value) => value.kind),
    ["snapshot", "change", "gap"],
  );
  assert.equal(received[1].replay, true);
  assert.equal(result.options?.cache, "no-store");
  assert.equal(result.options?.redirect, "error");
});

test("incomplete, oversized and evidence-carrying streams fail closed", async () => {
  for (const frames of [
    [wire(hint()).slice(0, -1)],
    ["data: " + "x".repeat(1025)],
    [wire({ ...hint(), evidence: "PRIVATE_CANARY" })],
    [wire(hint("heartbeat"))],
    [wire(hint()).repeat(101)],
    ["x".repeat(65537)],
  ])
    await assert.rejects(consume(frames));
});

test("abort while reading prevents late notifications", async () => {
  const previous = globalThis.fetch;
  const abort = new AbortController();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let cancelled = false;
  let called = 0;
  globalThis.fetch = (async () =>
    new Response(
      new ReadableStream({
        start(value) {
          controller = value;
        },
        cancel() {
          cancelled = true;
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    )) as typeof fetch;
  try {
    const pending = monitoringEvents(null, abort.signal, () => called++);
    await Promise.resolve();
    const rejected = assert.rejects(pending);
    abort.abort();
    assert.throws(
      () => controller.enqueue(new TextEncoder().encode(wire(hint()))),
      /closed/,
    );
    await rejected;
    assert.equal(called, 0);
    assert.equal(cancelled, true);
  } finally {
    globalThis.fetch = previous;
  }
});

test("fallback sends no payload and returns control to polling", async () => {
  const received: any[] = [];
  await assert.rejects(
    consume([wire(hint("fallback", null))], (value) => received.push(value)),
    /polling remains active/,
  );
  assert.deepEqual(received, [hint("fallback", null)]);
});
