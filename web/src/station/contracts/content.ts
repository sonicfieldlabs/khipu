/**
 * One content answer (`telar/station-content/v1`), checked the same way wherever it arrives:
 * from Khipu's live content route or from a package's content.json. An answer is bound to the
 * reference it names, never to its place in a list.
 */
import type { ContentItem, ContentRef } from "../content/content.ts";

export const CONTENT_STATES = new Set([
  "shared",
  "withheld",
  "not_shared",
  "missing",
  "unavailable",
  "invalid",
]);

export type ContentAnswer =
  | { ok: true; ref: ContentRef; item: ContentItem }
  | { ok: false; problem: "shape" | "invalid" | "undisclosed" };

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** The canonical key of a reference: its fields, sorted. */
export const referenceKey = (ref: ContentRef) =>
  JSON.stringify(
    Object.keys(ref)
      .sort()
      .map((key) => [key, ref[key]]),
  );

/**
 * Check one answer. Text or tags on an answer that is not `shared` are undisclosed content:
 * `reject` refuses the answer (a package must be exactly what Khipu wrote), `clear` drops them
 * (a live answer's state is what the reader is told, and its text must not travel with it).
 */
export function readContentAnswer(
  raw: unknown,
  undisclosed: "reject" | "clear",
): ContentAnswer {
  if (
    !isObject(raw) ||
    !isObject(raw.ref) ||
    typeof raw.state !== "string" ||
    !CONTENT_STATES.has(raw.state)
  )
    return { ok: false, problem: "shape" };
  const ref = raw.ref;
  if (
    typeof ref.kind !== "string" ||
    typeof ref.id !== "string" ||
    !ref.kind ||
    !ref.id ||
    Object.values(ref).some(
      (value) => typeof value !== "string" && typeof value !== "number",
    )
  )
    return { ok: false, problem: "invalid" };
  if (
    (raw.text !== undefined && typeof raw.text !== "string") ||
    (raw.tags !== undefined &&
      (!Array.isArray(raw.tags) ||
        raw.tags.some((tag) => typeof tag !== "string")))
  )
    return { ok: false, problem: "invalid" };
  const shared = raw.state === "shared";
  if (
    !shared &&
    (raw.text !== undefined || raw.tags !== undefined) &&
    undisclosed === "reject"
  )
    return { ok: false, problem: "undisclosed" };
  const item: ContentItem = { state: raw.state as ContentItem["state"] };
  if (shared && typeof raw.text === "string") item.text = raw.text;
  if (shared && Array.isArray(raw.tags))
    item.tags = [...(raw.tags as string[])];
  if (typeof raw.reason === "string") item.reason = raw.reason;
  return { ok: true, ref: ref as ContentRef, item };
}
