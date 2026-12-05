import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ARRIVAL_BYTES,
  arrivalListenable,
  arrivalNote,
  deliveryKey,
  describeArrival,
  queuedHere,
  type Arrival,
  type DeclaredSheet,
} from "../arrivals";
import { RecordPanel, recoverTakes } from "./RecordPanel";
import { AgendaAndCosts, HearArrival, SteerProgram } from "./RemoteSteer";
import { takeSheet, type Take } from "./recorder";
import {
  endRecording,
  forgetTake,
  keepTake,
  pendingTakes,
  stateOf,
  updateTake,
  type PendingTake,
} from "./pendingTakes";
import {
  decideItem,
  describeItem,
  describePreview,
  placeOrder,
  previewOrder,
  readQueue,
  type QueueListing,
  type QueueOrder,
  type QueuePreset,
  type QueuePreview,
} from "../listeningQueue";
import { usePrivateRead } from "../usePrivateRead";
import { LineList } from "../LineList";
import { orderSummary } from "../listen";
import { Listening, useNow as useLine } from "../NowPage";
import { SessionOrderForm } from "../SessionOrderForm";
import {
  briefInterval,
  bytesText,
  count,
  decideArrival,
  writeArrivalNote,
  digestOf,
  elapsed,
  orderId,
  readArrival,
  readArrivals,
  readBrief,
  readRecord,
  readProgram,
  readRun,
  readStack,
  refusedForGood,
  sendArrival,
  stillReceiving,
  stopProgram,
  stopRun,
  transportAction,
  transportText,
  type Brief,
  type BriefProgram,
  type BriefRun,
} from "./remoteApi";

type Tab = "now" | "send" | "line" | "session" | "runs";
const TABS: [Tab, string][] = [
  ["now", "Now"],
  ["send", "Send"],
  ["line", "Line"],
  ["session", "Session"],
  ["runs", "Runs"],
];
const DEVICE_KEY = "khipu.remote.device";

const message = (error: unknown) =>
  error instanceof Error ? error.message : "Khipu did not answer";

function readDevice() {
  try {
    return localStorage.getItem(DEVICE_KEY) ?? "";
  } catch {
    return "";
  }
}

function saveDevice(value: string) {
  try {
    if (value) localStorage.setItem(DEVICE_KEY, value);
    else localStorage.removeItem(DEVICE_KEY);
  } catch {
    // The label still travels with this delivery when storage is blocked.
  }
}

/**
 * Where the page is, read from its address: `#send`, `#runs`, `#runs/<run id>` or
 * `#runs/program/<program id>`. So the back button leaves an open run, and a reload keeps it.
 */
export function routeFromHash(hash = location.hash): { tab: Tab; run: string } {
  const [given, ...rest] = hash.replace(/^#/, "").split("/");
  // The Queue tab became the Line (DESIGN.md §13.6); its old address still opens it.
  const name = given === "queue" ? "line" : given;
  const tab = TABS.some(([known]) => known === name) ? (name as Tab) : "now";
  const raw = rest.join("/");
  let run = "";
  if (tab === "runs") {
    try {
      run = decodeURIComponent(raw);
    } catch {
      run = raw;
    }
  }
  return { tab, run };
}

/** The home-screen shortcut: a manifest, an icon and a full-screen start, for this page only. */
function useRemoteHead() {
  useEffect(() => {
    const added: Element[] = [];
    const add = (tag: string, attributes: Record<string, string>) => {
      const element = document.createElement(tag);
      for (const [name, value] of Object.entries(attributes))
        element.setAttribute(name, value);
      document.head.append(element);
      added.push(element);
    };
    add("link", { rel: "manifest", href: "/remote.webmanifest" });
    add("link", { rel: "apple-touch-icon", href: "/remote-icon-180.png" });
    add("meta", { name: "apple-mobile-web-app-capable", content: "yes" });
    add("meta", { name: "mobile-web-app-capable", content: "yes" });
    add("meta", { name: "apple-mobile-web-app-title", content: "Khipu" });
    const viewport = document.querySelector<HTMLMetaElement>(
      'meta[name="viewport"]',
    );
    const before = viewport?.content;
    if (viewport)
      viewport.content =
        "width=device-width, initial-scale=1, viewport-fit=cover";
    const title = document.title;
    document.title = "Khipu Remote";
    return () => {
      for (const element of added) element.remove();
      if (viewport && before !== undefined) viewport.content = before;
      document.title = title;
    };
  }, []);
}

/** A clock for elapsed times, ticking only while something runs and the page is visible. */
function useNow(active: boolean) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!active) return;
    const tick = () => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        setNow(Date.now());
    };
    const timer = setInterval(tick, 1000);
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", tick);
    return () => {
      clearInterval(timer);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", tick);
    };
  }, [active]);
  return now;
}

/** Leaf component that isolates 1-second elapsed-time ticks from the surrounding mobile view. */
function LiveRunLine({ run, live }: { run: BriefRun; live: boolean }) {
  const now = useNow(live && Boolean(run.started_at));
  return <>{runLine(run, now)}</>;
}

function LiveProgramLine({
  program,
}: {
  program: NonNullable<Brief["program"]>;
}) {
  const now = useNow(Boolean(program.started_at));
  return (
    <>
      {[
        program.status,
        program.steps
          ? `step ${(program.step ?? 0) + 1} of ${program.steps}`
          : "",
        program.cycles ? `cycle ${(program.cycle ?? 0) + 1}` : "",
        program.waiting_for ? `waiting for ${program.waiting_for}` : "",
        elapsed(program.started_at, now),
      ]
        .filter(Boolean)
        .join(" · ")}
    </>
  );
}

/** A button that asks once more before it acts: a slip of the finger is the phone's real risk. */
function Confirmed({
  label,
  confirm,
  onConfirm,
  disabled,
  tone,
}: {
  label: string;
  confirm: string;
  onConfirm: () => void;
  disabled?: boolean;
  tone?: "bad";
}) {
  const [asking, setAsking] = useState(false);
  useEffect(() => {
    if (!asking) return;
    const timer = setTimeout(() => setAsking(false), 6000);
    return () => clearTimeout(timer);
  }, [asking]);
  return asking ? (
    <span className="remote-confirm">
      <button
        type="button"
        className="remote-button"
        data-tone={tone}
        disabled={disabled}
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        {confirm}
      </button>
      <button
        type="button"
        className="remote-button"
        data-kind="quiet"
        onClick={() => setAsking(false)}
      >
        Keep
      </button>
    </span>
  ) : (
    <button
      type="button"
      className="remote-button"
      data-tone={tone}
      disabled={disabled}
      onClick={() => setAsking(true)}
    >
      {label}
    </button>
  );
}

function Notice({ children, tone }: { children: ReactNode; tone?: string }) {
  return (
    <p className="remote-notice" data-tone={tone} role="status">
      {children}
    </p>
  );
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (work: () => Promise<unknown>, after?: () => void) => {
    setBusy(true);
    setError("");
    try {
      await work();
      after?.();
    } catch (failure) {
      setError(message(failure));
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

function runLine(run: BriefRun, now: number) {
  return [
    run.stage ? `stage: ${run.stage}` : run.status,
    run.waiting_for ? `waiting for ${run.waiting_for}` : "",
    run.started_at ? elapsed(run.started_at, now) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** What the takes kept on this phone come to, in a sentence; empty when there are none. */
export function keptSaid(kept: KeptCount): string {
  return [
    kept.received
      ? `${count(kept.received, "take")} sent earlier reached Khipu.`
      : "",
    kept.unsent
      ? `${count(kept.unsent, "take")} on this phone ${kept.unsent === 1 ? "waits" : "wait"} to be sent.`
      : "",
    kept.sent
      ? `${count(kept.sent, "take")} sent without an answer ${kept.sent === 1 ? "is" : "are"} sent again when the page opens.`
      : "",
    kept.refused
      ? `Khipu refused ${count(kept.refused, "take")}; ${kept.refused === 1 ? "it says" : "they say"} why.`
      : "",
  ]
    .filter(Boolean)
    .join(" ");
}

export function NowScreen({
  brief,
  refresh,
  open,
  kept = null,
}: {
  brief: Brief;
  refresh: () => void;
  open: (tab: Tab, run?: string) => void;
  /** Takes this phone kept, and what the resend on opening did with them. */
  kept?: KeptCount | null;
}) {
  const action = useAction();
  const live = brief.running.length > 0 || brief.program !== null;
  const mode = brief.transport.mode;
  const held = mode !== "running";
  const tone =
    brief.transport.needs_review || brief.transport.scheduler_error
      ? "bad"
      : held
        ? "warn"
        : "ok";
  return (
    <section aria-labelledby="remote-now" className="remote-screen">
      <h1 id="remote-now" className="remote-title">
        Now
      </h1>
      <p className="remote-state" data-tone={tone}>
        <span className="remote-dot" aria-hidden="true" />
        {transportText(brief)}
      </p>
      {kept && keptSaid(kept) && (
        <Notice tone={kept.sent || kept.refused ? "bad" : undefined}>
          {keptSaid(kept)}
          {kept.unsent || kept.sent || kept.refused ? " Open Send." : ""}
        </Notice>
      )}
      {brief.transport.needs_review && (
        <a className="remote-button" href="/monitor">
          Review in Monitor
        </a>
      )}
      {brief.running.map((run) => (
        <article key={run.id} className="remote-card">
          <h2 className="remote-card-title">{run.label || run.id}</h2>
          <p className="remote-line">
            <LiveRunLine run={run} live />
          </p>
          {run.queue_item && <p className="remote-meta">From the queue</p>}
          <div className="remote-actions">
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              onClick={() => open("runs", run.id)}
            >
              Open
            </button>
            {!run.program_id && (
              <Confirmed
                label="Stop run"
                confirm="Stop this run"
                tone="bad"
                disabled={action.busy || run.status === "stopping"}
                onConfirm={() =>
                  void action.run(() => stopRun(run.id), refresh)
                }
              />
            )}
          </div>
        </article>
      ))}
      {brief.program && (
        <article className="remote-card">
          <h2 className="remote-card-title">
            {brief.program.name || brief.program.kind || "Program"}
          </h2>
          <p className="remote-line">
            <LiveProgramLine program={brief.program} />
          </p>
          <div className="remote-actions">
            <Confirmed
              label="Stop program"
              confirm="Stop this program"
              tone="bad"
              disabled={action.busy}
              onConfirm={() =>
                void action.run(() => stopProgram(brief.program!.id), refresh)
              }
            />
          </div>
          <SteerProgram
            key={brief.program.id}
            program={brief.program}
            refresh={refresh}
          />
        </article>
      )}
      {!live && <p className="remote-line">Nothing is listening now.</p>}
      <h2 className="remote-subtitle">Transport</h2>
      <div className="remote-actions">
        {mode === "running" ? (
          <button
            type="button"
            className="remote-button"
            disabled={action.busy}
            onClick={() =>
              void action.run(() => transportAction("pause"), refresh)
            }
          >
            Pause
          </button>
        ) : (
          <button
            type="button"
            className="remote-button"
            disabled={action.busy || brief.transport.needs_review}
            onClick={() =>
              void action.run(() => transportAction("resume"), refresh)
            }
          >
            Resume
          </button>
        )}
        {mode !== "stopped" && (
          <Confirmed
            label="Stop transport"
            confirm="Stop admission"
            tone="bad"
            disabled={action.busy}
            onConfirm={() =>
              void action.run(() => transportAction("stop"), refresh)
            }
          />
        )}
      </div>
      {action.error && <Notice tone="bad">{action.error}</Notice>}
      <h2 className="remote-subtitle">Waiting</h2>
      <p className="remote-line">
        {brief.queue.queued
          ? `${brief.queue.queued} in the queue${held ? ", held by the transport" : ""}`
          : "The queue is empty"}
        {brief.queue.needs_review
          ? ` · ${brief.queue.needs_review} to review`
          : ""}
        {brief.arrivals.available && brief.arrivals.unheard
          ? ` · ${count(brief.arrivals.unheard, "arrival")} not heard`
          : ""}
      </p>
      {brief.queue.next.length > 0 && (
        <ol className="remote-list">
          {brief.queue.next.map((item) => (
            <li key={item.id}>
              {item.label || item.preset || item.kind}
              {item.passes && item.passes > 1
                ? ` · ${item.passes} windows`
                : ""}
            </li>
          ))}
        </ol>
      )}
      <div className="remote-actions">
        <button
          type="button"
          className="remote-button"
          data-kind="quiet"
          onClick={() => open("line")}
        >
          Queue and arrivals
        </button>
      </div>
      <AgendaAndCosts />
    </section>
  );
}

/**
 * Which part of the sound is heard. `seconds` empty keeps the preset's own, as the desk does: a
 * program keeps each step's window unless it is changed here.
 */
type Span = {
  mode: "first" | "at" | "whole";
  start: number;
  seconds: number | null;
};

/** The order's window, sending only what was chosen. */
export function spanWindow(span: Span): NonNullable<QueueOrder["window"]> {
  return {
    mode: span.mode,
    ...(span.mode === "at" ? { start_seconds: span.start } : {}),
    ...(span.seconds ? { seconds: span.seconds } : {}),
  };
}

const wholeNumber = (raw: string, low: number, high: number) => {
  if (!raw.trim()) return null;
  const value = Math.round(Number(raw));
  return Number.isFinite(value) ? Math.min(high, Math.max(low, value)) : null;
};

/** Order a listening of an arrival: always queued; the transport starts it when Khipu is free. */
function OrderControls({
  presets,
  arrival,
  device,
  onPlaced,
  label = "Listen",
}: {
  presets: QueuePreset[];
  arrival: Arrival;
  device: string;
  onPlaced: (text: string) => void;
  label?: string;
}) {
  const runs = presets.filter((preset) => preset.kind === "run");
  const [preset, setPreset] = useState(runs[0]?.id ?? presets[0]?.id ?? "");
  const [span, setSpan] = useState<Span>({
    mode: "first",
    start: 0,
    seconds: null,
  });
  const last = Math.max(0, Math.floor(arrival.measured.duration_seconds) - 1);
  const [preview, setPreview] = useState<QueuePreview | null>(null);
  const [pending, setPending] = useState<QueueOrder | null>(null);
  const action = useAction();
  const chosen = presets.find((item) => item.id === preset);
  // One request id per choice: pressing again after a lost answer finds the order it made.
  const request = useRef(orderId(deliveryKey()));
  const change = () => {
    request.current = orderId(deliveryKey());
    setPreview(null);
    setPending(null);
  };
  const order = (): QueueOrder => ({
    preset,
    arrival_id: arrival.id,
    request_id: request.current,
    window: spanWindow(span),
    ...(device ? { device_label: device } : {}),
  });
  const placedNow = (text: string) => {
    change();
    onPlaced(text);
  };
  if (!presets.length)
    return <Notice>Save a preset at the desk to listen from here.</Notice>;
  return (
    <div className="remote-order">
      <label className="remote-field">
        <span>Preset</span>
        <select
          value={preset}
          onChange={(event) => {
            setPreset(event.target.value);
            change();
          }}
        >
          {presets.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
              {item.kind === "program" ? " (program)" : ""}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="remote-field">
        <legend>What to hear</legend>
        <label className="remote-choice">
          <input
            type="radio"
            name={`window-${arrival.id}`}
            checked={span.mode === "first"}
            onChange={() => {
              setSpan({ ...span, mode: "first" });
              change();
            }}
          />
          The first seconds
        </label>
        <label className="remote-choice">
          <input
            type="radio"
            name={`window-${arrival.id}`}
            checked={span.mode === "at"}
            onChange={() => {
              setSpan({ ...span, mode: "at" });
              change();
            }}
          />
          From a chosen second
        </label>
        <label className="remote-choice">
          <input
            type="radio"
            name={`window-${arrival.id}`}
            checked={span.mode === "whole"}
            disabled={chosen?.kind === "program"}
            onChange={() => {
              setSpan({ ...span, mode: "whole" });
              change();
            }}
          />
          The whole sound, window by window
        </label>
        {span.mode === "at" && (
          <label className="remote-field remote-inline">
            <span>From second</span>
            <input
              type="number"
              inputMode="numeric"
              min={0}
              max={last}
              value={span.start}
              onChange={(event) => {
                setSpan({
                  ...span,
                  start: wholeNumber(event.target.value, 0, last) ?? 0,
                });
                change();
              }}
            />
          </label>
        )}
        <label className="remote-field remote-inline">
          <span>
            {span.mode === "whole" ? "Seconds per window" : "Seconds"}
          </span>
          <input
            type="number"
            inputMode="numeric"
            min={1}
            max={60}
            placeholder="the preset's"
            value={span.seconds ?? ""}
            onChange={(event) => {
              setSpan({
                ...span,
                seconds: wholeNumber(event.target.value, 1, 60),
              });
              change();
            }}
          />
        </label>
        <p className="remote-meta">
          The sound lasts {arrival.measured.duration_seconds.toFixed(1)} s. Left
          empty, the seconds are the preset's own, at most 60 a listening.
        </p>
      </fieldset>
      {preview && pending && (
        <div className="remote-preview" role="status">
          <p>{describePreview(preview)}</p>
          <div className="remote-actions">
            <button
              type="button"
              className="remote-button"
              data-tone={preview.outside.length ? "bad" : undefined}
              disabled={action.busy}
              onClick={() =>
                void action.run(async () => {
                  const item = await placeOrder({
                    ...pending,
                    confirm_outside: preview.outside.length > 0,
                  });
                  placedNow(describeItem(item));
                })
              }
            >
              {preview.outside.length ? "Confirm and queue" : "Queue it"}
            </button>
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              onClick={change}
            >
              Not now
            </button>
          </div>
        </div>
      )}
      {!pending && (
        <div className="remote-actions">
          <button
            type="button"
            className="remote-button"
            data-kind="primary"
            disabled={action.busy || !preset}
            onClick={() =>
              void action.run(async () => {
                const asked = order();
                const looked = await previewOrder(asked);
                // Said before anything is queued: how many passes, and what leaves the envelope.
                if (looked.outside.length || (looked.passes ?? 1) > 1) {
                  setPreview(looked);
                  setPending(asked);
                  return;
                }
                placedNow(describeItem(await placeOrder(asked)));
              })
            }
          >
            {action.busy ? "Ordering…" : label}
          </button>
        </div>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
    </div>
  );
}

type Delivery =
  | { step: "idle" }
  | { step: "checking" }
  | { step: "sending"; sent: number; total: number }
  | { step: "failed"; error: string; again: boolean }
  | { step: "received"; arrival: Arrival; replayed: boolean };

/** One sound to deliver: a chosen file or a recorded take, with the key it is sent under. */
type Item = {
  blob: Blob;
  name: string;
  key: string;
  sha256: string | null;
  sheet: DeclaredSheet;
  /** Kept on this phone until Khipu confirms the receipt. */
  kept: boolean;
  seconds: number;
  created_at: string;
};

/** What the resend found: how many reached Khipu, and what is still on this phone. */
export type KeptCount = {
  received: number;
  unsent: number;
  sent: number;
  refused: number;
};

/**
 * Send again the takes the operator sent and whose receipt did not arrive, each with its first
 * key, so nothing is received twice. A take never sent waits for the operator, and one Khipu
 * refused is never sent again. One pass at a time.
 */
let sending: Promise<KeptCount> | null = null;
export function sendKept(): Promise<KeptCount> {
  sending ??= (async () => {
    let received = 0;
    for (const take of await pendingTakes()) {
      if (stateOf(take) !== "sent") continue;
      try {
        await sendArrival(take.blob, take.sheet, take.key, {
          sha256: take.sha256,
        });
        await forgetTake(take.key);
        received++;
      } catch (error) {
        if (refusedForGood(error))
          await updateTake(take.key, {
            state: "refused",
            error: message(error),
          });
        // Anything else: it stays sent, and is sent again the next time.
      }
    }
    const left = await pendingTakes();
    const counts: KeptCount = {
      received,
      unsent: left.filter((take) => stateOf(take) === "unsent").length,
      sent: left.filter((take) => stateOf(take) === "sent").length,
      refused: left.filter((take) => stateOf(take) === "refused").length,
    };
    if (received || left.length)
      window.dispatchEvent(new CustomEvent("khipu-remote-kept"));
    return counts;
  })().finally(() => {
    sending = null;
  });
  return sending;
}

/** How a kept take stands, in a line. */
function keptLine(take: PendingTake): string {
  const size = bytesText(take.blob.size);
  switch (stateOf(take)) {
    case "sent":
      return `${size} · sent, Khipu's receipt has not arrived; it is sent again when this page opens`;
    case "refused":
      return `${size} · Khipu refused it: ${take.error ?? "no reason given"}`;
    default:
      return `${size} · ${take.recovered ? "recovered after the page closed, " : ""}not sent yet`;
  }
}

function SendScreen({
  presets,
  presetsError,
  open,
  onActivity,
}: {
  presets: QueuePreset[] | null;
  presetsError: string;
  open: (tab: Tab) => void;
  /** What Send is doing, for the tab bar while another screen is shown. */
  onActivity?: (text: string) => void;
}) {
  const [source, setSource] = useState<"record" | "file">("record");
  const [item, setItem] = useState<Item | null>(null);
  const [device, setDevice] = useState(readDevice);
  const [note, setNote] = useState("");
  const [delivery, setDelivery] = useState<Delivery>({ step: "idle" });
  const [placed, setPlaced] = useState("");
  const [kept, setKept] = useState<PendingTake[]>([]);
  const [keepFailed, setKeepFailed] = useState(false);
  const [recovered, setRecovered] = useState(0);
  const [recording, setRecording] = useState(false);
  const controller = useRef<AbortController | null>(null);
  // A take sent and not answered may be received by the resend that runs when the page is
  // shown again: its receipt is asked for with the same key, which never receives it twice.
  const shown = useRef<{ item: Item | null; step: Delivery["step"] }>({
    item: null,
    step: "idle",
  });
  shown.current = { item, step: delivery.step };
  const sendRef = useRef<() => Promise<void>>(async () => {});
  const reread = () =>
    void pendingTakes().then((list) => {
      setKept(list);
      const { item: current, step } = shown.current;
      if (
        current?.kept &&
        step === "failed" &&
        !list.some((take) => take.key === current.key)
      )
        void sendRef.current();
    });
  useEffect(() => {
    // A take whose page was closed while it was recorded comes back from its kept parts.
    void recoverTakes().then((count) => {
      if (count) setRecovered(count);
      reread();
    });
    window.addEventListener("khipu-remote-kept", reread);
    return () => {
      window.removeEventListener("khipu-remote-kept", reread);
      controller.current?.abort();
    };
  }, []);
  useEffect(() => {
    onActivity?.(
      delivery.step === "sending"
        ? `${Math.floor((100 * delivery.sent) / Math.max(1, delivery.total))}%`
        : delivery.step === "checking"
          ? "…"
          : recording
            ? "rec"
            : "",
    );
  }, [delivery, recording]);
  const reset = (next: Item | null) => {
    controller.current?.abort();
    setItem(next);
    setPlaced("");
    setDelivery(
      next && next.blob.size > ARRIVAL_BYTES
        ? {
            step: "failed",
            error: "An arrival holds 96 MiB at most.",
            again: false,
          }
        : { step: "idle" },
    );
  };
  const choose = (file: File | null) =>
    reset(
      file && {
        blob: file,
        name: file.name,
        key: deliveryKey(),
        sha256: null,
        kept: false,
        seconds: 0,
        created_at: new Date().toISOString(),
        sheet: {
          name: file.name,
          // When the file was last modified, said as that: a copied or exported file was
          // not captured then.
          ...(file.lastModified
            ? { file_modified_at: new Date(file.lastModified).toISOString() }
            : {}),
        },
      },
    );
  const recorded = async (take: Take) => {
    const label = device.trim();
    saveDevice(label);
    const next: Item = {
      blob: take.blob,
      name: take.name,
      key: take.key ?? deliveryKey(),
      sha256: null,
      sheet: takeSheet(take, label, ""),
      kept: false,
      seconds: take.seconds,
      created_at: take.started_at,
    };
    // Kept on the phone before anything else: a take is never only in memory. It is not sent
    // until the operator sends it, with the note they write for it.
    next.kept = await keepTake({
      key: next.key,
      blob: next.blob,
      sheet: next.sheet,
      sha256: null,
      seconds: next.seconds,
      created_at: next.created_at,
      state: "unsent",
    });
    if (next.kept) await endRecording(next.key);
    setKeepFailed(!next.kept);
    reset(next);
    reread();
  };
  const resume = (take: PendingTake) => {
    reset({
      blob: take.blob,
      name: take.sheet.name ?? "Take",
      key: take.key,
      sha256: take.sha256,
      sheet: take.sheet,
      kept: true,
      seconds: take.seconds,
      created_at: take.created_at,
    });
    // The note it was sent with, when it was: sending again carries the same words. A take
    // never sent has none, and what is already written for it stays.
    if (take.sheet.note) setNote(take.sheet.note);
  };
  const send = async () => {
    if (!item) return;
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    const label = device.trim();
    saveDevice(label);
    const { note: _earlier, ...rest } = item.sheet;
    const sheet: DeclaredSheet = {
      ...rest,
      ...(label ? { device_label: label } : {}),
      ...(note.trim() ? { note: note.trim() } : {}),
    };
    try {
      setDelivery({ step: "checking" });
      const sha256 = item.sha256 ?? (await digestOf(item.blob));
      if (current.signal.aborted) return;
      if (item.sha256 === null) setItem({ ...item, sha256 });
      // Marked sent before the bytes go: if the answer never arrives, opening the page again
      // sends it once more with the same key and the same sheet.
      if (item.kept)
        await updateTake(item.key, {
          sheet,
          sha256,
          state: "sent",
          error: undefined,
        });
      if (current.signal.aborted) return;
      setDelivery({ step: "sending", sent: 0, total: item.blob.size });
      const arrival = await sendArrival(item.blob, sheet, item.key, {
        sha256,
        signal: current.signal,
        onProgress: (sent, total) =>
          setDelivery({ step: "sending", sent, total }),
      });
      if (item.kept) await forgetTake(item.key);
      reread();
      setDelivery({
        step: "received",
        arrival,
        replayed: Boolean(
          (arrival as any).replayed || (arrival as any).already_held,
        ),
      });
    } catch (error) {
      if (current.signal.aborted) return;
      const final = refusedForGood(error);
      if (final && item.kept) {
        await updateTake(item.key, { state: "refused", error: message(error) });
        reread();
      }
      setDelivery({
        step: "failed",
        error: stillReceiving(error)
          ? "Khipu is still receiving this take from a delivery that was cut; send again in half a minute"
          : message(error),
        again: !final,
      });
    }
  };
  sendRef.current = send;
  const received = delivery.step === "received" ? delivery.arrival : null;
  const moving = delivery.step === "checking" || delivery.step === "sending";
  return (
    <section aria-labelledby="remote-send" className="remote-screen">
      <h1 id="remote-send" className="remote-title">
        Send
      </h1>
      {recovered > 0 && (
        <Notice>
          {count(recovered, "take")} recorded when this page was closed{" "}
          {recovered === 1 ? "was" : "were"} recovered from what the phone kept
          every ten seconds. The last seconds before it closed are not in it.
        </Notice>
      )}
      {kept.length > 0 && (
        <div className="remote-card">
          <h2 className="remote-card-title">
            {count(kept.length, "take")} kept on this phone
          </h2>
          <ul className="remote-list">
            {kept.map((take) => (
              <li key={take.key}>
                <p className="remote-line">{take.sheet.name ?? "Take"}</p>
                <p className="remote-meta">{keptLine(take)}</p>
                <div className="remote-actions">
                  {stateOf(take) !== "refused" && (
                    <button
                      type="button"
                      className="remote-button"
                      disabled={moving || item?.key === take.key}
                      onClick={() => resume(take)}
                    >
                      {item?.key === take.key ? "Chosen" : "Choose"}
                    </button>
                  )}
                  <Confirmed
                    label="Discard"
                    confirm="Discard this take"
                    tone="bad"
                    disabled={moving}
                    onConfirm={() =>
                      void forgetTake(take.key).then(() => {
                        if (item?.key === take.key) reset(null);
                        reread();
                      })
                    }
                  />
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="remote-segments" role="group" aria-label="What to send">
        {(
          [
            ["record", "Record"],
            ["file", "Choose a file"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            className="remote-segment"
            aria-pressed={source === value}
            disabled={moving || recording}
            onClick={() => setSource(value)}
          >
            {label}
          </button>
        ))}
      </div>
      {source === "record" ? (
        <RecordPanel
          onTake={(take) => void recorded(take)}
          disabled={moving}
          onRecording={setRecording}
        />
      ) : (
        <>
          <label className="remote-field">
            <span>Sound file</span>
            <input
              type="file"
              disabled={moving || recording}
              accept="audio/*,.wav,.flac,.mp3,.m4a,.aac,.aiff,.caf,.ogg,.webm"
              onChange={(event) => choose(event.target.files?.[0] ?? null)}
            />
          </label>
          <p className="remote-meta">
            A voice memo: in Voice Memos, share it and save it to Files, then
            choose it here.
          </p>
        </>
      )}
      {keepFailed && (
        <Notice tone="bad">
          This phone could not keep the take: it lives only while this page is
          open. Send it now.
        </Notice>
      )}
      {item && (
        <p className="remote-meta">
          To send: {item.name} · {bytesText(item.blob.size)}
          {item.kept ? " · kept on this phone until Khipu receives it" : ""}
        </p>
      )}
      <label className="remote-field">
        <span>This device</span>
        <input
          type="text"
          maxLength={80}
          autoComplete="off"
          placeholder="A name you give this phone"
          value={device}
          onChange={(event) => setDevice(event.target.value)}
        />
      </label>
      <label className="remote-field">
        <span>Note (kept with the arrival)</span>
        <textarea
          rows={3}
          maxLength={1000}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </label>
      <p className="remote-meta">
        Khipu keeps the name, this device's label, the note and the microphone's
        treatment as declared by the phone, never as measured. The note can be
        corrected in Queue until its first listening.
      </p>
      {!received && (
        <div className="remote-actions">
          <button
            type="button"
            className="remote-button"
            data-kind="primary"
            disabled={
              !item || moving || (delivery.step === "failed" && !delivery.again)
            }
            onClick={() => void send()}
          >
            {delivery.step === "failed" && delivery.again
              ? "Send again"
              : "Send to Khipu"}
          </button>
          {delivery.step === "sending" && (
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              onClick={() => {
                // Cancelled by the operator: it waits, unsent, and nothing sends it by itself.
                if (item?.kept)
                  void updateTake(item.key, { state: "unsent" }).then(reread);
                controller.current?.abort();
                setDelivery({ step: "idle" });
              }}
            >
              Cancel
            </button>
          )}
        </div>
      )}
      {delivery.step === "checking" && <Notice>Reading the sound…</Notice>}
      {delivery.step === "sending" && (
        <div className="remote-progress">
          <progress max={delivery.total || 1} value={delivery.sent} />
          <span role="status">
            Sending {bytesText(delivery.sent)} of {bytesText(delivery.total)}.
            Other screens can be opened meanwhile.
          </span>
        </div>
      )}
      {delivery.step === "failed" && (
        <Notice tone="bad">
          {delivery.error}
          {delivery.again
            ? ". Sending again uses the same key, so nothing is received twice."
            : ". Khipu will not take it as it is."}
          {item?.kept
            ? delivery.again
              ? " The take stays on this phone until Khipu receives it."
              : " It stays on this phone until you discard it."
            : ""}
        </Notice>
      )}
      {received && (
        <>
          <Notice>
            {delivery.step === "received" && delivery.replayed
              ? "Khipu already held this sound: "
              : "Received: "}
            {describeArrival(received)}
          </Notice>
          {placed ? (
            <>
              <Notice>Queued: {placed}</Notice>
              <div className="remote-actions">
                <button
                  type="button"
                  className="remote-button"
                  onClick={() => open("now")}
                >
                  See it in Now
                </button>
                <button
                  type="button"
                  className="remote-button"
                  data-kind="quiet"
                  onClick={() => {
                    setNote("");
                    reset(null);
                  }}
                >
                  Send another
                </button>
              </div>
            </>
          ) : presets === null ? (
            <Notice tone={presetsError ? "bad" : undefined}>
              {presetsError || "Reading the presets…"}
            </Notice>
          ) : (
            <OrderControls
              presets={presets}
              arrival={received}
              device={device.trim()}
              onPlaced={setPlaced}
            />
          )}
        </>
      )}
    </section>
  );
}

/** The whole line, with "Next" and "Remove" (DESIGN.md §13.6). */
function RemoteLine({ onCount }: { onCount?: (count: number) => void }) {
  const { line, error, refresh } = useLine(5000);
  useEffect(() => {
    if (line) onCount?.(line.waiting.length + line.yielded.length);
  }, [line, onCount]);
  if (error) return <Notice tone="bad">{error}</Notice>;
  if (!line) return <Notice>Reading the line…</Notice>;
  return <LineList line={line} onChanged={refresh} />;
}

/** On Now: what is heard, the session's sources, and "Skip this audio". */
function RemoteListening({ onCount }: { onCount?: (count: number) => void }) {
  const { line, session, refresh } = useLine(5000);
  useEffect(() => {
    if (line) onCount?.(line.waiting.length + line.yielded.length);
  }, [line, onCount]);
  if (!line) return null;
  return (
    <section className="remote-card" aria-label="Heard now">
      <h2 className="micro-label">Heard now</h2>
      <Listening
        line={line}
        session={session}
        onChanged={refresh}
        sessionsHref="#session"
      />
      {session && (
        <p className="remote-meta">{orderSummary(session.order)[0][1]}</p>
      )}
    </section>
  );
}

function QueueScreen({
  queue,
  queueError,
  refreshQueue,
  onLineCount,
}: {
  queue: QueueListing | null;
  queueError: string;
  refreshQueue: () => void;
  onLineCount?: (count: number) => void;
}) {
  const action = useAction();
  const arrivals = usePrivateRead({
    key: "remote-arrivals",
    load: readArrivals,
    interval: 10000,
  });
  const [opened, setOpened] = useState("");
  const [noted, setNoted] = useState("");
  const [placed, setPlaced] = useState("");
  const refresh = () => {
    refreshQueue();
    arrivals.refresh();
  };
  return (
    <section aria-labelledby="remote-queue" className="remote-screen">
      <h1 id="remote-queue" className="remote-title">
        Line
      </h1>
      <RemoteLine onCount={onLineCount} />
      <h2 className="micro-label">Put a sound in the line</h2>
      {queueError && <Notice tone="bad">{queueError}</Notice>}
      {!queue && !queueError && <Notice>Reading the queue…</Notice>}
      {queue && (
        <>
          <p className="remote-line">
            {queue.items.length
              ? `${queue.items.length} waiting · transport ${queue.transport}`
              : `Nothing waits · transport ${queue.transport}`}
          </p>
          <ol className="remote-list">
            {queue.items.map((item, index) => (
              <li key={item.id} className="remote-card">
                <p className="remote-line">{describeItem(item)}</p>
                {item.deferred && (
                  <p className="remote-meta">
                    Waiting for Khipu: {item.deferred}
                  </p>
                )}
                {item.status === "queued" && (
                  <div className="remote-actions">
                    {index > 0 && (
                      <button
                        type="button"
                        className="remote-button"
                        data-kind="quiet"
                        disabled={action.busy}
                        onClick={() =>
                          void action.run(
                            () => decideItem(item.id, "first"),
                            refresh,
                          )
                        }
                      >
                        Put first
                      </button>
                    )}
                    <Confirmed
                      label="Cancel"
                      confirm="Cancel this order"
                      tone="bad"
                      disabled={action.busy}
                      onConfirm={() =>
                        void action.run(
                          () => decideItem(item.id, "cancel"),
                          refresh,
                        )
                      }
                    />
                  </div>
                )}
              </li>
            ))}
          </ol>
          {queue.settled.length > 0 && (
            <details className="remote-details">
              <summary>Last settled ({queue.settled.length})</summary>
              <ul className="remote-list">
                {queue.settled.slice(0, 8).map((item) => (
                  <li key={item.id}>
                    {describeItem(item)}
                    {item.error ? ` · ${item.error}` : ""}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
      {placed && <Notice>Queued: {placed}</Notice>}
      <h2 className="remote-subtitle">Arrivals</h2>
      {arrivals.error && <Notice tone="bad">{arrivals.error.message}</Notice>}
      {!arrivals.value && !arrivals.error && <Notice>Reading arrivals…</Notice>}
      {arrivals.value && (
        <>
          <p className="remote-meta">
            {bytesText(arrivals.value.store.bytes_used)} of{" "}
            {bytesText(arrivals.value.store.bytes_limit)} held
          </p>
          <ul className="remote-list">
            {arrivals.value.arrivals.map((arrival) => (
              <li key={arrival.id} className="remote-card">
                <h3 className="remote-card-title">{arrival.name}</h3>
                <p className="remote-line">{describeArrival(arrival)}</p>
                <div className="remote-actions">
                  {arrivalListenable(arrival) && !queuedHere(arrival) && (
                    <button
                      type="button"
                      className="remote-button"
                      data-kind="quiet"
                      aria-expanded={opened === arrival.id}
                      onClick={() => {
                        setPlaced("");
                        setOpened(opened === arrival.id ? "" : arrival.id);
                      }}
                    >
                      {arrival.state === "received" ? "Listen" : "Listen again"}
                    </button>
                  )}
                  {!["dismissed", "expired"].includes(arrival.state) && (
                    <button
                      type="button"
                      className="remote-button"
                      data-kind="quiet"
                      aria-expanded={noted === arrival.id}
                      onClick={() =>
                        setNoted(noted === arrival.id ? "" : arrival.id)
                      }
                    >
                      Note
                    </button>
                  )}
                  {arrival.state === "dismissed"
                    ? arrival.bytes === "present" && (
                        <button
                          type="button"
                          className="remote-button"
                          disabled={action.busy}
                          onClick={() =>
                            void action.run(
                              () => decideArrival(arrival.id, "restore"),
                              refresh,
                            )
                          }
                        >
                          Restore
                        </button>
                      )
                    : !["queued", "listening", "expired"].includes(
                        arrival.state,
                      ) && (
                        <Confirmed
                          label="Dismiss"
                          confirm="Dismiss this arrival"
                          tone="bad"
                          disabled={action.busy}
                          onConfirm={() =>
                            void action.run(
                              () => decideArrival(arrival.id, "dismiss"),
                              refresh,
                            )
                          }
                        />
                      )}
                </div>
                {arrival.state === "dismissed" && arrival.restorable_until && (
                  <p className="remote-meta">
                    Its bytes go at{" "}
                    {new Date(arrival.restorable_until).toLocaleTimeString()}
                  </p>
                )}
                {arrival.state !== "dismissed" &&
                  arrival.bytes === "present" &&
                  arrival.kept === "until_removed" && (
                    <p className="remote-meta">
                      Its bytes are kept until you remove it.
                    </p>
                  )}
                {arrival.state !== "dismissed" &&
                  arrival.bytes === "present" &&
                  arrival.retain_until && (
                    <p className="remote-meta">
                      Its bytes are kept until{" "}
                      {new Date(arrival.retain_until).toLocaleDateString()},
                      longer if it is listened to again.
                    </p>
                  )}
                {noted === arrival.id && (
                  <ArrivalNote arrival={arrival} onChanged={refresh} />
                )}
                {opened === arrival.id && queue && (
                  <OrderControls
                    presets={queue.presets}
                    arrival={arrival}
                    device={readDevice()}
                    label="Queue this listening"
                    onPlaced={(text) => {
                      setOpened("");
                      setPlaced(text);
                      refresh();
                    }}
                  />
                )}
              </li>
            ))}
          </ul>
          {arrivals.value.arrivals.length === 0 && (
            <p className="remote-line">No arrivals yet. Send one from Send.</p>
          )}
          {arrivals.value.has_more && (
            <p className="remote-meta">
              The latest {arrivals.value.arrivals.length} are shown; older ones
              are at the desk.
            </p>
          )}
        </>
      )}
    </section>
  );
}

function RecordAccount({ record }: { record: string }) {
  const stack = usePrivateRead({
    key: `remote-stack:${record}`,
    load: (signal) => readStack(record, signal),
    poll: false,
  });
  const [limits, setLimits] = useState<any[] | null>(null);
  const action = useAction();
  return (
    <div className="remote-account">
      <h3 className="remote-subtitle">What was said, layer by layer</h3>
      {stack.error && <Notice tone="bad">{stack.error.message}</Notice>}
      {!stack.value && !stack.error && <Notice>Reading the record…</Notice>}
      {stack.value?.state && stack.value.state !== "available" && (
        <Notice>This record is {stack.value.state}.</Notice>
      )}
      {stack.value && (
        <ol className="remote-list">
          {stack.value.layers.map((layer, index) => (
            <li key={layer.ref ?? index}>
              <strong>{layer.layer}</strong>
              {layer.attributed_to ? ` · ${layer.attributed_to}` : ""}
              {layer.route ? ` · ${layer.route}` : ""}
              {layer.text && <p className="remote-text">{layer.text}</p>}
            </li>
          ))}
        </ol>
      )}
      {limits === null ? (
        <div className="remote-actions">
          <button
            type="button"
            className="remote-button"
            data-kind="quiet"
            disabled={action.busy}
            onClick={() =>
              void action.run(async () => {
                const value = await readRecord(record);
                setLimits(value.record?.auditum?.honest_absences ?? []);
              })
            }
          >
            {action.busy ? "Reading…" : "What was not established"}
          </button>
        </div>
      ) : limits.length ? (
        <ul className="remote-list">
          {limits.map((absence, index) => (
            <li key={index}>
              {absence.note ?? absence.reason ?? absence.kind}
            </li>
          ))}
        </ul>
      ) : (
        <p className="remote-line">The record names no limits or absences.</p>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
    </div>
  );
}

/**
 * The listener's note on an arrival. It is read here, and written, corrected or withdrawn until
 * a human account carries it; after that the account is a record and is not rewritten from this
 * page. A sound heard before its note was written is linked on request, once.
 */
function ArrivalNote({
  arrival: given,
  onChanged,
}: {
  arrival: Arrival;
  onChanged?: () => void;
}) {
  const [saved, setSaved] = useState<Arrival | null>(null);
  // What this card saved, until the list brings a receipt as new or newer.
  const arrival =
    saved?.id === given.id &&
    (saved.updated_at ?? "") > (given.updated_at ?? "")
      ? saved
      : given;
  const action = useAction();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const text = arrivalNote(arrival);
  const account = arrival.note_account;
  const linked = account?.status === "linked";
  const heard = arrival.listenings.some((entry) => entry.record_id);
  const keep = (work: () => Promise<Arrival>) =>
    void action.run(async () => {
      setSaved(await work());
      setEditing(false);
      onChanged?.();
    });
  return (
    <div className="remote-note">
      {text ? (
        <p className="remote-text">
          <span className="remote-meta">Your note</span> {text}
        </p>
      ) : (
        !editing && <p className="remote-meta">No note on this sound.</p>
      )}
      {linked && (
        <p className="remote-meta">
          It is a human account linked to this sound's record, never a heard
          claim. It is not rewritten from here.
        </p>
      )}
      {!linked && account?.status === "failed" && (
        <p className="remote-meta">
          Not linked yet ({account.error ?? "Oída did not take it"}).
        </p>
      )}
      {!linked && text && !editing && (
        <p className="remote-meta">
          {heard
            ? "This sound was heard before the note was written. Link it to keep it as your account of that record."
            : "It becomes your account of this sound at its first listening that makes a record. Until then you can correct it."}
        </p>
      )}
      {editing && (
        <label className="remote-field">
          <span>Your note on this sound</span>
          <textarea
            rows={3}
            maxLength={1000}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
        </label>
      )}
      {!linked && (
        <div className="remote-actions">
          {editing ? (
            <>
              <button
                type="button"
                className="remote-button"
                disabled={action.busy || !draft.trim() || draft.trim() === text}
                onClick={() =>
                  keep(() => writeArrivalNote(arrival.id, draft.trim()))
                }
              >
                Save the note
              </button>
              <button
                type="button"
                className="remote-button"
                data-kind="quiet"
                disabled={action.busy}
                onClick={() => setEditing(false)}
              >
                Cancel
              </button>
            </>
          ) : (
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              disabled={action.busy}
              onClick={() => {
                setDraft(text);
                setEditing(true);
              }}
            >
              {text ? "Correct the note" : "Write a note"}
            </button>
          )}
          {text && !editing && (
            <Confirmed
              label="Withdraw the note"
              confirm="Withdraw it"
              tone="bad"
              disabled={action.busy}
              onConfirm={() => keep(() => writeArrivalNote(arrival.id, null))}
            />
          )}
          {text && heard && !editing && (
            <Confirmed
              label="Link it to the record"
              confirm="Link it: it is not changed after"
              disabled={action.busy}
              onConfirm={() =>
                keep(() => decideArrival(arrival.id, "link-note"))
              }
            />
          )}
        </div>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
    </div>
  );
}

/** What the sending device declared of how the sound was taken, from the arrival's receipt. */
function ArrivalTreatment({ id }: { id: string }) {
  const arrival = usePrivateRead({
    key: `remote-arrival:${id}`,
    load: (signal) => readArrival(id, signal),
    poll: false,
  });
  const declared = arrival.value?.declared;
  if (!declared) return null;
  const granted = declared.microphone?.granted;
  const format = declared.original_format;
  const said = (value: boolean | undefined, name: string) =>
    value === undefined ? "" : `${name} ${value ? "on" : "off"}`;
  const treatment = granted
    ? [
        said(granted.echo_cancellation, "echo cancellation"),
        said(granted.noise_suppression, "noise suppression"),
        said(granted.auto_gain_control, "automatic gain"),
      ]
        .filter(Boolean)
        .join(" · ")
    : "";
  const place = declared.location;
  const note = (
    <ArrivalNote arrival={arrival.value!} onChanged={arrival.refresh} />
  );
  if (!treatment && !format && !declared.device_label && !place) return note;
  return (
    <>
      <dl className="remote-facts">
        {declared.device_label && (
          <div>
            <dt>Sent from</dt>
            <dd>{declared.device_label} (declared)</dd>
          </div>
        )}
        {format && (
          <div>
            <dt>Taken as</dt>
            <dd>
              {[
                format.container,
                format.codec,
                format.sample_rate ? `${format.sample_rate} Hz` : "",
                format.channels === 1
                  ? "mono"
                  : format.channels
                    ? `${format.channels} channels`
                    : "",
              ]
                .filter(Boolean)
                .join(" · ")}{" "}
              (declared)
            </dd>
          </div>
        )}
        {treatment && (
          <div>
            <dt>Microphone</dt>
            <dd>{treatment} (granted, as the phone reported it)</dd>
          </div>
        )}
        {place && (
          <div>
            <dt>Place</dt>
            <dd>
              Attached to this take ({place.lat.toFixed(4)},{" "}
              {place.lon.toFixed(4)}
              {place.accuracy_m ? `, within ${place.accuracy_m} m` : ""}); kept
              in Khipu only
            </dd>
          </div>
        )}
      </dl>
      {note}
    </>
  );
}

/** Listen to the run's arrival again, with another preset: an order in the queue. */
function ListenAgain({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  const [placed, setPlaced] = useState("");
  const arrival = usePrivateRead({
    key: `remote-again:${id}`,
    load: (signal) => readArrival(id, signal),
    enabled: open,
    poll: false,
  });
  const queue = usePrivateRead({
    key: `remote-again-presets:${id}`,
    load: readQueue,
    enabled: open,
    poll: false,
  });
  if (placed) return <Notice>Queued: {placed}</Notice>;
  return (
    <>
      <div className="remote-actions">
        <button
          type="button"
          className="remote-button"
          data-kind="quiet"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          Listen again with another preset
        </button>
      </div>
      {open &&
        (arrival.error || queue.error ? (
          <Notice tone="bad">{(arrival.error ?? queue.error)?.message}</Notice>
        ) : arrival.value && queue.value ? (
          arrivalListenable(arrival.value) ? (
            <OrderControls
              presets={queue.value.presets}
              arrival={arrival.value}
              device={readDevice()}
              label="Queue this listening"
              onPlaced={setPlaced}
            />
          ) : (
            <Notice>This arrival can no longer be listened to.</Notice>
          )
        ) : (
          <Notice>Reading the arrival…</Notice>
        ))}
    </>
  );
}

function RunDetail({ id, back }: { id: string; back: () => void }) {
  const stopping = useAction();
  const run = usePrivateRead({
    key: `remote-run:${id}`,
    load: (signal) => readRun(id, signal),
    interval: (value: any) =>
      value && ["running", "stopping", "pending"].includes(value.status)
        ? 2000
        : 30000,
  });
  const value = run.value;
  const results = value?.results ?? {};
  const record: string | undefined = results.record_id;
  const heard = results.arrival ?? null;
  return (
    <section aria-labelledby="remote-run" className="remote-screen">
      <button
        type="button"
        className="remote-button"
        data-kind="quiet"
        onClick={back}
      >
        Back to runs
      </button>
      <h1 id="remote-run" className="remote-title">
        {value?.options?.source?.label || id}
      </h1>
      {run.error && <Notice tone="bad">{run.error.message}</Notice>}
      {!value && !run.error && <Notice>Reading the run…</Notice>}
      {value && (
        <>
          <dl className="remote-facts">
            <div>
              <dt>Status</dt>
              <dd>
                {value.status}
                {value.stage && value.stage !== value.status
                  ? ` · ${value.stage}`
                  : ""}
              </dd>
            </div>
            <div>
              <dt>Started</dt>
              <dd>
                {value.created_at
                  ? new Date(value.created_at).toLocaleString()
                  : "—"}
              </dd>
            </div>
            {heard && (
              <div>
                <dt>Heard</dt>
                <dd>
                  {heard.effective_seconds} s from {heard.start_seconds} s of
                  the arrival
                </dd>
              </div>
            )}
            {value.request_origin && (
              <div>
                <dt>Ordered</dt>
                <dd>
                  {value.request_origin.ingress === "tailnet"
                    ? "through the tailnet"
                    : "at this computer"}
                  {value.request_origin.device_label
                    ? ` · from ${value.request_origin.device_label}`
                    : ""}
                  {value.request_origin.agent
                    ? ` · by the agent ${String(value.request_origin.agent).replace(/^agent:/, "")}`
                    : ""}
                  {value.request_origin.queue_item ? " · from the queue" : ""}
                </dd>
              </div>
            )}
            {value.initiator_class === "model_proposed_admitted" && (
              <div>
                <dt>Proposed</dt>
                <dd>by a model, and admitted</dd>
              </div>
            )}
            {typeof results.listening_count === "number" && (
              <div>
                <dt>Account</dt>
                <dd>
                  {count(results.listening_count, "attributable listening")} ·{" "}
                  {count(results.absence_count ?? 0, "stated absence")}
                </dd>
              </div>
            )}
          </dl>
          {value.error && (
            <Notice tone="bad">{String(value.error).slice(0, 400)}</Notice>
          )}
          {heard?.id && (
            <>
              <ArrivalTreatment id={heard.id} />
              <HearArrival id={heard.id} />
              <ListenAgain id={heard.id} />
            </>
          )}
          {results.summary && <p className="remote-text">{results.summary}</p>}
          {record ? (
            <RecordAccount record={record} />
          ) : (
            value.status !== "running" && (
              <p className="remote-line">This run kept no record.</p>
            )
          )}
          {["running", "stopping"].includes(value.status) &&
            !value.execution_owner && (
              <div className="remote-actions">
                <Confirmed
                  label="Stop run"
                  confirm="Stop this run"
                  tone="bad"
                  disabled={stopping.busy}
                  onConfirm={() =>
                    void stopping.run(() => stopRun(id), run.refresh)
                  }
                />
              </div>
            )}
          {stopping.error && <Notice tone="bad">{stopping.error}</Notice>}
        </>
      )}
    </section>
  );
}

/** A program's place, in words: "chain · complete · 24 of 24" or "loop · running · cycle 2 of 5". */
export function programLine(program: BriefProgram): string {
  const where =
    program.kind === "loop" && program.cycles
      ? `cycle ${(program.cycle ?? 0) + 1} of ${program.cycles}`
      : program.steps
        ? `${Math.min(program.step ?? 0, program.steps)} of ${program.steps}`
        : "";
  return [program.kind, program.status, where].filter(Boolean).join(" · ");
}

/** The listening a program's run was: "Listening 3", or "Cycle 2, listening 3" in a loop. */
export function programStep(runId: string, programId: string): string {
  const prefix = `chain-${programId}-`;
  if (!runId.startsWith(prefix)) return runId;
  const parts = runId.slice(prefix.length).split("-");
  const [cycle, index] = parts.map(Number);
  if (
    parts.length !== 2 ||
    !Number.isInteger(cycle) ||
    !Number.isInteger(index)
  )
    return runId;
  return cycle > 0
    ? `Cycle ${cycle + 1}, listening ${index + 1}`
    : `Listening ${index + 1}`;
}

function ProgramDetail({
  id,
  back,
  select,
}: {
  id: string;
  back: () => void;
  select: (id: string) => void;
}) {
  const program = usePrivateRead({
    key: `remote-program:${id}`,
    load: (signal) => readProgram(id, signal),
    interval: (value: any) =>
      value &&
      ["running", "pausing", "paused", "stopping"].includes(value.status)
        ? 3000
        : 30000,
  });
  const value = program.value;
  const runs: string[] = [...(value?.run_ids ?? [])].reverse();
  const origin = value?.request_origin;
  return (
    <section aria-labelledby="remote-program" className="remote-screen">
      <button
        type="button"
        className="remote-button"
        data-kind="quiet"
        onClick={back}
      >
        Back to runs
      </button>
      <h1 id="remote-program" className="remote-title">
        {value?.plan?.name || id}
      </h1>
      {program.error && <Notice tone="bad">{program.error.message}</Notice>}
      {!value && !program.error && <Notice>Reading the program…</Notice>}
      {value && (
        <>
          <dl className="remote-facts">
            <div>
              <dt>Status</dt>
              <dd>
                {programLine({
                  id,
                  status: value.status,
                  kind: value.plan?.kind ?? null,
                  name: null,
                  cycle: value.cycle ?? null,
                  step: value.step ?? null,
                  steps: value.plan?.steps?.length ?? null,
                  cycles: value.plan?.cycles ?? null,
                  started_at: null,
                  updated_at: null,
                  waiting_for: null,
                })}
              </dd>
            </div>
            {value.stopping_reason && (
              <div>
                <dt>Ended</dt>
                <dd>{value.stopping_reason}</dd>
              </div>
            )}
            {origin && (
              <div>
                <dt>Ordered</dt>
                <dd>
                  {origin.ingress === "tailnet"
                    ? "through the tailnet"
                    : "at this computer"}
                  {origin.device_label ? ` · from ${origin.device_label}` : ""}
                  {origin.agent
                    ? ` · by the agent ${String(origin.agent).replace(/^agent:/, "")}`
                    : ""}
                  {origin.queue_item ? " · from the queue" : ""}
                </dd>
              </div>
            )}
          </dl>
          <h2 className="remote-subtitle">
            {count(runs.length, "listening")}, the latest first
          </h2>
          {runs.length === 0 && (
            <p className="remote-line">No listening yet.</p>
          )}
          <ul className="remote-list">
            {runs.slice(0, 48).map((run) => (
              <li key={run}>
                <button
                  type="button"
                  className="remote-row"
                  onClick={() => select(run)}
                >
                  <span className="remote-row-title">
                    {programStep(run, id)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

export function RunsScreen({
  brief,
  selected,
  select,
}: {
  brief: Brief;
  selected: string;
  select: (id: string) => void;
}) {
  const runningIds = new Set(brief.running.map((run) => run.id));
  if (selected.startsWith("program/"))
    return (
      <ProgramDetail
        id={selected.slice("program/".length)}
        back={() => select("")}
        select={select}
      />
    );
  if (selected) return <RunDetail id={selected} back={() => select("")} />;
  const runs = [...brief.running, ...brief.recent];
  // A program's runs are gathered under it: a sound heard whole is one entry, not many.
  const programs = brief.programs ?? (brief.program ? [brief.program] : []);
  const named = new Set(programs.map((program) => program.id));
  const entries = [
    ...programs.map((program) => ({
      at: program.updated_at ?? program.started_at ?? "",
      program,
      run: null,
    })),
    ...runs
      .filter((run) => !run.program_id || !named.has(run.program_id))
      .map((run) => ({
        at: run.updated_at ?? run.started_at ?? "",
        program: null,
        run,
      })),
  ].sort((a, b) => b.at.localeCompare(a.at));
  return (
    <section aria-labelledby="remote-runs" className="remote-screen">
      <h1 id="remote-runs" className="remote-title">
        Runs
      </h1>
      {entries.length === 0 && (
        <p className="remote-line">No runs yet in this workspace.</p>
      )}
      <ul className="remote-list">
        {entries.map(({ program, run }) =>
          program ? (
            <li key={`program-${program.id}`}>
              <button
                type="button"
                className="remote-row"
                onClick={() => select(`program/${program.id}`)}
              >
                <span className="remote-row-title">
                  {program.name || program.id}
                </span>
                <span className="remote-meta">
                  {programLine(program)}
                  {(() => {
                    const mine = runs.filter(
                      (r) => r.program_id === program.id,
                    );
                    return mine.length
                      ? ` · ${count(mine.length, "listening")} among the latest`
                      : "";
                  })()}
                </span>
              </button>
            </li>
          ) : (
            run && (
              <li key={run.id}>
                <button
                  type="button"
                  className="remote-row"
                  onClick={() => select(run.id)}
                >
                  <span className="remote-row-title">
                    {run.label || run.id}
                  </span>
                  <span className="remote-meta">
                    <LiveRunLine run={run} live={runningIds.has(run.id)} />
                    {run.has_error ? " · with an error" : ""}
                    {run.ingress === "tailnet" ? " · from the tailnet" : ""}
                  </span>
                </button>
              </li>
            )
          ),
        )}
      </ul>
    </section>
  );
}

/**
 * Khipu Remote: a view of this same Khipu for the hand. It loads no model and decides nothing
 * the desk cannot; every order passes the workspace generation, transport admission and the
 * operation policy, as the desk's do.
 */
export default function RemotePage({
  workspace,
  playback = null,
}: {
  workspace?: string;
  /** Khipu's playback session control, which the app holds. */
  playback?: ReactNode;
}) {
  useRemoteHead();
  const [{ tab, run }, setRoute] = useState(() => routeFromHash());
  const [sendActivity, setSendActivity] = useState("");
  useEffect(() => {
    const change = () => setRoute(routeFromHash());
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  const open = (next: Tab, id = "") => {
    const hash = next === "runs" && id ? `runs/${id}` : next;
    if (location.hash.slice(1) !== hash) location.hash = hash;
    setRoute({ tab: next, run: next === "runs" ? id : "" });
    window.scrollTo(0, 0);
  };
  const brief = usePrivateRead({
    key: "remote-brief",
    load: readBrief,
    interval: briefInterval,
  });
  const [lastBrief, setLastBrief] = useState<Brief | null>(null);
  const [lineBadge, setLineBadge] = useState(0);
  useEffect(() => {
    if (brief.value) setLastBrief(brief.value);
  }, [brief.value]);
  useEffect(() => {
    const clear = () => {
      setLastBrief(null);
      setLineBadge(0);
    };
    const onVis = () => {
      if (document.visibilityState === "hidden") setLastBrief(null);
    };
    window.addEventListener("khipu-workspace-change", clear);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.removeEventListener("khipu-workspace-change", clear);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, []);
  const queue = usePrivateRead({
    key: "remote-queue",
    load: readQueue,
    enabled: tab === "send" || tab === "line",
    interval: 5000,
  });
  const value = brief.value ?? (brief.error ? lastBrief : null);
  const lineCount = Math.max(value?.queue.queued ?? 0, lineBadge);
  // Takes kept on this phone are sent again, with their first keys, when the page opens and
  // whenever it is shown again (the phone unlocked, the app came back).
  const [kept, setKept] = useState<KeptCount | null>(null);
  useEffect(() => {
    let live = true;
    const again = () => {
      if (document.visibilityState === "hidden") return;
      void sendKept().then((result) => {
        if (live) setKept(result);
      });
    };
    again();
    document.addEventListener("visibilitychange", again);
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", again);
    };
  }, []);
  return (
    <div className="remote">
      <header className="remote-head">
        <span className="remote-mark">Khipu</span>
        {workspace && <span className="remote-meta">{workspace}</span>}
        <span className="remote-spacer" />
        {value && (
          <span
            className="remote-dot"
            role="img"
            aria-label={transportText(value)}
            data-tone={
              value.transport.needs_review
                ? "bad"
                : value.transport.mode === "running"
                  ? "ok"
                  : "warn"
            }
            title={transportText(value)}
          />
        )}
        {playback}
        <a className="remote-desk" href="/monitor">
          Desk
        </a>
      </header>
      <main id="main" className="remote-main">
        {/* Send stays mounted on every screen: a take being recorded or a delivery being sent
            goes on while another screen is open, and the note being written stays. */}
        <div hidden={tab !== "send"}>
          <SendScreen
            presets={queue.value?.presets ?? null}
            presetsError={queue.error?.message ?? ""}
            open={open}
            onActivity={setSendActivity}
          />
        </div>
        {tab === "send" ? null : !value ? (
          <section className="remote-screen">
            {brief.error ? (
              <>
                <Notice tone="bad">{brief.error.message}</Notice>
                <button
                  type="button"
                  className="remote-button"
                  onClick={brief.refresh}
                >
                  Try again
                </button>
              </>
            ) : (
              <Notice>Reading what Khipu is doing…</Notice>
            )}
          </section>
        ) : tab === "now" ? (
          <>
            <NowScreen
              brief={value}
              refresh={brief.refresh}
              open={open}
              kept={kept}
            />
            <RemoteListening onCount={setLineBadge} />
          </>
        ) : tab === "session" ? (
          <section aria-labelledby="remote-session" className="remote-screen">
            <h1 id="remote-session" className="remote-title">
              Session
            </h1>
            <SessionOrderForm
              compact
              workspace={workspace}
              onPlaced={brief.refresh}
            />
          </section>
        ) : tab === "line" ? (
          <QueueScreen
            queue={queue.value}
            queueError={queue.error?.message ?? ""}
            onLineCount={setLineBadge}
            refreshQueue={() => {
              queue.refresh();
              brief.refresh();
            }}
          />
        ) : (
          <RunsScreen
            brief={value}
            selected={run}
            select={(id) => open("runs", id)}
          />
        )}
        {value && brief.error && (
          <Notice tone="bad">
            Khipu stopped answering: {brief.error.message}. What is shown is the
            last answer.
          </Notice>
        )}
      </main>
      <nav className="remote-tabs" aria-label="Khipu Remote">
        {TABS.map(([name, label]) => (
          <button
            key={name}
            type="button"
            className="remote-tab"
            aria-current={tab === name ? "page" : undefined}
            onClick={() => open(name)}
          >
            {label}
            {name === "line" && lineCount ? ` (${lineCount})` : ""}
            {name === "send" && sendActivity && tab !== "send"
              ? ` (${sendActivity})`
              : ""}
          </button>
        ))}
      </nav>
    </div>
  );
}
