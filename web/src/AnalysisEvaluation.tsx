import { useState } from "react";
import type { Sound } from "./AudioLibrary";
import { api, type Catalog } from "./analysisApi";
import { usePrivateAction, usePrivateResult } from "./usePrivateRead";
import { DeploymentDetail } from "./SpecialistControls";

export function Evaluation({
  catalog,
  asset,
  sounds,
}: {
  catalog: Catalog;
  asset: string;
  sounds: Sound[];
}) {
  const action = usePrivateAction();
  const result = usePrivateResult<any>();
  const [task, setTask] = useState("aesthetics");
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [threshold, setThreshold] = useState("");
  const [reference, setReference] = useState("");
  const [aligned, setAligned] = useState(false);
  const [grant, setGrant] = useState(false);
  const speech = task === "speech_quality";
  const deployments =
    catalog.evaluations.find((t) => t.id === task)?.deployments ?? [];
  const chosen = deployments.find((d) => d.id === model);
  const value = result.value;
  function run() {
    result.clear();
    setGrant(false);
    const body = {
      task,
      model_id: model,
      asset_id: asset,
      consent_granted: grant,
      ...(speech
        ? {
            ...(threshold !== "" ? { threshold: Number(threshold) } : {}),
            ...(reference
              ? {
                  reference_asset_id: reference,
                  aligned,
                  metrics: ["snr", "si_sdr"],
                }
              : {}),
          }
        : prompt.trim()
          ? { prompt: prompt.trim() }
          : {}),
    };
    void action.run(async (signal) => {
      const receipt = await api("/evaluate", { signal, body, timeout: 335000 });
      signal.throwIfAborted();
      result.retain(receipt);
    });
  }
  return (
    <details>
      <summary>Evaluate an excerpt · up to 10 seconds</summary>
      <p>
        These estimates stay separate from listening evidence. Triage suggests a
        review and never removes audio.
      </p>
      <fieldset disabled={action.busy} className="listening-options">
        <label>
          Evaluation
          <select
            value={task}
            onChange={(e) => {
              setTask(e.target.value);
              setModel("");
              setGrant(false);
              result.clear();
            }}
          >
            <option value="aesthetics">Audiobox aesthetics</option>
            <option value="speech_quality">Speech quality</option>
          </select>
        </label>
        <label>
          Judge deployment
          <select
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setGrant(false);
              result.clear();
            }}
          >
            <option value="">Choose a deployment</option>
            {deployments.map((d) => (
              <option key={d.id} value={d.id} disabled={!d.available}>
                {d.id}
                {d.available ? "" : " · unavailable"}
              </option>
            ))}
            <option value="mock">Simulated judge</option>
          </select>
        </label>
        {chosen && <DeploymentDetail row={chosen} />}
        {speech ? (
          <>
            <label>
              Optional review threshold
              <input
                type="number"
                min={0}
                max={5}
                step={0.1}
                value={threshold}
                onChange={(e) => setThreshold(e.target.value)}
              />
            </label>
            <label>
              Optional aligned reference
              <select
                value={reference}
                onChange={(e) => {
                  setReference(e.target.value);
                  setAligned(false);
                }}
              >
                <option value="">No reference</option>
                {reference &&
                  !sounds.some((s) => "library:" + s.key === reference) && (
                    <option value={reference}>{reference}</option>
                  )}
                {sounds
                  .filter((s) => "library:" + s.key !== asset)
                  .map((s) => (
                    <option key={s.key} value={"library:" + s.key}>
                      {s.title}
                    </option>
                  ))}
              </select>
            </label>
            {reference && (
              <label>
                <input
                  type="checkbox"
                  checked={aligned}
                  onChange={(e) => setAligned(e.target.checked)}
                />
                Aligned for SNR and SI-SDR
              </label>
            )}
          </>
        ) : (
          <label>
            Optional similarity prompt
            <input
              maxLength={500}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
          </label>
        )}
        <label>
          <input
            type="checkbox"
            checked={grant}
            onChange={(e) => setGrant(e.target.checked)}
          />
          I authorize this evaluation
        </label>
        <button
          type="button"
          disabled={
            !grant ||
            (!chosen?.available && model !== "mock") ||
            !!(speech && reference && !aligned)
          }
          onClick={run}
        >
          Evaluate
        </button>
      </fieldset>
      {action.error && <p role="alert">{action.error}</p>}
      {value && (
        <article>
          <h4>
            {value.mock ? "Simulated evaluation" : "Evaluation"} · {value.task}{" "}
            · {value.outcome ?? value.status}
          </h4>
          <p>
            {value.model_id} · {value.revision}{" "}
            {value.recommendation && " · " + value.recommendation}
          </p>
          {value.scores?.map((row: Record<string, unknown>, i: number) => (
            <p key={i}>
              {Object.entries(row)
                .filter(([, v]) => typeof v === "number")
                .map(([k, v]) => k + " " + (v as number).toFixed(3))
                .join(" · ")}
            </p>
          ))}
          {value.prompt_similarity && (
            <p>
              Prompt similarity ·{" "}
              {value.prompt_similarity.cosine?.toFixed(3) ??
                value.prompt_similarity.status}
            </p>
          )}
          {value.metrics_db && (
            <p>
              {Object.entries(value.metrics_db)
                .map(
                  ([k, v]) =>
                    k +
                    " " +
                    (typeof v === "number"
                      ? v.toFixed(2) + " dB"
                      : "undetermined"),
                )
                .join(" · ")}
            </p>
          )}
          {value.limitations?.map((line: string) => (
            <p key={line}>{line}</p>
          ))}
          <details>
            <summary>Evaluation receipt</summary>
            <pre>{JSON.stringify(value, null, 2)}</pre>
          </details>
        </article>
      )}
    </details>
  );
}
