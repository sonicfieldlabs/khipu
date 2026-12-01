import { readBounded } from "./bundle";
import { requestSignal } from "./requestSignal";
import {
  assertResponseWorkspace,
  workspaceContext,
  workspaceRequestSignal,
  workspaceMutationHeaders,
} from "./workspaceContext";

export type RequestOptions = {
  idempotencyKey?: string;
  method?: "GET" | "POST" | "PUT" | "DELETE";
  body?: unknown;
  /** Exact UTF-8 JSON document; validation belongs to the receiving service. */
  rawBody?: string;
  signal?: AbortSignal;
  /** Maximum bytes accepted from the response (default 8 MiB). */
  limit?: number;
  /** Request timeout in milliseconds (default 60 s). */
  timeout?: number;
  /** Message used when the owner returns no usable `detail`. */
  fallback?: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

/**
 * One bounded, same-origin request. Errors may contain JSON `{ detail }`;
 * this turns that into an Error so panels
 * show the owner's message instead of a TypeError.
 */
export async function requestBytes(
  path: string,
  options: RequestOptions = {},
): Promise<Uint8Array> {
  if (options.body !== undefined && options.rawBody !== undefined)
    throw new Error("Choose a structured body or an exact document");
  const hasBody = options.body !== undefined || options.rawBody !== undefined;
  const method = options.method ?? (hasBody ? "POST" : "GET");
  const headers: Record<string, string> = hasBody
    ? { "Content-Type": "application/json" }
    : {};
  if (options.idempotencyKey)
    headers["Idempotency-Key"] = options.idempotencyKey;
  if (!["GET", "HEAD"].includes(method))
    Object.assign(headers, workspaceMutationHeaders());
  const generationSignal = workspaceRequestSignal();
  const signal = requestSignal(
    options.signal
      ? AbortSignal.any([options.signal, generationSignal])
      : generationSignal,
    options.timeout,
  );
  const response = await fetch(path, {
    method,
    cache: "no-store",
    headers,
    body:
      options.rawBody ?? (hasBody ? JSON.stringify(options.body) : undefined),
    signal,
  });
  assertResponseWorkspace(response);
  const bytes = await readBounded(
    response,
    response.ok ? (options.limit ?? 8 * 1024 * 1024) : 131072,
    {
      allowError: true,
    },
  );
  signal.throwIfAborted();
  if (!response.ok) {
    let value: any = null;
    try {
      value = JSON.parse(new TextDecoder().decode(bytes));
    } catch {
      /* The status and fallback still describe a non-JSON refusal. */
    }
    throw new ApiError(
      typeof value?.detail === "string"
        ? value.detail
        : (options.fallback ?? "The service could not complete this request"),
      response.status,
    );
  }
  return bytes;
}

/** JSON and binary responses share the same workspace, cancellation and size boundary. */
export async function request<T = any>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const bytes = await requestBytes(path, options);
  try {
    return JSON.parse(new TextDecoder().decode(bytes)) as T;
  } catch {
    throw new Error("The service returned an unreadable response");
  }
}

/** Capture the original identity before teardown. A new generation cannot adopt this cleanup. */
export function captureKeepaliveCleanup(path: string) {
  const workspace = workspaceContext();
  const headers = {
    "Content-Type": "application/json",
    ...workspaceMutationHeaders(),
  };
  let sent = false;
  return () => {
    if (sent) return;
    sent = true;
    // Cleanup is best effort, independent of the normal generation-abort signal.
    // The server still refuses a former workspace/generation rather than dispatching elsewhere.
    if (workspace && workspaceContext()?.id !== workspace.id) return;
    void fetch(path, {
      method: "POST",
      headers,
      body: "{}",
      cache: "no-store",
      keepalive: true,
      signal: AbortSignal.timeout(5000),
    }).catch(() => {});
  };
}

/** Prefix helper so each panel keeps its short `api("/state")` style. */
export const scoped =
  (prefix: string, fallback?: string) =>
  <T = any>(path: string, options: RequestOptions = {}) =>
    request<T>(prefix + path, { fallback, ...options });
