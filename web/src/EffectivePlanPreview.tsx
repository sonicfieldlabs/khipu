import { roleLabel } from "./harness";
import { useEffect, useState } from "react";
import { scoped } from "./api";
import { useStackVisible } from "./useKhipuFeed";
import {
  canPreviewPlan,
  type HarnessTarget,
  type Options,
} from "./khipuSettings";

const api = scoped(
  "/api/owner/control",
  "The plan preview could not be calculated",
);

export type PlanPreview = {
  contract: "centaur/plan-preview/v1";
  status: "admissible" | "refused";
  refusal_reasons: string[];
  harnesses?: {
    listening?: HarnessTarget<"listening">;
    reasoning?: HarnessTarget<"reasoning">;
    decision?: HarnessTarget<"decision">;
  };
  source_window: {
    kind: string;
    ref: string;
    label: string;
    start_seconds: number;
    seconds: number;
    duration: number;
  };
  aperture?: Record<string, unknown> | null;
  model_route: {
    route_preset: string;
    listening_mode: string | null;
    model_id: string | null;
    audio_model?: Record<string, unknown> | null;
    deployment_owner: string;
    catalogue_state: "listed" | "available_in_runtime" | "unverified";
    /** Null where a preview cannot answer: qualification and use are not its business. */
    states: {
      listed: boolean | null;
      available_in_runtime: boolean;
      qualified_for_task: boolean | null;
      used_in_case: boolean | null;
    };
    states_note: string;
  };
  effective_retention: {
    contract: string;
    effective_mode: "preserve" | "temp_buffer" | "do_not_preserve";
    location_class: string;
    ttl_seconds?: number | null;
    status: string;
    reason?: string;
  };
  reasoning: {
    enabled: boolean;
    provider_id: string;
    model_id: string | null;
    context: string;
    authority_mode: string;
  };
  generation: {
    mode: string;
    model: string;
    edit: string;
    review_setting: boolean;
    input_requirements: string;
  };
  action_authority: {
    initiator_class: string;
    execution_state: string;
    context_linkage: string;
    is_authorizing: boolean;
    independent_branch: boolean;
  };
  budgets: {
    scope: string;
    time_limit_seconds: number | null;
    max_operations: number | null;
    cloud_budget_remaining_usd?: number | null;
    note?: string;
  };
  availability_explanations: string[];
  traffic_classification?: {
    audio?: {
      present: boolean;
      streams: Array<{
        kind: string;
        traffic_type: string;
        source_kind?: string;
        role: string;
      }>;
      guarantee: string;
    };
    context?: {
      present: boolean;
      streams: Array<{
        kind: string;
        traffic_type: string;
        context_mode?: string;
        source_ref?: string;
        role: string;
      }>;
      guarantee: string;
    };
    control?: {
      present: boolean;
      streams: Array<{
        kind: string;
        traffic_type: string;
        initiator?: string;
        role: string;
      }>;
      guarantee: string;
    };
    note?: string;
  };
  timestamp: string;
};

export function EffectivePlanPreview({
  options,
  flushedRevision,
}: {
  options: Options;
  flushedRevision?: number;
}) {
  const panelActive = useStackVisible();
  const [preview, setPreview] = useState<PlanPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setPreview(null);
    setError(null);
    if (!panelActive || !canPreviewPlan(options)) {
      setPreview(null);
      setLoading(false);
      setError(null);
      return;
    }
    setLoading(true);
    let active = true;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const res = (await api("/plan/preview", {
          body: options,
          signal: controller.signal,
        })) as PlanPreview;
        if (
          res?.contract !== "centaur/plan-preview/v1" ||
          !["admissible", "refused"].includes(res.status) ||
          !Array.isArray(res.refusal_reasons) ||
          !Number.isFinite(res.source_window?.start_seconds) ||
          !Number.isFinite(res.source_window?.seconds) ||
          !res.model_route ||
          !res.effective_retention ||
          !res.action_authority ||
          !res.generation
        )
          throw new Error("Incomplete plan response. Recheck the draft.");
        if (active) {
          setPreview(res);
        }
      } catch (err) {
        if (active && !controller.signal.aborted) {
          setError((err as Error).message);
        }
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    }, 250);

    return () => {
      active = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [options, flushedRevision, panelActive]);

  if (!preview && !loading && !error) return null;

  return (
    <details className="effective-plan-preview" open>
      <summary className="plan-preview-summary">
        <span>Effective Plan Preview</span>
        {preview && (
          <span
            className={`status-chip ${preview.status === "admissible" ? "chip-applied" : "chip-refused"}`}
            data-tone={preview.status === "admissible" ? undefined : "alert"}
          >
            {preview.status.toUpperCase()}
          </span>
        )}
        {loading && <span className="plan-preview-dim">Updating…</span>}
      </summary>

      <div className="plan-preview-body">
        {error && <p className="plan-preview-error">Preview error: {error}</p>}

        {preview && (
          <>
            {preview.status === "refused" && (
              <div className="plan-preview-refusal">
                <strong>Refusal reasons:</strong>
                <ul>
                  {preview.refusal_reasons.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="plan-preview-grid">
              <div className="plan-preview-card">
                <div className="plan-preview-card-title">Source Window</div>
                <div>
                  {preview.source_window.label || preview.source_window.kind}
                </div>
                <div className="plan-preview-dim">
                  {preview.source_window.start_seconds.toFixed(1)}s –{" "}
                  {(
                    preview.source_window.start_seconds +
                    preview.source_window.seconds
                  ).toFixed(1)}
                  s ({preview.source_window.seconds.toFixed(1)}s window)
                </div>
              </div>

              <div className="plan-preview-card">
                <div className="plan-preview-card-title">
                  Model Route & Qualification
                </div>
                <div>
                  {preview.model_route.route_preset} /{" "}
                  {preview.harnesses?.listening
                    ? `${preview.harnesses.listening.harness_id} · ${preview.harnesses.listening.model_id} · ${preview.harnesses.listening.deployment_id}`
                    : preview.model_route.audio_model?.deployment_id
                      ? String(preview.model_route.audio_model.deployment_id)
                      : preview.model_route.model_id || "DSP default"}
                </div>
                <div className="plan-preview-chips">
                  <span
                    className="status-chip"
                    title={preview.model_route.states_note}
                  >
                    {preview.model_route.catalogue_state ===
                    "available_in_runtime"
                      ? "available in this runtime"
                      : preview.model_route.catalogue_state === "unverified"
                        ? "deployment unverified"
                        : "listed only"}
                  </span>
                </div>
              </div>

              {[preview.harnesses?.reasoning, preview.harnesses?.decision].map(
                (pin) =>
                  pin && (
                    <div className="plan-preview-card break" key={pin.role}>
                      <div className="plan-preview-card-title">
                        {pin.role} · external text
                      </div>
                      {roleLabel(
                        pin,
                        pin.role === "reasoning"
                          ? options.reasoning_effort
                          : options.decision_effort,
                      )}
                      <div className="plan-preview-dim">
                        {pin.deployment_id}
                      </div>
                    </div>
                  ),
              )}
              <div className="plan-preview-card">
                <div className="plan-preview-card-title">
                  Effective Retention
                </div>
                <div>
                  Mode:{" "}
                  <code>{preview.effective_retention.effective_mode}</code>
                </div>
                <div className="plan-preview-dim">
                  Storage: {preview.effective_retention.location_class}
                  {preview.effective_retention.ttl_seconds
                    ? ` · TTL ${preview.effective_retention.ttl_seconds}s`
                    : ""}
                </div>
              </div>

              <div className="plan-preview-card">
                <div className="plan-preview-card-title">
                  Authority & Generation
                </div>
                <div>
                  Initiator:{" "}
                  <code>{preview.action_authority.initiator_class}</code>
                </div>
                <div className="plan-preview-dim">
                  Generation: {preview.generation.mode}
                  {preview.action_authority.independent_branch
                    ? " (independent branch)"
                    : ""}
                </div>
              </div>
            </div>

            {/* Audio, context and control, as this configuration would produce them. */}
            <div className="plan-preview-traffic">
              <div className="micro-label">
                Traffic Classification (Audio · Context · Control)
              </div>
              <div className="plan-preview-chips">
                <span
                  className="traffic-flag"
                  data-present={
                    !!preview.traffic_classification?.audio?.present
                  }
                >
                  🔊 AUDIO:{" "}
                  {preview.traffic_classification?.audio?.present
                    ? "Admitted Sound Bytes"
                    : "None"}
                </span>
                <span
                  className="traffic-flag"
                  data-present={
                    !!preview.traffic_classification?.context?.present
                  }
                >
                  📜 CONTEXT:{" "}
                  {preview.traffic_classification?.context?.present
                    ? "Reasoning & Metadata"
                    : "None"}
                </span>
                <span className="traffic-flag" data-present>
                  ⚙️ CONTROL: Directives &amp; Schedule
                </span>
              </div>
              <div className="plan-preview-note">
                Guarantees: A model reading a report has not received source
                audio. A control receipt has not proved a sound was heard.
              </div>
            </div>
          </>
        )}
      </div>
    </details>
  );
}
