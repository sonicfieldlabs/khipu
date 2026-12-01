/** Unsaved drafts stay in memory. Intentional workspace replacement asks first. */
const drafts = new Set<symbol>();
let replacementApproved = false;

function beforeUnload(event: BeforeUnloadEvent) {
  if (!drafts.size || replacementApproved) return;
  event.preventDefault();
  event.returnValue = "";
}

export function registerUnsavedDraft(name: string) {
  const key = Symbol(name);
  drafts.add(key);
  replacementApproved = false;
  if (drafts.size === 1) window.addEventListener("beforeunload", beforeUnload);
  return () => {
    drafts.delete(key);
    if (!drafts.size) {
      window.removeEventListener("beforeunload", beforeUnload);
      replacementApproved = false;
    }
  };
}

/** Return a rollback for refused/failed replacements; never discard the draft here. */
export function approveDraftReplacement(action: string): (() => void) | null {
  if (!drafts.size) return () => {};
  if (!window.confirm(`Unsaved LISTENING.md changes will be lost. ${action}?`))
    return null;
  replacementApproved = true;
  return () => {
    replacementApproved = false;
  };
}
