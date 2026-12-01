import { useState } from "react";
import { useKhipu } from "./KhipuContext";
import { Toggle } from "./Toggle";
import { StatusChip } from "./ui";
import type { RelisteningStep, RelisteningSettings } from "./ReasoningPanel";

export function RelisteningPanel() {
  const {
    reasoning: config,
    setReasoning: setConfig,
    flushReasoning,
    catalog,
    syncStatus,
    dirtyReasoning,
  } = useKhipu();
  const [notice, setNotice] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);

  const rawRelistening = config?.relistening;
  const initialSteps: RelisteningStep[] =
    rawRelistening?.steps && rawRelistening.steps.length > 0
      ? rawRelistening.steps
      : (rawRelistening?.modalities || ["deep"]).map((m, idx) => ({
          id: `pass-${idx + 1}`,
          route_preset: m,
          context_policy: "independent" as const,
        }));

  const value: RelisteningSettings = {
    enabled: rawRelistening?.enabled ?? false,
    modalities:
      rawRelistening?.modalities || initialSteps.map((s) => s.route_preset),
    steps: initialSteps,
  };

  function updateSteps(newSteps: RelisteningStep[]) {
    const clamped = newSteps.slice(0, 7);
    const updated: RelisteningSettings = {
      ...value,
      steps: clamped,
      modalities: clamped.map((s) => s.route_preset),
    };
    setConfig((c) => (c ? { ...c, relistening: updated } : c));
    setNotice("");
  }

  function patch(v: Partial<RelisteningSettings>) {
    setConfig((c) => (c ? { ...c, relistening: { ...value, ...v } } : c));
    setNotice("");
  }

  function addStep() {
    if (value.steps && value.steps.length >= 7) return;
    const currentSteps = value.steps || [];
    const defaultRoute = catalog.routes[0]?.id || "basic";
    const newStep: RelisteningStep = {
      id: `pass-${crypto.randomUUID()}`,
      route_preset: defaultRoute,
      context_policy: "independent",
    };
    updateSteps([...currentSteps, newStep]);
  }

  function removeStep(index: number) {
    const currentSteps = value.steps || [];
    if (currentSteps.length <= 1) return;
    const next = currentSteps.filter((_, i) => i !== index);
    updateSteps(next);
  }

  function duplicateStep(index: number) {
    const currentSteps = value.steps || [];
    if (currentSteps.length >= 7) return;
    const source = currentSteps[index];
    const copy: RelisteningStep = {
      ...source,
      id: `pass-${crypto.randomUUID()}`,
    };
    const next = [
      ...currentSteps.slice(0, index + 1),
      copy,
      ...currentSteps.slice(index + 1),
    ];
    updateSteps(next);
  }

  function moveStep(index: number, direction: -1 | 1) {
    const currentSteps = value.steps || [];
    const target = index + direction;
    if (target < 0 || target >= currentSteps.length) return;
    const reordered = [...currentSteps];
    const temp = reordered[index];
    reordered[index] = reordered[target];
    reordered[target] = temp;
    updateSteps(reordered);
  }

  function updateStep(index: number, changes: Partial<RelisteningStep>) {
    const currentSteps = value.steps || [];
    const updated = currentSteps.map((step, i) =>
      i === index ? { ...step, ...changes } : step,
    );
    updateSteps(updated);
  }

  async function save() {
    setBusy(true);
    setError("");
    try {
      await flushReasoning();
      setNotice("Saved for new listening paths.");
      window.dispatchEvent(new Event("situated-settings-changed"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const steps = value.steps || [];

  return (
    <details className="situated-subsection relistening-settings">
      <summary>
        <h3 id="relistening-title">Re-listening Sequence</h3>
        <StatusChip active={value.enabled}>
          {!config
            ? "Loading"
            : value.enabled
              ? `On · ${steps.map((s) => s.route_preset).join(" → ") || "No steps"}`
              : "Off"}
        </StatusChip>
      </summary>
      {!config ? (
        <p className="source-detail">
          {error || "Loading comparative listening settings…"}
        </p>
      ) : (
        <>
          <Toggle
            label="Re-listen after the initial listening"
            detail="Execute ordered re-listening passes on the immutable retained excerpt"
            checked={value.enabled}
            onChange={(enabled) => patch({ enabled })}
          />
          <p className="source-detail relistening-note">
            Re-listening operates strictly on the immutable retained excerpt
            while preserved or within its active temporary buffer. If audio was
            not preserved or the buffer has expired, re-listening is refused and
            never silently recaptured.
          </p>

          {value.enabled && (
            <div className="relistening-sequence-builder">
              <div className="relistening-row">
                <span className="source-detail relistening-count">
                  Re-listening passes ({steps.length} of 7)
                </span>
                <button
                  type="button"
                  onClick={addStep}
                  disabled={steps.length >= 7}
                  className="relistening-add"
                >
                  + Add pass
                </button>
              </div>

              <div className="relistening-steps-list">
                {steps.map((step, idx) => (
                  <div key={step.id || idx} className="relistening-step-card">
                    <div className="relistening-row">
                      <strong className="relistening-pass">
                        Pass #{idx + 1}
                      </strong>
                      <div className="relistening-step-tools">
                        <button
                          type="button"
                          title="Move up"
                          disabled={idx === 0}
                          onClick={() => moveStep(idx, -1)}
                          className="relistening-tool"
                        >
                          ↑
                        </button>
                        <button
                          type="button"
                          title="Move down"
                          disabled={idx === steps.length - 1}
                          onClick={() => moveStep(idx, 1)}
                          className="relistening-tool"
                        >
                          ↓
                        </button>
                        <button
                          type="button"
                          title="Duplicate"
                          disabled={steps.length >= 7}
                          onClick={() => duplicateStep(idx)}
                          className="relistening-tool"
                        >
                          ⧉
                        </button>
                        <button
                          type="button"
                          title="Remove"
                          disabled={steps.length <= 1}
                          onClick={() => removeStep(idx)}
                          className="relistening-tool"
                        >
                          ✕
                        </button>
                      </div>
                    </div>

                    <div className="relistening-step-grid">
                      <div>
                        <label className="relistening-label">
                          Route Preset:
                        </label>
                        <select
                          aria-label={`Pass ${idx + 1} route`}
                          value={step.route_preset}
                          onChange={(e) =>
                            updateStep(idx, { route_preset: e.target.value })
                          }
                          className="relistening-field"
                        >
                          {catalog.routes.map((r) => (
                            <option key={r.id} value={r.id}>
                              {r.name}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <label className="relistening-label">Model:</label>
                        <select
                          aria-label={`Pass ${idx + 1} model`}
                          value={
                            step.audio_model
                              ? `audio:${step.audio_model.deployment_id}`
                              : step.model_id || ""
                          }
                          onChange={(e) => {
                            const val = e.target.value;
                            if (!val) {
                              updateStep(idx, {
                                model_id: null,
                                audio_model: null,
                              });
                            } else if (val.startsWith("audio:")) {
                              const found = catalog.models.find(
                                (m) =>
                                  m.audio_model &&
                                  `audio:${m.audio_model.deployment_id}` ===
                                    val,
                              );
                              updateStep(idx, {
                                model_id: null,
                                audio_model: found?.audio_model || null,
                              });
                            } else {
                              updateStep(idx, {
                                model_id: val,
                                audio_model: null,
                              });
                            }
                          }}
                          className="relistening-field"
                        >
                          <option value="">Inherit initial model</option>
                          {catalog.models.map((m) => {
                            const optVal = m.audio_model
                              ? `audio:${m.audio_model.deployment_id}`
                              : m.id;
                            const qualBadge = m.qualification_level
                              ? ` [${m.qualification_level}]`
                              : "";
                            return (
                              <option
                                key={optVal}
                                value={optVal}
                                disabled={!m.available}
                              >
                                {m.name}
                                {qualBadge}
                                {!m.available ? " — unavailable" : ""}
                              </option>
                            );
                          })}
                        </select>
                        {(() => {
                          const currentModel = catalog.models.find((m) =>
                            step.audio_model
                              ? m.audio_model &&
                                m.audio_model.provider_id ===
                                  step.audio_model.provider_id &&
                                m.audio_model.deployment_id ===
                                  step.audio_model.deployment_id
                              : m.id === step.model_id,
                          );
                          if (!currentModel) return null;
                          return (
                            <small className="source-detail relistening-qualification">
                              Qualification:{" "}
                              <strong>
                                {currentModel.qualification_level ||
                                  "unqualified"}
                              </strong>
                              {currentModel.input_representation
                                ?.sample_rate_hz &&
                                currentModel.input_representation?.channels &&
                                ` · ${currentModel.input_representation.sample_rate_hz}Hz (${currentModel.input_representation.channels === 2 ? "Stereo" : "Mono"})`}
                            </small>
                          );
                        })()}
                      </div>

                      <div>
                        <label className="relistening-label">
                          Context Policy:
                        </label>
                        <select
                          aria-label={`Pass ${idx + 1} context`}
                          value={step.context_policy}
                          onChange={(e) =>
                            updateStep(idx, {
                              context_policy: e.target.value as
                                "independent" | "informed",
                            })
                          }
                          className="relistening-field"
                        >
                          <option value="independent">
                            Independent (isolated context)
                          </option>
                          <option value="informed">
                            Informed (includes earlier records)
                          </option>
                        </select>
                      </div>
                    </div>

                    <div className="relistening-focus">
                      <label className="relistening-label">
                        Focus / Guidance (optional):
                      </label>
                      <input
                        aria-label={`Pass ${idx + 1} focus`}
                        maxLength={4096}
                        type="text"
                        placeholder="e.g. Focus on low-frequency rumble or distinct events"
                        value={step.focus || ""}
                        onChange={(e) =>
                          updateStep(idx, { focus: e.target.value || null })
                        }
                        className="relistening-field"
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <small className="source-detail relistening-limit">
            Re-listening sequences reuse the exact immutable source excerpt up
            to 60 seconds. Same-mode/different-model and
            same-model/different-mode comparisons are fully supported.
          </small>

          <div className="control-actions relistening-actions">
            <button disabled={busy || !steps.length} onClick={save}>
              Save sequence
            </button>
            <StatusChip tone="muted">
              {syncStatus || (dirtyReasoning ? "Unsaved changes" : "Saved ✓")}
            </StatusChip>
            {notice && <span role="status">{notice}</span>}
          </div>
          {error && <p role="alert">{error}</p>}
        </>
      )}
    </details>
  );
}
