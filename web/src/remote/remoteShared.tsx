import { workspaceContext, workspaceRequestSignal } from "../workspaceContext";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { QueueOrder } from "../listeningQueue";
import { forgetTake, pendingTakes, stateOf, updateTake } from "./pendingTakes";
import {
  count,
  elapsed,
  refusedForGood,
  sendArrival,
  type Brief,
  type BriefProgram,
  type BriefRun,
} from "./remoteApi";

export type Tab = "now" | "send" | "line" | "session" | "runs";
export const TABS: [Tab, string][] = [
  ["now", "Now"],
  ["send", "Send"],
  ["line", "Line"],
  ["session", "Session"],
  ["runs", "Runs"],
];
export const DEVICE_KEY = "khipu.remote.device";

export const message = (error: unknown) =>
  error instanceof Error ? error.message : "Khipu did not answer";

export function readDevice() {
  try {
    return localStorage.getItem(DEVICE_KEY) ?? "";
  } catch {
    return "";
  }
}

export function saveDevice(value: string) {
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
export function useRemoteHead() {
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
export function useNow(active: boolean) {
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

export function runLine(run: BriefRun, now: number) {
  return [
    run.stage ? `stage: ${run.stage}` : run.status,
    run.waiting_for ? `waiting for ${run.waiting_for}` : "",
    run.started_at ? elapsed(run.started_at, now) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Leaf component that isolates 1-second elapsed-time ticks from the surrounding mobile view. */
export function LiveRunLine({ run, live }: { run: BriefRun; live: boolean }) {
  const now = useNow(live && Boolean(run.started_at));
  return <>{runLine(run, now)}</>;
}

export function LiveProgramLine({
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

/** Returning to a page must never revive a previously armed control. */
export function watchConfirmation(clear: () => void) {
  const events = [
    "pagehide",
    "offline",
    "hashchange",
    "khipu-workspace-change",
  ];
  events.forEach((event) => window.addEventListener(event, clear));
  document.addEventListener("visibilitychange", clear);
  return () => {
    events.forEach((event) => window.removeEventListener(event, clear));
    document.removeEventListener("visibilitychange", clear);
  };
}

/** A button that asks once more before it acts: a slip of the finger is the phone's real risk. */
export function Confirmed({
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
  const deadline = useRef(0);
  useEffect(() => {
    if (!asking) return;
    const clear = () => setAsking(false);
    if (disabled) {
      clear();
      return;
    }
    const timer = setTimeout(clear, Math.max(0, deadline.current - Date.now()));
    const stop = watchConfirmation(clear);
    return () => {
      clearTimeout(timer);
      stop();
    };
  }, [asking, disabled]);
  return asking ? (
    <span className="remote-confirm">
      <button
        type="button"
        className="remote-button"
        data-tone={tone}
        disabled={disabled}
        onClick={() => {
          setAsking(false);
          if (
            !disabled &&
            Date.now() < deadline.current &&
            document.visibilityState !== "hidden"
          )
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
      onClick={() => {
        deadline.current = Date.now() + 6000;
        setAsking(true);
      }}
    >
      {label}
    </button>
  );
}

export function Notice({
  children,
  tone,
}: {
  children: ReactNode;
  tone?: string;
}) {
  return (
    <p className="remote-notice" data-tone={tone} role="status">
      {children}
    </p>
  );
}

export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const run = async (work: () => Promise<unknown>, after?: () => void) => {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await work();
      after?.();
    } catch (failure) {
      setError(message(failure));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  };
  return { busy, error, run };
}

/** What the resend found: how many reached Khipu, and what is still on this phone. */
export type KeptCount = {
  received: number;
  unsent: number;
  sent: number;
  refused: number;
};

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
      ? `${count(kept.sent, "take")} sent without an answer ${kept.sent === 1 ? "is" : "are"} sent again only in the original workspace.`
      : "",
    kept.refused
      ? `Khipu refused ${count(kept.refused, "take")}; ${kept.refused === 1 ? "it says" : "they say"} why.`
      : "",
  ]
    .filter(Boolean)
    .join(" ");
}

/**
 * Send again the takes the operator sent and whose receipt did not arrive, each with its first
 * key, so nothing is received twice. A take never sent waits for the operator, and one Khipu
 * refused is never sent again. One pass at a time.
 */
export function retryHere(take: import("./pendingTakes").PendingTake) {
  return (
    stateOf(take) === "sent" &&
    take.destination !== undefined &&
    take.destination === (workspaceContext()?.id ?? null)
  );
}
const sending = new WeakMap<AbortSignal, Promise<KeptCount>>();
export function sendKept(): Promise<KeptCount> {
  const generation = workspaceRequestSignal();
  const active = sending.get(generation);
  if (active) return active;
  const pass = (async () => {
    let received = 0;
    for (const take of await pendingTakes()) {
      if (generation.aborted) break;
      if (!retryHere(take)) continue;
      try {
        const arrival = await sendArrival(take.blob, take.sheet, take.key, {
          sha256: take.sha256,
        });
        if (generation.aborted) break;
        await forgetTake(take.key);
        window.dispatchEvent(
          new CustomEvent("khipu-remote-received", {
            detail: { key: take.key, arrival },
          }),
        );
        received++;
      } catch (error) {
        if (generation.aborted) break;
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
    sending.delete(generation);
  });
  sending.set(generation, pass);
  return pass;
}

/**
 * Which part of the sound is heard. `seconds` empty keeps the preset's own, as the desk does: a
 * program keeps each step's window unless it is changed here.
 */
export type Span = {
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

export const wholeNumber = (raw: string, low: number, high: number) => {
  if (!raw.trim()) return null;
  const value = Math.round(Number(raw));
  return Number.isFinite(value) ? Math.min(high, Math.max(low, value)) : null;
};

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
