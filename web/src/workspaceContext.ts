export type WorkspaceRuntime = {
  id: string;
  slug: string;
  name: string;
  kind: "testing" | "manual" | "project";
  generation: string;
};

let current: WorkspaceRuntime | null = null;
let generationAbort = new AbortController();

export function workspaceContext() {
  return current;
}

export function workspaceRequestSignal() {
  return generationAbort.signal;
}

/** Headers required by non-JSON workspace mutations such as multipart uploads. */
export function workspaceMutationHeaders(): Record<string, string> {
  return current
    ? {
        "X-Khipu-Workspace": current.id,
        "X-Khipu-Generation": current.generation,
      }
    : {};
}

export function assertResponseWorkspace(response: Response) {
  if (!current) return;
  const currentId = response.headers.get("X-Khipu-Workspace");
  const formerId = response.headers.get("X-Centaur-Workspace");
  const currentGeneration = response.headers.get("X-Khipu-Generation");
  const formerGeneration = response.headers.get("X-Centaur-Generation");
  if (
    (currentId && formerId && currentId !== formerId) ||
    (currentGeneration &&
      formerGeneration &&
      currentGeneration !== formerGeneration)
  )
    throw new Error("Conflicting Khipu workspace response headers");
  const id = currentId ?? formerId;
  const generation = currentGeneration ?? formerGeneration;
  if (
    id &&
    generation &&
    (id !== current.id || generation !== current.generation)
  ) {
    generationAbort.abort();
    window.location.reload();
    throw new Error("The active workspace changed; reloading Khipu");
  }
}

export function setWorkspaceContext(value: WorkspaceRuntime | null) {
  const changed =
    current?.id !== value?.id || current?.generation !== value?.generation;
  current = value;
  if (changed) {
    generationAbort.abort();
    generationAbort = new AbortController();
    if (typeof window !== "undefined")
      window.dispatchEvent(new CustomEvent("khipu-workspace-change"));
  }
}

// Saved drafts keep the Telar-era prefix so they stay readable after the Khipu rename.
export function workspaceStorageKey(name: string, schema = "v1") {
  return current ? `telar:${current.id}:${schema}:${name}` : null;
}

export function legacyWorkspaceStorageKey(name: string, schema = "v1") {
  return current ? `centaur:${current.id}:${schema}:${name}` : null;
}
