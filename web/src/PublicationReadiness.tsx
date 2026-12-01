import { useState } from "react";
import { request } from "./api";
import { usePrivateRead } from "./usePrivateRead";

export interface ReadinessReport {
  contract: "centaur/readiness-report/v1";
  run_id: string;
  run_status: string;
  readiness: "ready" | "not_ready";
  /** Which checks stand between this case and publication. */
  blocking_checks: string[];
  /** The paper's four levels. */
  reproducibility_level:
    "inspectable" | "replayable" | "rerunnable" | "reproducible_result";
  reproducibility_levels: string[];
  reproducibility_reason: string;
  checks: {
    retention_integrity: {
      passed: boolean;
      reason: string;
      requested_mode?: string | null;
      effective_mode?: string | null;
      receipt_status?: string | null;
      retained_clip_id?: string | null;
      available_until?: string | null;
    };
    aperture_registers: {
      passed: boolean;
      registers: Record<string, string>;
      unrecorded: string[];
      reason: string;
    };
    disclosure: {
      passed: boolean;
      leaked_fields: string[];
      omitted_fields: string[];
      reason: string;
    };
    grant: {
      passed: boolean;
      /** False when no store could answer: an unchecked grant is not a grant. */
      checked: boolean;
      state: string;
      fields: string[];
      reason: string;
      record_id?: string | null;
    };
  };
  publishes_nothing: boolean;
  timestamp: string;
}

export function PublicationReadinessBadge({ runId }: { runId: string }) {
  const [open, setOpen] = useState(false);
  const retained = usePrivateRead<ReadinessReport>({
    key: `readiness:${runId}`,
    enabled: open,
    load: (signal) =>
      request(
        `/api/owner/observatory/readiness-report/${encodeURIComponent(runId)}`,
        { signal, fallback: "Readiness audit unavailable" },
      ),
  });
  const report = retained.value;
  const loading = retained.loading;
  const error = retained.error?.message;

  return (
    <div className="publication-readiness-panel">
      <div className="publication-readiness-head">
        <div className="acoustics-inline">
          <span className="source-detail">Publication readiness</span>
        </div>
        <button
          className="link-button publication-readiness-toggle"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
        >
          {open ? "Hide readiness audit ▲" : "Inspect readiness audit ▼"}
        </button>
      </div>

      {open && (
        <div className="publication-readiness-body">
          {loading && (
            <p className="source-detail">Reading this run\u2019s receipts…</p>
          )}
          {error && (
            <p role="alert" className="error-banner">
              Audit unavailable: {error}
            </p>
          )}
          {report && (
            <>
              <p className="source-detail">
                {report.readiness === "ready"
                  ? "Every check this audit can make passes."
                  : `Blocked by: ${report.blocking_checks.join(", ")}.`}{" "}
                Reproducibility:{" "}
                <strong>
                  {report.reproducibility_level.replace("_", " ")}
                </strong>
                . {report.reproducibility_reason}
              </p>

              <dl className="readiness-checks">
                <div>
                  <dt>Retention</dt>
                  <dd>
                    {report.checks.retention_integrity.receipt_status ??
                      "no receipt"}
                    {report.checks.retention_integrity.retained_clip_id
                      ? ` · clip ${report.checks.retention_integrity.retained_clip_id}`
                      : ""}
                    <small>{report.checks.retention_integrity.reason}</small>
                  </dd>
                </div>
                <div>
                  <dt>Aperture registers</dt>
                  <dd>
                    {Object.entries(report.checks.aperture_registers.registers)
                      .map(
                        ([kind, state]) =>
                          `${kind.replace("_", " ")}: ${state}`,
                      )
                      .join(" · ") || "none resolved"}
                    <small>{report.checks.aperture_registers.reason}</small>
                  </dd>
                </div>
                <div>
                  <dt>Disclosure</dt>
                  <dd>
                    {report.checks.disclosure.leaked_fields.length
                      ? `${report.checks.disclosure.leaked_fields.length} private field names present`
                      : "no private field name in this payload"}
                    <small>{report.checks.disclosure.reason}</small>
                  </dd>
                </div>
                <div>
                  <dt>Grant</dt>
                  <dd>
                    {report.checks.grant.checked
                      ? `${report.checks.grant.state}${
                          report.checks.grant.fields.length
                            ? ` · ${report.checks.grant.fields.join(", ")}`
                            : ""
                        }`
                      : "not checked"}
                    <small>{report.checks.grant.reason}</small>
                  </dd>
                </div>
              </dl>

              <p className="source-detail">
                This report publishes nothing. It reads the run and asks
                Akousmata what is granted for the record.
              </p>
            </>
          )}
        </div>
      )}
    </div>
  );
}
