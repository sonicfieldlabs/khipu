import { workspaceContext } from "../workspaceContext";
import type { Task, ReviewFields } from "./reviewTypes";

// No localStorage, permissions, response text, audio or automatic submissions.
export type ReviewDraft = {
  key: string;
  scope: string;
  id: string;
  sha256: string;
  parents: string[];
  parentEvidence: string;
  fields: ReviewFields;
  expires: number;
};
const drafts = new Map<string, ReviewDraft>();
let ownerWindow: Window | null = null;
const unloading = (event: BeforeUnloadEvent) => {
  if (reviewDrafts().length) {
    event.preventDefault();
    event.returnValue = "";
  }
};
function watch() {
  if (ownerWindow === window) return;
  ownerWindow?.removeEventListener("beforeunload", unloading);
  ownerWindow?.removeEventListener("khipu-workspace-change", clearReviewDrafts);
  ownerWindow = window;
  window.addEventListener("beforeunload", unloading);
  window.addEventListener("khipu-workspace-change", clearReviewDrafts);
}
export function draftScope() {
  const w = workspaceContext();
  return JSON.stringify(w ? [w.id, w.generation] : ["legacy"]);
}
export function taskDraftKey(task: Task) {
  return JSON.stringify([
    task.id,
    task.sha256,
    task.adjudication_reviews?.map((r) => r.id) ?? [],
  ]);
}
export function reviewDrafts() {
  for (const [key, value] of drafts)
    if (value.expires <= Date.now() || value.scope !== draftScope())
      drafts.delete(key);
  return [...drafts.values()];
}
export function saveReviewDraft(
  task: Task,
  fields: ReviewFields,
  scope: string,
) {
  if (scope !== draftScope()) return;
  watch();
  reviewDrafts();
  const key = taskDraftKey(task);
  // One current draft per task/mode. A changed hash never inherits the old form.
  for (const [k, value] of drafts)
    if (value.id === task.id && k !== key) drafts.delete(k);
  if (!drafts.has(key) && drafts.size >= 10)
    drafts.delete(drafts.keys().next().value!);
  drafts.set(key, {
    key,
    scope,
    id: task.id,
    sha256: task.sha256,
    parents: task.adjudication_reviews?.map((r) => r.id) ?? [],
    parentEvidence: JSON.stringify(task.adjudication_reviews ?? []),
    fields: structuredClone(fields),
    expires: Date.now() + 30 * 60 * 1000,
  });
}
export function takeReviewDraft(task: Task) {
  return reviewDrafts().find((d) => d.key === taskDraftKey(task))?.fields;
}
export function dropReviewDraft(task: Task | ReviewDraft) {
  drafts.delete("key" in task ? task.key : taskDraftKey(task));
}
export function clearReviewDrafts() {
  drafts.clear();
}
