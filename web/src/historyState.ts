export type HistoryView =
  "executions" | "records" | "snapshots" | "inscriptions";

const recordPattern = /^[A-Za-z0-9_:-]{1,100}$/;
const executionPattern =
  /^(run|chain|loop|swarm|discovery|attention|schedule):([^\s/?#]{1,180})$/;

export type HistoryRoute = {
  view: HistoryView;
  record: string;
  execution: string;
  problem: string;
};

export function readHistoryRoute(search: string): HistoryRoute {
  const params = new URLSearchParams(search);
  const record = params.get("record") ?? "";
  const execution = params.get("execution") ?? "";
  const requestedView = params.get("view") ?? "";
  if (requestedView === "inscriptions") {
    const inscription = params.get("inscription") ?? "";
    return {
      view: "inscriptions",
      record: recordPattern.test(inscription) ? inscription : "",
      execution: "",
      problem:
        inscription && !recordPattern.test(inscription)
          ? "The inscription link contains an invalid identity."
          : "",
    };
  }
  if (record && recordPattern.test(record))
    return { view: "records", record, execution: "", problem: "" };
  if (record)
    return {
      view: "records",
      record: "",
      execution: "",
      problem: "The record link contains an invalid identifier.",
    };
  if (execution && executionPattern.test(execution))
    return { view: "executions", record: "", execution, problem: "" };
  if (execution)
    return {
      view: "executions",
      record: "",
      execution: "",
      problem: "The execution link contains an invalid identifier.",
    };
  if (["executions", "records", "snapshots"].includes(requestedView))
    return {
      view: requestedView as HistoryView,
      record: "",
      execution: "",
      problem: "",
    };
  return {
    view: "executions",
    record: "",
    execution: "",
    problem: requestedView ? "The requested History view does not exist." : "",
  };
}

export function historyUrl(
  view: HistoryView,
  selection?: { record?: string; execution?: string },
) {
  const params = new URLSearchParams();
  if (selection?.record) params.set("record", selection.record);
  else if (selection?.execution) params.set("execution", selection.execution);
  else if (view !== "executions") params.set("view", view);
  const query = params.toString();
  return "/history" + (query ? `?${query}` : "");
}

const activeStatuses = new Set([
  "running",
  "paused",
  "pausing",
  "stopping",
  "dispatching",
  "pending",
]);

export function executionStatus(detail: unknown, fallback = "") {
  if (!detail || typeof detail !== "object") return fallback;
  const value = detail as Record<string, any>;
  return (
    value.occurrence?.status ??
    value.path?.status ??
    value.swarm?.status ??
    value.program?.status ??
    value.runs?.[0]?.status ??
    value.discoveries?.[0]?.status ??
    fallback
  );
}

export function shouldPollExecution(detail: unknown, fallback = "") {
  return isLiveExecution(executionStatus(detail, fallback));
}

export function validExecutionDetail(kind: string, value: unknown) {
  if (!value || typeof value !== "object") return false;
  const data = value as Record<string, unknown>;
  if (kind === "schedule") return !!data.occurrence;
  if (kind === "attention") return !!data.path;
  if (kind === "swarm") return !!data.swarm;
  if (kind === "chain" || kind === "loop") return !!data.program;
  if (kind === "run") return Array.isArray(data.runs) && data.runs.length === 1;
  return (
    kind === "discovery" &&
    Array.isArray(data.discoveries) &&
    data.discoveries.length === 1
  );
}

export function apertureLabels(record: any) {
  const decision = record?.extensions?.["oida.aperture"]?.decision;
  return {
    permission: decision?.outcome ?? "unknown",
    claim: decision?.claim_status ?? "undetermined",
  };
}

export function evidenceAccessState(status?: number) {
  if (status === 403) return "withheld";
  if (status === 404) return "unavailable";
  if (status === 410) return "expired or revoked";
  return "unknown";
}

export const isLiveExecution = (status?: string) =>
  activeStatuses.has(status ?? "");
