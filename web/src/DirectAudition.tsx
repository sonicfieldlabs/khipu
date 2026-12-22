import { useEffect, useState } from "react";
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
  readWav,
  roleLabel,
  validQuestion,
  type Choice,
} from "./harness";
import { historyUrl } from "./historyState";
import { usePanelActive } from "./PanelActivity";
import { usePrivateAction, usePrivateResult } from "./usePrivateRead";

type Listener = Choice<"listening">;
type AuditionResult = {
  record_id?: string;
  receipt: {
    effective_model: string;
    audio: { submitted_sha256: string };
    usage?: { totalTokens?: number };
  };
  report: {
    features: {
      category: string;
      claim: { statement: string; confidence: string };
    }[];
    limitations: string[];
  };
};
export function DirectAudition({ saved }: { saved: (id: string) => void }) {
  const ctx = useHarnesses();
  const active = usePanelActive();
  const offers = useOffers("listening");
  const [clip, setClip] = useState<Awaited<ReturnType<typeof readWav>>>();
  const [fileKey, setFileKey] = useState(0);
  const [question, setQuestion] = useState("");
  const [listeners, setListeners] = useState<(Listener | null)[]>([null]);
  const [remember, setRemember] = useState(false);
  const [permission, setPermission] = useState(false);
  const [operations, setOperations] = useState<string[]>([]);
  const result = usePrivateResult<AuditionResult[]>();
  const file = usePrivateAction(),
    send = usePrivateAction();
  useEffect(() => {
    function clear() {
      setClip(undefined);
      setQuestion("");
      setPermission(false);
      setFileKey((k) => k + 1);
      setRemember(false);
    }
    const hide = () => {
      if (document.visibilityState === "hidden") clear();
    };
    if (!active) clear();
    window.addEventListener("khipu-workspace-change", clear);
    document.addEventListener("visibilitychange", hide);
    return () => {
      window.removeEventListener("khipu-workspace-change", clear);
      document.removeEventListener("visibilitychange", hide);
    };
  }, [active]);
  if (!ctx || (!ctx.allowances.length && !operations.length)) return null;
  const selected = listeners.filter((s): s is Listener => !!s);
  const problem = () => {
    if (!clip) return "Choose one WAV excerpt";
    if (
      selected.length !== listeners.length ||
      selected.some(
        (s) =>
          !offers.some(
            (r) =>
              keyOf(r.capability.target) === keyOf(s.target) &&
              r.efforts.includes(s.effort),
          ),
      )
    )
      return "Select a discovered listener and effort for every pass";
    if (
      new Set(selected.map((s) => keyOf(s.target) + ":" + s.effort)).size !==
      selected.length
    )
      return "Choose distinct listeners or efforts";
    if (question.trim() && !validQuestion(question))
      return "Remove paths and links from the question";
    for (const s of selected) {
      const id = s.target.harness_id,
        n = selected.filter((v) => v.target.harness_id === id).length;
      const issue = budgetProblem(
        ctx.allowances.find((a) => a.harness_id === id),
        n,
        n * clip.ms,
      );
      if (issue) return issue;
    }
    return "";
  };
  const blocked = problem();
  const run = () => {
    if (!permission || blocked || !clip || send.busy) return;
    setPermission(false);
    result.clear();
    setOperations([]);
    void send.run(async (signal) => {
      const reports: AuditionResult[] = [];
      try {
        for (const { target, effort } of selected) {
          signal.throwIfAborted();
          const operation = crypto.randomUUID();
          setOperations((v) => [...v, operation]);
          const answer = await harnessApi<AuditionResult>(
            target.harness_id + "/listen",
            {
              signal,
              timeout: 940000,
              body: {
                operation,
                target,
                effort,
                remember,
                allow_external_audio: true,
                wav_base64: clip.base64,
                external: {
                  kind: "file",
                  ref: "sha256:" + clip.hash,
                  speech: true,
                  text: !!question.trim(),
                },
                ...(question.trim() ? { focus_question: question.trim() } : {}),
              },
            },
          );
          signal.throwIfAborted();
          if (
            reports.length &&
            reports[0].receipt.audio.submitted_sha256 !==
              answer.receipt.audio.submitted_sha256
          )
            throw Error("The submitted excerpts differ. Review the receipts.");
          reports.push(answer);
          result.retain([...reports]);
          if (answer.record_id) saved(answer.record_id);
        }
      } finally {
        void ctx.usage.revalidate();
      }
    });
  };
  return (
    <details className="h-band">
      <summary>Direct WAV listening · one or more independent passes</summary>
      <p>
        Use the same excerpt for up to four passes. Each listener starts fresh.
        No earlier answer travels with the audio. The Run button below still
        controls the Stack configuration.
      </p>
      <Providers />
      <fieldset disabled={send.busy} onChange={() => setPermission(false)}>
        <legend className="micro-label">One excerpt</legend>
        <label>
          WAV · 16-bit PCM · mono or stereo · 8–48 kHz · up to 60 s and 12 MB
          <input
            key={fileKey}
            type="file"
            accept=".wav,audio/wav"
            onChange={(e) => {
              const chosen = e.target.files?.[0];
              file.cancel();
              setClip(undefined);
              result.clear();
              if (chosen)
                void file.run(async (signal) => {
                  const data = await readWav(chosen);
                  if (!signal.aborted) setClip(data);
                });
            }}
          />
        </label>
        {file.error && <p role="alert">{file.error}</p>}
        {clip && (
          <p className="h-meta">
            {clip.ms / 1000} s · {clip.rate} Hz · {clip.channels} ch · SHA-256{" "}
            {clip.hash}
          </p>
        )}
        <label>
          Focus question (optional)
          <input
            maxLength={1800}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
        </label>
        {listeners.map((selection, i) => (
          <ModelChoice
            key={i}
            label={"Listener " + (i + 1)}
            role="listening"
            selection={selection}
            change={(value) =>
              setListeners(listeners.map((s, n) => (n === i ? value : s)))
            }
          />
        ))}
        <div className="h-actions">
          <button
            type="button"
            disabled={listeners.length >= 4}
            onClick={() => {
              setListeners([...listeners, null]);
              setPermission(false);
            }}
          >
            Add listener
          </button>
          {listeners.length > 1 && (
            <button
              type="button"
              onClick={() => {
                setListeners(listeners.slice(0, -1));
                setPermission(false);
              }}
            >
              Remove last listener
            </button>
          )}
        </div>
        <label className="h-check">
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => setRemember(e.target.checked)}
          />
          Save each account in private Memory for comparison. Khipu keeps no WAV
          here.
        </label>
      </fieldset>
      {blocked ? (
        <p className="meta">{blocked}</p>
      ) : (
        <label className="h-check">
          <input
            type="checkbox"
            checked={permission}
            disabled={send.busy}
            onChange={(e) => setPermission(e.target.checked)}
          />
          Send this audio, including possible voices
          {question.trim() ? " and my question" : ""}, to{" "}
          {selected.map((s) => roleLabel(s.target, s.effort)).join(" and ")}.
          Providers may retain submissions and use quota.
        </label>
      )}
      <div className="h-actions">
        <button
          type="button"
          className="primary"
          disabled={send.busy || !!blocked || !permission || ctx.action.busy}
          onClick={run}
        >
          {send.busy
            ? "Listening…"
            : "Send " +
              listeners.length +
              (listeners.length === 1 ? " pass" : " passes")}
        </button>
        {send.busy && (
          <button type="button" onClick={send.cancel}>
            Stop sequence
          </button>
        )}
      </div>
      <small>
        Stay here until completion. Leaving stops pending passes. An interrupted
        turn may still use quota. Check History before sending again. Transient
        reports clear after 30 seconds.
      </small>
      {send.error && (
        <p role="alert">
          {send.error} · Sequence stopped. Check receipts before resubmitting.
        </p>
      )}
      <div className="h-columns">
        {operations.map((op, i) => {
          const r = result.value?.[i];
          return (
            <div key={op}>
              <Operation
                operation={op}
                label={"Pass " + (i + 1) + " · receipt"}
              />
              {r && (
                <div className="h-result">
                  <h4>{r.receipt.effective_model}</h4>
                  {r.report.features.map((f, j) => (
                    <p key={j}>
                      <small>
                        {f.category} · {f.claim.confidence}
                      </small>
                      <br />
                      {f.claim.statement}
                    </p>
                  ))}
                  <strong>Listening limits</strong>
                  {r.report.limitations.map((l, j) => (
                    <p key={j}>{l}</p>
                  ))}
                  {r.record_id && (
                    <a href={historyUrl("records", { record: r.record_id })}>
                      Open saved account
                    </a>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </details>
  );
}
