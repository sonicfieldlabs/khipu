import { request } from "./api";
import { setWorkspaceContext, type WorkspaceRuntime } from "./workspaceContext";
export type Runtime = {
  dashboard: boolean;
  owner_controls: boolean;
  intake: boolean;
  ingress: string;
  workspace: WorkspaceRuntime | null;
  workspace_mode: "workspace" | "legacy";
  /** Python source files at app construction; not runtime qualification. */
  identity?: {
    source_version?: string;
    source_sha256?: string;
    source_files?: number;
    python_version?: string;
    distribution_versions?: Record<string, string | null>;
  };
  /** Dated asset-verification receipt; runtime polling does not re-hash payloads. */
  served_artifact?: {
    status: "verified" | "mismatch" | "unrecorded";
    inputs_sha256?: string;
    assets_sha256?: string;
    checked_at?: string;
    verification?: "full_bytes" | "cached_receipt" | "markers_changed";
    freshness?: "at_checked_at" | "needs_check";
    scope: string;
  };
};
export type RuntimeFailure = "connection" | "build" | "workspace";
export class RuntimeError extends Error {
  constructor(
    readonly kind: RuntimeFailure,
    message: string,
  ) {
    super(message);
  }
}

function checkedRuntime(value: Runtime): Runtime {
  if (
    !value ||
    typeof value !== "object" ||
    [value.dashboard, value.owner_controls, value.intake].some(
      (v) => typeof v !== "boolean",
    ) ||
    !["loopback", "tailnet", "unknown", "public"].includes(value.ingress)
  )
    throw new RuntimeError(
      "build",
      "Khipu returned an incompatible runtime response. Check the running build, then retry.",
    );
  const workspace = value.workspace;
  if (!(
    (value.workspace_mode === "legacy" && workspace === null) ||
    (value.workspace_mode === "workspace" &&
      workspace &&
      [
        workspace.id,
        workspace.slug,
        workspace.name,
        workspace.generation,
      ].every((v) => typeof v === "string" && v.length > 0) &&
      ["testing", "manual", "project"].includes(workspace.kind))
  ))
    throw new RuntimeError(
      "workspace",
      "Khipu could not establish the active workspace identity. Check the workspace, then retry.",
    );
  if (
    value.served_artifact &&
    !["verified", "mismatch", "unrecorded"].includes(
      value.served_artifact.status,
    )
  )
    throw new RuntimeError(
      "build",
      "Khipu returned an invalid build status. Check the running build, then retry.",
    );
  if (value.served_artifact?.verification === "markers_changed")
    throw new RuntimeError(
      "build",
      "Khipu’s build record changed. Check served files to verify the current build.",
    );
  if (value.served_artifact?.status === "mismatch")
    throw new RuntimeError(
      "build",
      "Khipu's served files do not match its build record. Restore a matching build, then retry.",
    );
  return value;
}
let cached: Promise<Runtime> | null = null;
let pending: Promise<Runtime> | null = null;
function loadRuntime(): Promise<Runtime> {
  if (pending) return pending;
  const next = request<Runtime>("/runtime.json", {
    limit: 4096,
    timeout: 10000,
  })
    .then(checkedRuntime)
    .then((value) => {
      setWorkspaceContext(value.workspace);
      return value;
    })
    .catch((error) => {
      if (cached === next) cached = null;
      if (error instanceof RuntimeError) throw error;
      if (error instanceof Error && /workspace/i.test(error.message))
        throw new RuntimeError(
          "workspace",
          "The active workspace changed. Reload Khipu or retry after the workspace is ready.",
        );
      throw new RuntimeError(
        "connection",
        "Khipu runtime is unavailable. Check that Khipu is running and reachable, then retry.",
      );
    })
    .finally(() => {
      if (pending === next) pending = null;
    });
  pending = next;
  cached = next;
  return next;
}
export function runtime(): Promise<Runtime> {
  return cached ?? loadRuntime();
}
export function refreshRuntime(): Promise<Runtime> {
  return loadRuntime();
}
