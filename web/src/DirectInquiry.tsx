import { useEffect, useState } from "react";
import { request } from "./api";
import {
  ModelChoice,
  Providers,
  useHarnesses,
  useOffers,
} from "./HarnessControls";
import { Operation } from "./HarnessHistory";
import {
  budgetProblem,
  harnessApi,
  keyOf,
  roleLabel,
  validQuestion,
  type Choice,
} from "./harness";
import { modelNames, type Account } from "./ListeningAccounts";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";
import { usePanelActive } from "./PanelActivity";

export function DirectInquiry({
  ids,
  change,
}: {
  ids: string[];
  change: (v: string[]) => void;
}) {
  const ctx = useHarnesses();
  const [selection, select] = useState<Choice<"reasoning"> | null>(null);
  const offers = useOffers("reasoning");
  const [question, setQuestion] = useState("");
  const [compare, setCompare] = useState(true);
  const [grant, setGrant] = useState("");
  const [operation, setOperation] = useState("");
  const action = usePrivateAction();
  const active = usePanelActive();
  const records = usePrivateRead({
    key: "inquiry-accounts:" + JSON.stringify(ids),
    enabled: !!ids.length,
    load: async (signal) => {
      const rows = [];
      for (const id of ids) {
        const data = await request<{
          record: { akousma_id: string; summary?: string };
          accounts?: Account[];
          record_sha256: string;
        }>("/api/owner/memory/" + encodeURIComponent(id), {
          signal,
          limit: 16 * 1024 * 1024,
          timeout: 75000,
        });
        if (
          data.record?.akousma_id !== id ||
          !/^[a-f0-9]{64}$/.test(data.record_sha256)
        )
          throw Error("Could not verify this account. Refresh Memory.");
        rows.push({
          id,
          sha256: data.record_sha256,
          summary: data.record.summary,
          models: modelNames(data.accounts).join(", "),
        });
      }
      return rows;
    },
  });
  const refs = records.value?.map(({ id, sha256 }) => ({ id, sha256 }));
  const task = compare && ids.length > 1 ? "synthesize" : "inquire";
  const signature = JSON.stringify([refs, selection, question, task]);
  useEffect(() => {
    if (!active || !records.value) setGrant("");
  }, [active, !!records.value]);
  const row =
    selection &&
    offers.find(
      (r) =>
        keyOf(r.capability.target) === keyOf(selection.target) &&
        r.efforts.includes(selection.effort),
    );
  const allowed = ctx?.allowances.find(
    (a) => a.harness_id === selection?.target.harness_id,
  );
  const ready =
    !!row &&
    !!refs &&
    !!ids.length &&
    validQuestion(question) &&
    !budgetProblem(allowed);
  const send = () => {
    if (action.busy || !selection || !ready || grant !== signature) return;
    setGrant("");
    setOperation("");
    void action.run(async (signal) => {
      const operation = crypto.randomUUID();
      setOperation(operation);
      try {
        await harnessApi(task, {
          signal,
          timeout: 940000,
          body: {
            operation,
            ...selection,
            records: refs,
            question: question.trim(),
            allow_external_text: true,
            allow_external_speech: true,
            allow_external_memory: true,
          },
        });
      } finally {
        void ctx?.usage.revalidate();
      }
    });
  };
  if (!ctx?.allowances.length && !operation) return null;
  return (
    <section className="h-band" aria-label="Direct inquiry">
      <h3>Ask about listening accounts</h3>
      <p>
        Choose up to nine records below, in citation order. Compare accounts
        from local and direct listeners, or ask about a single record.
      </p>
      {!!ids.length && (
        <>
          <Providers />
          <fieldset disabled={action.busy} onChange={() => setGrant("")}>
            <legend className="micro-label">
              Selected accounts · {ids.length} / 9
            </legend>
            {ids.map((id, i) => (
              <div className="h-line" key={id}>
                <div>
                  <strong>
                    A{i + 1} · {records.value?.[i]?.models || id}
                  </strong>
                  <div className="h-meta">{id}</div>
                  {records.value?.[i]?.summary}
                </div>
                <button
                  type="button"
                  aria-label={"Remove A" + (i + 1)}
                  onClick={() => {
                    setGrant("");
                    change(ids.filter((v) => v !== id));
                  }}
                >
                  Remove
                </button>
              </div>
            ))}
            {records.error && <p role="alert">{records.error.message}</p>}
            <ModelChoice
              role="reasoning"
              label="Reader"
              selection={selection}
              change={select}
            />
            {ids.length > 1 && (
              <label className="h-check">
                <input
                  type="checkbox"
                  checked={compare}
                  onChange={(e) => setCompare(e.target.checked)}
                />
                Compare agreements, disagreements and omissions across every
                account
              </label>
            )}
            <label>
              Question
              <textarea
                rows={2}
                maxLength={1800}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
              />
            </label>
            {question && !validQuestion(question) && (
              <small>Write a question without links or file paths.</small>
            )}
          </fieldset>
          <label className="h-check">
            <input
              disabled={!ready || action.busy}
              type="checkbox"
              checked={ready && grant === signature}
              onChange={(e) => setGrant(e.target.checked ? signature : "")}
            />
            Send my question and permitted machine accounts, including memory
            and possible speech content
            {selection
              ? " to " + roleLabel(selection.target, selection.effort)
              : ""}
            . No audio. The provider may retain text and use quota.
          </label>
          <div className="h-actions">
            <button
              type="button"
              className="primary"
              disabled={
                !ready || action.busy || grant !== signature || ctx?.action.busy
              }
              onClick={send}
            >
              {action.busy
                ? "Reading…"
                : task === "inquire"
                  ? "Ask reader"
                  : "Compare accounts"}
            </button>
            <small>
              Khipu saves a private answer. This request cannot start a move.
            </small>
          </div>
        </>
      )}
      {action.error && (
        <p role="alert">
          {action.error} · Check the operation before sending again.
        </p>
      )}
      {operation && (
        <Operation
          key={operation + String(action.busy)}
          operation={operation}
          expanded={!action.busy}
          label={
            action.busy ? "Check or cancel turn" : "Inquiry receipt and answer"
          }
        />
      )}
    </section>
  );
}
