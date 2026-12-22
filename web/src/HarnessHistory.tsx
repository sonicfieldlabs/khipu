import { useState } from "react";
import { Balance, useUsage } from "./HarnessControls";
import { harnessApi, roleLabel, type Job } from "./harness";
import { historyUrl } from "./historyState";
import { usePrivateRead, usePrivateAction } from "./usePrivateRead";
import { useLocalControls } from "./useLocalControls";

type Report = {
  summary?: string;
  candidate_id?: string;
  rationale?: string;
  limitations?: string[];
  agreements?: string[];
  disagreements?: string[];
  omissions?: string[];
  evidence?: string[];
};
type Result = { report: Report; accounts: Record<string, string> };
type Receipt = {
  status: string;
  record_id?: string | null;
  receipt?: {
    requested: Job["requested"];
    effective_model?: string;
    effort?: string;
    error?: string;
    text?: { task: string };
    audio?: { submitted_sha256: string; frames: number; sample_rate: number };
    usage?: { totalTokens?: number };
    memory_requested?: boolean;
  };
};
function Answer({ operation }: { operation: string }) {
  const answer = usePrivateRead<Result>({
    key: "direct-answer:" + operation,
    load: (signal) =>
      harnessApi("jobs/" + encodeURIComponent(operation) + "/answer", {
        signal,
      }),
  });
  if (!answer.value)
    return (
      <p role="status">
        {answer.error?.message || "Checking access to the source accounts…"}
      </p>
    );
  const { report, accounts } = answer.value;
  return (
    <div className="h-result">
      {report.candidate_id && (
        <p>
          <strong>Proposed choice · {report.candidate_id}</strong>
        </p>
      )}
      <p>{report.summary ?? report.rationale}</p>
      {(
        ["agreements", "disagreements", "omissions", "limitations"] as const
      ).map(
        (k) =>
          report[k] && (
            <div key={k}>
              <strong>{k[0].toUpperCase() + k.slice(1)}</strong>
              {report[k].length ? (
                <ul>
                  {report[k].map((v, i) => (
                    <li key={i}>{v}</li>
                  ))}
                </ul>
              ) : (
                <p>None reported</p>
              )}
            </div>
          ),
      )}
      <div className="h-actions">
        {Object.entries(accounts).map(([label, id]) => (
          <a key={label} href={historyUrl("records", { record: id })}>
            {label} · {id}
            {report.evidence?.includes(label) ? " · cited" : ""}
          </a>
        ))}
      </div>
      <small>
        Interpretation of account text. Agreement alone cannot establish
        accuracy.
      </small>
    </div>
  );
}

export function Operation({
  operation,
  label = "Inspect receipt",
  expanded = false,
}: {
  operation: string;
  label?: string;
  expanded?: boolean;
}) {
  const [open, setOpen] = useState(expanded);
  const local = useLocalControls();
  const path = "jobs/" + encodeURIComponent(operation);
  const action = usePrivateAction();
  const read = usePrivateRead<Receipt>({
    key: "direct-job:" + operation,
    enabled: open && local,
    load: (signal) => harnessApi(path, { signal }),
    interval: (v) => (v?.receipt ? 15000 : 3000),
  });
  const r = read.value?.receipt;
  const status = read.value?.status;
  if (!local) return null;
  return (
    <details
      className="h-band"
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>{label}</summary>
      {open && (
        <>
          <div className="h-meta">
            {operation} · {status?.replaceAll("_", " ") ?? "checking"}
          </div>
          {read.error && (
            <p role="alert">
              {read.error.message} · Check History before submitting again.
            </p>
          )}
          {status === "unknown_remote_outcome" && (
            <p className="h-warning">
              Submission unconfirmed. The reservation is held. Do not replay
              this operation.
            </p>
          )}
          {status && ["reserved", "dispatching"].includes(status) && (
            <button
              type="button"
              disabled={action.busy}
              onClick={() =>
                void action.run(async (signal) => {
                  await harnessApi(path + "/cancel", {
                    method: "POST",
                    signal,
                  });
                  await read.revalidate();
                })
              }
            >
              Request cancellation
            </button>
          )}
          {action.error && <p role="alert">{action.error}</p>}
          {r && (
            <>
              <p>
                Requested · {roleLabel(r.requested, r.effort)}
                <br />
                Reported · {r.effective_model || "unconfirmed"} ·{" "}
                {r.usage?.totalTokens != null
                  ? r.usage.totalTokens + " tokens"
                  : "usage unavailable"}
              </p>
              <div className="h-meta">
                {r.requested.deployment_id}
                {r.audio && " · submitted WAV " + r.audio.submitted_sha256}
              </div>
              {r.error && <p role="alert">{r.error}</p>}
              {r.text && status === "complete" && (
                <Answer operation={operation} />
              )}
              {r.audio &&
                status === "complete" &&
                (read.value?.record_id ? (
                  <a
                    href={historyUrl("records", {
                      record: read.value.record_id,
                    })}
                  >
                    Open listening account
                  </a>
                ) : (
                  <small>
                    {r.memory_requested
                      ? "Saved account unavailable"
                      : "Transient report · only this receipt was kept"}
                  </small>
                ))}
            </>
          )}
        </>
      )}
    </details>
  );
}
export function HarnessHistory() {
  const usage = useUsage();
  const [count, setCount] = useState(6);
  const [lookup, setLookup] = useState("");
  const [operation, setOperation] = useState("");
  const { allowances = [], jobs = [] } = usage.value ?? {};
  if (!jobs.length && !allowances.length && !usage.error) return null;
  return (
    <section className="h-band" aria-label="Direct model activity">
      <h3>Direct model activity</h3>
      {usage.error && <p role="alert">{usage.error.message}</p>}
      {allowances.map((a) => (
        <div key={a.provider} className="h-line">
          <strong>{a.provider}</strong>
          <Balance value={a} />
        </div>
      ))}
      <small>
        Station limits · recent operations in this workspace. Opening a report
        rechecks access.
      </small>
      {jobs.slice(0, count).map((j) => (
        <Operation
          key={j.operation}
          operation={j.operation}
          label={[
            new Date(j.updated * 1000).toLocaleString(),
            j.task || j.requested.role,
            roleLabel(j.requested, j.effort),
            j.status.replaceAll("_", " "),
            j.effective_model
              ? "reported " + j.effective_model
              : "model unconfirmed",
            j.audio_ms ? j.audio_ms / 1000 + " s audio" : "text only",
            j.tokens != null ? j.tokens + " tokens" : "",
          ]
            .filter(Boolean)
            .join(" · ")}
        />
      ))}
      <div className="h-actions">
        {count < jobs.length && (
          <button type="button" onClick={() => setCount(count + 10)}>
            Older operations
          </button>
        )}
        <button type="button" onClick={() => void usage.revalidate()}>
          Refresh receipts
        </button>
      </div>
      <details>
        <summary>Find by operation ID</summary>
        <label>
          Operation ID
          <input
            maxLength={160}
            value={lookup}
            onChange={(e) => {
              setLookup(e.target.value);
              setOperation("");
            }}
          />
        </label>
        <button
          type="button"
          disabled={!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,159}$/.test(lookup)}
          onClick={() => setOperation(lookup)}
        >
          Look up receipt
        </button>
        {operation && (
          <Operation key={operation} operation={operation} expanded />
        )}
      </details>
    </section>
  );
}
