import {
  assertResponseWorkspace,
  workspaceMutationHeaders,
  workspaceRequestSignal,
} from "./workspaceContext";

export const CHANGE_CONTRACT = "khipu/monitoring-change-stream/v1";
export class StreamUnavailableError extends Error {
  readonly permanent: boolean;
  constructor(message: string, permanent = false) {
    super(message);
    this.name = "StreamUnavailableError";
    this.permanent = permanent;
  }
}
export type ChangeHint = {
  contract: typeof CHANGE_CONTRACT;
  kind: "snapshot" | "change" | "gap" | "heartbeat" | "fallback";
  cursor: string | null;
  replay: boolean;
};

/** The wire carries invalidations only; it never carries private state or a lease. */
export function parseChangeHint(raw: string): ChangeHint {
  const value = JSON.parse(raw);
  if (
    !value ||
    Object.keys(value).sort().join() !== "contract,cursor,kind,replay" ||
    value.contract !== CHANGE_CONTRACT ||
    !["snapshot", "change", "gap", "heartbeat", "fallback"].includes(
      value.kind,
    ) ||
    typeof value.replay !== "boolean" ||
    (value.kind === "fallback"
      ? value.cursor !== null
      : typeof value.cursor !== "string" ||
        !/^[A-Za-z0-9_-]{1,256}$/.test(value.cursor))
  )
    throw new Error("Invalid monitoring change contract");
  return value;
}

export async function monitoringEvents(
  cursor: string | null,
  signal: AbortSignal,
  onHint: (hint: ChangeHint) => void,
) {
  const bound = AbortSignal.any([
    signal,
    workspaceRequestSignal(),
    AbortSignal.timeout(70000),
  ]);
  const response = await fetch(
    "/api/owner/monitoring/events" +
      (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""),
    {
      cache: "no-store",
      credentials: "same-origin",
      redirect: "error",
      headers: { Accept: "text/event-stream", ...workspaceMutationHeaders() },
      signal: bound,
    },
  );
  try {
    bound.throwIfAborted();
    assertResponseWorkspace(response);
    if (
      !response.ok ||
      response.headers.get("content-type")?.split(";")[0] !==
        "text/event-stream" ||
      !response.body
    )
      throw new StreamUnavailableError(
        "Monitoring events unavailable; polling remains active",
        response.status === 403,
      );
  } catch (error) {
    await response.body?.cancel().catch(() => {});
    throw error;
  }
  const reader = response.body!.getReader();
  const abortRead = () => void reader.cancel().catch(() => {});
  bound.addEventListener("abort", abortRead, { once: true });
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let buffered = "";
  let bytes = 0;
  let frames = 0;
  let received = false;
  try {
    while (true) {
      // Owner heartbeats are at most five seconds apart. A stalled body cannot
      // occupy this tab's one connection until the overall timeout.
      const read = reader.read();
      read.catch(() => {});
      let timer: ReturnType<typeof setTimeout> | undefined;
      const stalled = new Promise<never>((_, reject) => {
        timer = setTimeout(
          () => reject(new Error("Monitoring stream stalled")),
          12000,
        );
      });
      let part: ReadableStreamReadResult<Uint8Array>;
      try {
        part = await Promise.race([read, stalled]);
      } finally {
        clearTimeout(timer);
      }
      bound.throwIfAborted();
      if (part.done) {
        buffered += decoder.decode();
        if (buffered || !received)
          throw new Error("Incomplete monitoring stream");
        return;
      }
      bytes += part.value.byteLength;
      if (bytes > 65536)
        throw new Error("Monitoring stream exceeded its byte limit");
      buffered += decoder.decode(part.value, { stream: true });
      let end: number;
      while ((end = buffered.indexOf("\n\n")) >= 0) {
        const raw = buffered.slice(0, end);
        buffered = buffered.slice(end + 2);
        if (
          raw.length > 1024 ||
          !raw.startsWith("data: ") ||
          raw.includes("\n")
        )
          throw new Error("Invalid monitoring frame");
        if (++frames > 100)
          throw new Error("Monitoring stream exceeded its frame limit");
        const hint = parseChangeHint(raw.slice(6));
        bound.throwIfAborted();
        if (!received && hint.kind === "heartbeat")
          throw new Error("Monitoring stream has no baseline");
        received = true;
        onHint(hint);
        if (hint.kind === "fallback")
          throw new Error("Monitoring stream reset; polling remains active");
      }
      if (buffered.length > 1024)
        throw new Error("Monitoring frame exceeded its limit");
    }
  } finally {
    bound.removeEventListener("abort", abortRead);
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
