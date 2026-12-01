import React from "react";
import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import {
  keptSaid,
  NowScreen,
  programLine,
  programStep,
  routeFromHash,
  RunsScreen,
  spanWindow,
} from "../web/src/remote/RemotePage";
import {
  attentionOf,
  briefInterval,
  bytesText,
  count,
  DeliveryError,
  elapsed,
  orderId,
  readBrief,
  refusedForGood,
  retryable,
  stillReceiving,
  sendArrival,
  transportText,
  type Brief,
  type BriefRun,
} from "../web/src/remote/remoteApi";

Object.assign(globalThis, { React });

const run = (changes: Partial<BriefRun> = {}): BriefRun => ({
  kind: "run",
  id: "run-1",
  status: "running",
  stage: "listening",
  waiting_for: "oida",
  started_at: "2026-11-26T10:00:00Z",
  updated_at: "2026-11-26T10:00:05Z",
  label: "field take.wav",
  source_kind: "file",
  program_id: null,
  ingress: "tailnet",
  queue_item: "lq_0123456789abcdef01234567",
  has_error: false,
  ...changes,
});

const brief = (changes: Partial<Brief> = {}): Brief => ({
  contract: "khipu/monitoring-brief/v1",
  at: "2026-11-26T10:01:00Z",
  transport: {
    mode: "running",
    admission: "running",
    active: false,
    needs_review: false,
    scheduler: "running",
    scheduler_error: false,
  },
  running: [],
  program: null,
  queue: { queued: 0, dispatching: 0, needs_review: 0, next: [] },
  arrivals: { available: true, unheard: 0, by_state: {} },
  recent: [],
  ...changes,
});

const held = (mode: string, needs_review = false) =>
  brief({
    transport: { ...brief().transport, mode, needs_review },
    queue: {
      queued: 2,
      dispatching: 0,
      needs_review: needs_review ? 1 : 0,
      next: [
        {
          id: "lq_0123456789abcdef01234567",
          status: "queued",
          kind: "program",
          label: "long take.wav",
          preset: "quiet",
          passes: 4,
          queued_at: "2026-11-26T10:00:00Z",
        },
      ],
    },
  });

test("the brief is read every 2 seconds with work and every 10 at rest", () => {
  assert.equal(briefInterval(null), 10000);
  assert.equal(briefInterval(brief()), 10000);
  assert.equal(briefInterval(brief({ running: [run()] })), 2000);
  assert.equal(briefInterval(held("running")), 2000);
  // A held queue is not work: nothing will start until the transport runs.
  assert.equal(briefInterval(held("paused")), 10000);
});

test("the page says the transport's truth, never an empty system", () => {
  assert.equal(transportText(brief()), "Free: an order starts at once");
  assert.equal(transportText(brief({ running: [run()] })), "Listening");
  assert.match(transportText(held("paused")), /orders wait in the queue/);
  assert.match(transportText(held("stopped", true)), /needs review/);
});

test("an answer in another form is an error, not a quiet Khipu", async () => {
  const original = globalThis.fetch;
  try {
    for (const body of [
      {},
      { ...brief(), running: null },
      { contract: "other" },
    ]) {
      globalThis.fetch = async () =>
        new Response(JSON.stringify(body), {
          headers: { "Content-Type": "application/json" },
        });
      await assert.rejects(readBrief(), /unknown form/);
    }
    globalThis.fetch = async () =>
      new Response(JSON.stringify(brief()), {
        headers: { "Content-Type": "application/json" },
      });
    assert.equal((await readBrief()).transport.mode, "running");
  } finally {
    globalThis.fetch = original;
  }
});

test("Now shows what runs, what waits and a held transport, with the review in Monitor", () => {
  const busy = renderToStaticMarkup(
    <NowScreen
      brief={{ ...held("paused"), running: [run()] }}
      refresh={() => {}}
      open={() => {}}
    />,
  );
  assert.match(busy, /field take\.wav/);
  assert.match(busy, /stage: listening · waiting for oida/);
  assert.match(busy, /From the queue/);
  assert.match(busy, /Stop run/);
  assert.match(busy, /Resume/);
  assert.match(busy, /2 in the queue, held by the transport/);
  assert.match(busy, /long take\.wav · 4 windows/);
  assert.doesNotMatch(busy, /Review in Monitor/);
  const review = renderToStaticMarkup(
    <NowScreen
      brief={held("stopped", true)}
      refresh={() => {}}
      open={() => {}}
    />,
  );
  assert.match(review, /href="\/monitor"/);
  assert.match(review, /<button[^>]*disabled=""[^>]*>Resume/);
  assert.match(review, /1 to review/);
  // A run that belongs to a program is stopped through its program, not alone.
  const program = renderToStaticMarkup(
    <NowScreen
      brief={brief({ running: [run({ program_id: "chain-1" })] })}
      refresh={() => {}}
      open={() => {}}
    />,
  );
  assert.doesNotMatch(program, /Stop run/);
});

test("Runs lists the latest with their state and where the order came from", () => {
  const html = renderToStaticMarkup(
    <RunsScreen
      brief={brief({
        running: [run()],
        recent: [
          run({
            id: "run-0",
            status: "complete",
            stage: null,
            label: null,
            has_error: true,
            ingress: "loopback",
          }),
        ],
      })}
      selected=""
      select={() => {}}
    />,
  );
  assert.match(html, /field take\.wav/);
  assert.match(html, /from the tailnet/);
  assert.match(html, /run-0/);
  assert.match(html, /complete/);
  assert.match(html, /with an error/);
});

test("elapsed time, retries and order ids", () => {
  const now = Date.parse("2026-11-26T10:01:15Z");
  assert.equal(elapsed("2026-11-26T10:01:10Z", now), "5 s");
  assert.equal(elapsed("2026-11-26T10:00:00Z", now), "1 min 15 s");
  assert.equal(elapsed("2026-11-26T08:00:00Z", now), "2 h 1 min");
  assert.equal(elapsed(null, now), "");
  assert.equal(bytesText(4.1 * 1024 * 1024), "4.1 MB");
  assert.equal(bytesText(2 * 1024 ** 3), "2.0 GB");
  assert.equal(count(1, "arrival"), "1 arrival");
  assert.equal(count(3, "arrival"), "3 arrivals");
  assert.equal(retryable(new DeliveryError("cut", 0)), true);
  assert.equal(retryable(new DeliveryError("busy", 503)), true);
  assert.equal(retryable(new DeliveryError("not audio", 415)), false);
  assert.equal(retryable(new Error("other")), false);
  const id = orderId("a".repeat(40));
  assert.match(id, /^[A-Za-z0-9_-]{8,80}$/);
  assert.equal(id, orderId("a".repeat(40)));
});

class FakeRequest {
  static last: FakeRequest | null = null;
  static answer: { status: number; body: string } | "error" = {
    status: 201,
    body: "{}",
  };
  headers: Record<string, string> = {};
  method = "";
  url = "";
  body: unknown = null;
  status = 0;
  responseText = "";
  responseType = "";
  timeout = -1;
  upload: { onprogress: ((event: any) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  getResponseHeader() {
    return null;
  }
  abort() {
    this.onabort?.();
  }
  send(body: unknown) {
    FakeRequest.last = this;
    this.body = body;
    queueMicrotask(() => {
      this.upload.onprogress?.({ loaded: 4, total: 4, lengthComputable: true });
      const answer = FakeRequest.answer;
      if (answer === "error") return this.onerror?.();
      this.status = answer.status;
      this.responseText = answer.body;
      this.onload?.();
    });
  }
}

test("a delivery carries its key, its declared sheet and its digest, and reports progress", async () => {
  const original = (globalThis as any).XMLHttpRequest;
  (globalThis as any).XMLHttpRequest = FakeRequest;
  try {
    const receipt = {
      id: "arr_0123456789abcdef01234567",
      state: "received",
    };
    FakeRequest.answer = { status: 201, body: JSON.stringify(receipt) };
    const progress: number[] = [];
    const file = new Blob([new Uint8Array([1, 2, 3, 4])]);
    const arrival = await sendArrival(
      file,
      { name: "take.wav", device_label: "pocket" },
      "k".repeat(32),
      {
        sha256: "a".repeat(64),
        onProgress: (sent) => progress.push(sent),
      },
    );
    assert.equal(arrival.id, receipt.id);
    const sent = FakeRequest.last!;
    assert.equal(sent.method, "POST");
    assert.equal(sent.url, "/api/owner/arrivals");
    assert.equal(sent.headers["Idempotency-Key"], "k".repeat(32));
    assert.equal(sent.headers["X-Khipu-Arrival-Sha256"], "a".repeat(64));
    const sheet = JSON.parse(
      Buffer.from(sent.headers["X-Khipu-Arrival"], "base64url").toString(
        "utf8",
      ),
    );
    assert.deepEqual(sheet, { name: "take.wav", device_label: "pocket" });
    assert.equal(sent.body, file);
    assert.deepEqual(progress, [4]);
    FakeRequest.answer = {
      status: 415,
      body: '{"detail":"This is not audio Khipu can read"}',
    };
    await assert.rejects(
      sendArrival(file, {}, "k".repeat(32)),
      (error: unknown) =>
        error instanceof DeliveryError &&
        error.status === 415 &&
        /not audio/.test(error.message),
    );
    FakeRequest.answer = "error";
    await assert.rejects(
      sendArrival(file, {}, "k".repeat(32)),
      (error: unknown) => retryable(error),
    );
  } finally {
    (globalThis as any).XMLHttpRequest = original;
  }
});

test("the attention a program listens with is read, never assumed", () => {
  const plan = {
    follow_patterns: true,
    seek_contrast: false,
    trace_recurrence: true,
    widen_field: false,
  };
  assert.deepEqual(attentionOf({ plan: { attention: plan } }), plan);
  assert.equal(attentionOf({ plan: {} }), null);
  assert.equal(
    attentionOf({ plan: { attention: { follow_patterns: true } } }),
    null,
  );
  assert.equal(attentionOf(null), null);
});

test("Now lets a live program be steered and keeps agenda and costs one tap away", () => {
  const html = renderToStaticMarkup(
    <NowScreen
      brief={brief({
        program: {
          id: "loop-1",
          status: "running",
          kind: "loop",
          name: "Night loop",
          cycle: 0,
          step: 1,
          steps: 3,
          cycles: null,
          started_at: "2026-11-26T10:00:00Z",
          updated_at: "2026-11-26T10:00:30Z",
          waiting_for: null,
        },
      })}
      refresh={() => {}}
      open={() => {}}
    />,
  );
  assert.match(html, /Night loop/);
  assert.match(html, /step 2 of 3/);
  assert.match(html, /Pause program/);
  assert.match(html, /Stop program/);
  assert.match(html, /Agenda and costs/);
});

test("only a take sent without an answer is sent again; one Khipu refused never is", () => {
  const cut = new DeliveryError("The delivery did not reach Khipu", 0);
  const busy = new DeliveryError("Source service unavailable", 503);
  const arriving = new DeliveryError(
    "This delivery is still being received",
    409,
  );
  const other = new DeliveryError(
    "This Idempotency-Key already delivered other audio",
    409,
  );
  const notAudio = new DeliveryError("This is not audio Khipu can read", 415);
  const tooLarge = new DeliveryError("An arrival holds 96 MiB at most", 413);
  assert.equal(stillReceiving(arriving), true);
  assert.equal(stillReceiving(other), false);
  for (const again of [cut, busy, arriving]) {
    assert.equal(retryable(again), true, again.message);
    assert.equal(refusedForGood(again), false, again.message);
  }
  for (const final of [other, notAudio, tooLarge]) {
    assert.equal(retryable(final), false, final.message);
    assert.equal(refusedForGood(final), true, final.message);
  }
  // A workspace that changed under the page is not Khipu refusing the take.
  assert.equal(refusedForGood(new Error("workspace changed")), false);
});

test("what the takes kept on the phone come to is said by state", () => {
  assert.equal(keptSaid({ received: 0, unsent: 0, sent: 0, refused: 0 }), "");
  const said = keptSaid({ received: 1, unsent: 2, sent: 1, refused: 1 });
  assert.match(said, /1 take sent earlier reached Khipu/);
  assert.match(said, /2 takes on this phone wait to be sent/);
  assert.match(said, /1 take sent without an answer is sent again/);
  assert.match(said, /Khipu refused 1 take; it says why/);
});

test("an order sends only the window that was chosen; the seconds stay the preset's", () => {
  assert.deepEqual(spanWindow({ mode: "first", start: 30, seconds: null }), {
    mode: "first",
  });
  assert.deepEqual(spanWindow({ mode: "at", start: 1500, seconds: null }), {
    mode: "at",
    start_seconds: 1500,
  });
  assert.deepEqual(spanWindow({ mode: "whole", start: 0, seconds: 20 }), {
    mode: "whole",
    seconds: 20,
  });
});

test("the address keeps the open run, so the back button leaves it", () => {
  assert.deepEqual(routeFromHash(""), { tab: "now", run: "" });
  assert.deepEqual(routeFromHash("#send"), { tab: "send", run: "" });
  assert.deepEqual(routeFromHash("#runs/run-7"), { tab: "runs", run: "run-7" });
  assert.deepEqual(routeFromHash("#runs/program/chain-1"), {
    tab: "runs",
    run: "program/chain-1",
  });
  // The Queue tab became the Line; its old address still opens it.
  assert.deepEqual(routeFromHash("#queue/whatever"), { tab: "line", run: "" });
  assert.deepEqual(routeFromHash("#session"), { tab: "session", run: "" });
  assert.deepEqual(routeFromHash("#elsewhere"), { tab: "now", run: "" });
});

test("Runs gathers a program's listenings under it", () => {
  const program = {
    id: "walk_chain",
    status: "running",
    kind: "chain",
    name: "long take.wav · 24 windows",
    cycle: 0,
    step: 7,
    steps: 24,
    cycles: null,
    started_at: "2026-11-26T10:00:00Z",
    updated_at: "2026-11-26T10:03:00Z",
    waiting_for: null,
  };
  const windows = [4, 5, 6].map((n) =>
    run({
      id: `chain-walk_chain-0-${n}`,
      program_id: "walk_chain",
      status: "complete",
      label: "long take.wav",
    }),
  );
  const html = renderToStaticMarkup(
    <RunsScreen
      brief={brief({
        running: [
          run({ id: "chain-walk_chain-0-7", program_id: "walk_chain" }),
        ],
        recent: [
          ...windows,
          run({
            id: "desk-run",
            status: "complete",
            label: "rain",
            program_id: null,
          }),
        ],
        programs: [program],
      })}
      selected=""
      select={() => {}}
    />,
  );
  assert.match(html, /long take\.wav · 24 windows/);
  assert.match(html, /chain · running · 7 of 24/);
  assert.match(html, /4 listenings among the latest/);
  assert.match(html, /rain/);
  assert.doesNotMatch(html, /chain-walk_chain-0-5/);
  assert.equal(
    programLine({ ...program, kind: "loop", cycle: 1, cycles: 5 }),
    "loop · running · cycle 2 of 5",
  );
  assert.equal(
    programStep("chain-walk_chain-0-6", "walk_chain"),
    "Listening 7",
  );
  assert.equal(
    programStep("chain-walk_chain-2-0", "walk_chain"),
    "Cycle 3, listening 1",
  );
  assert.equal(programStep("desk-run", "walk_chain"), "desk-run");
  // A Khipu that names no programs yet: the runs are listed as before.
  const before = renderToStaticMarkup(
    <RunsScreen
      brief={brief({ recent: windows })}
      selected=""
      select={() => {}}
    />,
  );
  assert.match(before, /long take\.wav/);
});
